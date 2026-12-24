"""Build the armor-set HTD page (web/armor.html) from a RecipeManager scrape.

    python -m valdb.armorview [--profile s9] [--out web/armor.html]

Reads data/recipemanager/<profile>/ (valdb.scrape), data/recipemanager/vanilla/ (to mark
status effects the mod set adds), valdb/biomes.yaml (set, item and food biomes) and the
creature data in workbench-source/Balance. The page computes hits to die in the browser.

Game rules the page uses (assembly_valheim, checked against the local install):
- Body armor and damage modifiers come only from helmet, chest, legs and cape
  (Player.GetBodyArmor, ApplyArmorDamageMods); armor = base + perLevel x (quality - 1).
- Status effects then add armor and multiply it (SE_Stats.ModifyArmorMods) and apply their
  damage modifiers through the same ApplyIfBetter rule as gear (HitData.DamageModifiers).
- Food health decays as (time left / burn time) ^ 0.3; refresh is the earliest re-eat point.
Utility and trinket items count only through their status effects.

Max stars (valdb.stars.reachable_max_stars): the highest star count SLS can roll for each creature
with the server's chance tables, distance bands and caps, its damage multiplier there, and the
elemental majors it has or can roll. The page picks the worst roll against the current defense.

Most common star: each creature's star odds averaged over the biome's distance bands by ring area
(valdb.stars.World), or in one band. Death novas: valdb.stars.nova_base / novas; the page adds the
difficulty, resistances and armor.

Gear slots: one utility and one trinket slot from vanilla plus the server's ExtraSlots setting; the page can add
more for unique items that grant them. ExtraSlots also says which utility items cannot be worn together.

Potions: every mead, Barley wine and eitr potion in the dump with the status effect it gives. They count for the
page's own character through the same status-effect path as gear.

Forsaken powers: every GP_ status effect in the dump. The page's own character can switch them on; they count through
the same path as potions.

Epic Loot: every defense with the server's values comes from valdb.eldefense (baseconfig + patches), the
resistance caps from valdb.ttd.resistance_caps. valdb/armorview.epicloot.js holds the character's gear,
profiles, the hit-by-hit fight and the Character sheet; it is put into the page at build time.
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from . import creatures as creature_db, eldefense, presets, spec, stars, ttd, tune

ROOT = Path(__file__).resolve().parent.parent
DUMPS = ROOT / 'data' / 'recipemanager'
BIOMES_FILE = Path(__file__).resolve().parent / 'biomes.yaml'
TEMPLATE = Path(__file__).resolve().parent / 'armorview.template.html'
EPICLOOT_JS = Path(__file__).resolve().parent / 'armorview.epicloot.js'
DEFAULT_OUT = ROOT / 'web' / 'armor.html'
TYPES = creature_db.TYPES
# Vanilla debuffs that change damage taken; of the vanilla temporary buffs only meads
# and forsaken powers are listed (_potions, _powers).
DEBUFFS = ('Wet', 'Cold', 'Freezing')
Loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
EPICLOOT = stars.DEFAULT_DIR / 'EpicLoot'
EXTRASLOTS = stars.DEFAULT_DIR / 'shudnal.ExtraSlots.cfg'


def _gear_slots(items, path=EXTRASLOTS):
    """Utility and trinket slots every player has, and the utility items that exclude each other, from ExtraSlots.

    'unique' is a list of prefab lists. ExtraSlots compares item names, so each entry of the setting (a prefab or a
    name like $item_beltstrength) stands for every prefab with that name; entries not in the dump are kept as written."""
    text = Path(path).read_text(encoding='utf-8-sig')

    def setting(key):
        found = re.search(rf'^{re.escape(key)}[ \t]*=[ \t]*(.*?)[ \t]*$', text, re.M)
        if not found:
            raise KeyError(f'{path}: no setting "{key}"')
        return found.group(1)

    unique = []
    for group in setting('Unique utility items').split(','):
        prefabs = []
        for entry in filter(None, map(str.strip, group.split(':'))):
            name = (items.get(entry) or {}).get('name') or entry
            prefabs += [entry] + [k for k, v in items.items() if v.get('name') == name]
        if prefabs:
            unique.append(list(dict.fromkeys(prefabs)))
    # One of each in vanilla; ExtraSlots adds 0 to 4 utility slots and no trinket slot.
    return {'utility': 1 + max(0, min(4, int(setting('Amount of extra utility slots')))), 'trinket': 1, 'unique': unique}


def _el_caps():
    """{effect: cap fraction} from the server's Epic Loot config; {} when it is not checked out."""
    base = EPICLOOT / 'baseconfig' / 'magiceffects.json'
    if not base.is_file():
        return {}
    return ttd.resistance_caps(presets.effective_effects(base, EPICLOOT / 'patches')[0])


def _dump(folder, name):
    with open(folder / name, encoding='utf-8') as stream:
        return next(iter((yaml.load(stream, Loader=Loader) or {}).values()), {})


def _label(prefab):
    """'ArmorDreadRenegadeChest_DO' -> 'Armor Dread Renegade Chest'."""
    base = re.sub(r'_DO$', '', prefab).replace('_', ' ')
    return re.sub(r'(?<=[a-z])(?=[A-Z])', ' ', base).strip()


def _resistances(entry):
    return [[r['type'].lower(), r['modifier']] for r in entry.get('resistances') or [] if r.get('type')]


def _recipes(recipes):
    out = {}
    for recipe in recipes.values():
        prefab = recipe.get('prefab')
        if not prefab or prefab in out or recipe.get('enabled') is False:
            continue
        ingredients = (recipe.get('recipe') or {}).get('ingredients') or []
        out[prefab] = {'station': recipe.get('craftedAt'), 'level': recipe.get('minStationLevel'),
                       'ing': [[i['prefab'], i.get('craftCost', 0), i.get('upgradeCost', 0)] for i in ingredients]}
    return out


def _piece(prefab, item, slot, biome, recipe):
    armor = item.get('armor') or {}
    effects = item.get('statusEffects') or {}
    bonus = item.get('setBonus') or {}
    return {'n': _label(prefab), 'slot': slot, 'b': biome, 'a': armor.get('armor', 0), 'pl': armor.get('armorPerLevel', 0),
            'mq': (item.get('quality') or {}).get('maxLevel', 1), 'r': _resistances(item),
            'sb': [bonus['name'], bonus.get('size', 0), _slot(bonus.get('statusEffect'))] if bonus.get('name') else None,
            'mv': armor.get('movementModifier') or 0, 'er': armor.get('eitrRegenModifier') or 0,
            'eq': _slot(effects.get('equipped')), 'adr': _slot(effects.get('fullAdrenaline')), 'rc': recipe}


def _slot(name):
    """RecipeManager writes None to empty a status effect slot."""
    return None if not name or name == 'None' else name


def _potions(items, effects):
    """Meads and potions. Item to effect is the item's food.consumeStatusEffect; 'se' is None when the dump lacks it."""
    out = {}
    for prefab, item in items.items():
        food = item.get('food') or {}
        if not food.get('isDrink') or not re.match(r'(Mead|BarleyWine|PotionEitr)(?!Base)', prefab):
            continue
        se = _slot(food.get('consumeStatusEffect'))
        entry = effects.get(se) or {}
        category = entry.get('category') or ''
        group = 'resistance' if any('Resistant' in m or m == 'Immune' for _, m in _resistances(entry)) else \
            next((g for g in ('health', 'stamina', 'eitr') if category == g + 'potion'), None) or \
            next((g for g in ('stamina', 'health', 'eitr') if entry.get(g)), 'other')
        out[prefab] = {'n': _label(prefab), 'se': se if entry else None, 'cat': category, 'g': group}
    return out


# Boss order, for listing only; a power the mod set adds comes after these.
POWER_ORDER = ('GP_Eikthyr', 'GP_TheElder', 'GP_Bonemass', 'GP_Moder', 'GP_Yagluth', 'GP_Queen', 'GP_Fader')


def _powers(effects):
    """{status effect: name} of the forsaken powers. What each one does stays in its status effect."""
    rank = {k: i for i, k in enumerate(POWER_ORDER)}
    return {k: _label(k[3:]) for k in sorted((k for k in effects if k.startswith('GP_')), key=lambda k: (rank.get(k, len(rank)), k))}


def _effect(prefab, entry, group, new):
    armor = entry.get('armor') or {}
    other = {k: v for k, v in entry.items()
             if k not in ('action', 'prefab', 'name', 'tooltip', 'messages', 'resistances', 'armor', 'flashIcon',
                          'cooldownIcon', 'activationAnimation', 'category', 'hidden')}
    return {'n': _label(prefab), 'g': group, 'new': new, 'r': _resistances(entry),
            'aa': armor.get('add', 0), 'am': armor.get('multiplier', 0), 'o': other}


def build(profile='s9'):
    items = _dump(DUMPS / profile, 'ObjectDBItems.yaml')
    recipes = _recipes(_dump(DUMPS / profile, 'ObjectDBRecipes.yaml'))
    effects = _dump(DUMPS / profile, 'ObjectDBStatusEffects.yaml')
    # The server's RecipeManager overrides (written by valdb.tune) on top of the scrape.
    overrides = tune.load_overrides()
    # Before / after tab: the overridden entries as scraped, and with everything but the effects' armor.
    raw = [{k: table[k] for k in overrides[section] if k in table}
           for table, section in ((items, 'items'), (effects, 'statusEffects'))]
    no_armor = [{k: tune.deep_merge(v, overrides['items'][k]) for k, v in raw[0].items()},
                {k: tune.deep_merge(v, {f: x for f, x in overrides['statusEffects'][k].items() if f != 'armor'})
                 for k, v in raw[1].items()}]
    for table, section in ((items, 'items'), (effects, 'statusEffects')):
        for prefab, entry in overrides[section].items():
            if prefab in table:
                table[prefab] = tune.deep_merge(table[prefab], entry)
    # Effects the overrides create: never in the original stage, without their armor in noArmor.
    for prefab, entry in overrides['addedEffects'].items():
        entry = tune.deep_merge(entry, {k: v for k, v in overrides['statusEffects'].get(prefab, {}).items() if k != 'action'})
        effects[prefab] = tune.deep_merge(effects.get(prefab, {}), entry)
        raw[1].pop(prefab, None)
        no_armor[1][prefab] = {k: v for k, v in effects[prefab].items() if k != 'armor'}
    vanilla_effects = _dump(DUMPS / 'vanilla', 'ObjectDBStatusEffects.yaml')
    biomes = yaml.safe_load(BIOMES_FILE.read_text(encoding='utf-8'))
    manifest = yaml.safe_load((DUMPS / profile / 'manifest.yaml').read_text(encoding='utf-8'))
    missing = []

    pieces, sets = {}, {}
    for name, entry in biomes['sets'].items():
        present = {}
        for slot, prefab in entry['pieces'].items():
            if prefab not in items:
                missing.append(prefab)
                continue
            pieces.setdefault(prefab, _piece(prefab, items[prefab], slot, entry['biome'], recipes.get(prefab)))
            present[slot] = prefab
        for slot, alternates in (entry.get('alternates') or {}).items():
            for prefab in alternates:
                if prefab in items:
                    pieces.setdefault(prefab, _piece(prefab, items[prefab], slot, entry['biome'], recipes.get(prefab)))
                else:
                    missing.append(prefab)
        sets[name] = {'b': entry['biome'], 'src': entry.get('source'), 'draft': entry.get('draft'),
                      'review': entry.get('review'), 'p': present}
    for slot, table in (('utility', biomes['utility']), ('trinket', biomes['trinkets'])):
        for prefab, biome in table.items():
            if prefab in items:
                pieces.setdefault(prefab, _piece(prefab, items[prefab], slot, biome, recipes.get(prefab)))
            else:
                missing.append(prefab)

    foods = {}
    for biome, names in list(biomes['foods'].items()) + [('serpent', biomes['serpent_foods'])]:
        for prefab in names:
            food = (items.get(prefab) or {}).get('food')
            if not food:
                missing.append(prefab)
                continue
            foods[prefab] = {'n': _label(prefab), 'b': biome, 'h': food.get('health', 0), 's': food.get('stamina', 0),
                             'e': food.get('eitr', 0), 'd': food.get('duration', 0), 'rg': food.get('regen') or 0}

    potions, powers = _potions(items, effects), _powers(effects)
    used = dict.fromkeys(powers, 'power')
    for potion in potions.values():
        if potion['se']:
            used[potion['se']] = 'potion'
    for piece in pieces.values():
        for key, group in ((piece['sb'][2] if piece['sb'] else None, 'set'), (piece['eq'], 'equipped'),
                           (piece['adr'], 'adrenaline')):
            if key:
                used.setdefault(key, group)
    chosen = {}
    for prefab, entry in effects.items():
        new = prefab not in vanilla_effects
        group = used.get(prefab) or ('debuff' if prefab in DEBUFFS else 'other' if new else None)
        if group:
            chosen[prefab] = _effect(prefab, entry, group, new)

    def stage(stage_items, stage_effects):
        out = {'pieces': {k: _piece(k, v, pieces[k]['slot'], pieces[k]['b'], pieces[k]['rc'])
                          for k, v in stage_items.items() if k in pieces},
               'effects': {k: _effect(k, v, chosen[k]['g'], chosen[k]['new'])
                           for k, v in stage_effects.items() if k in chosen}}
        # Effects only this stage's pieces still refer to (an override can empty or swap the slot).
        for piece in out['pieces'].values():
            for key, group in ((piece['sb'][2] if piece['sb'] else None, 'set'), (piece['eq'], 'equipped')):
                if key in effects and key not in chosen:
                    out['effects'][key] = _effect(key, stage_effects.get(key, effects[key]), group, key not in vanilla_effects)
        return out

    creatures = {}
    sls, world = stars.StarSettings.load(), stars.World.load()
    bands = [0, *sls.distance_bands()]
    weights, skipped = {b: world.band_weights(b, bands) for b in biomes['biomes']}, []
    # The raw attack rows: nova damage needs each attack's item slot and its damage before the attack multiplier.
    raw_attacks = {k: c.get('attacks') or {} for k, c in
                   yaml.load((creature_db.BALANCE / 'creatures.yaml').read_text(encoding='utf-8'), Loader=Loader)['creatures'].items()}
    for name, c in creature_db.load().items():
        if not c['biome'] or c['excluded']:
            continue
        attacks = [[key.split(':')[0], {t: v for t, v in a['damage'].items() if v}, a['interval']]
                   for key, a in c['attacks'].items() if a['total'] > 0]
        if not attacks:
            skipped.append(name)
        else:
            top, distance = sls.reachable_max_stars(name, c['biome'], c['boss'])
            chances = sls.star_chances(name, c['biome'], c['boss'])
            def at(s):
                required, optional, free = sls.major_infusions(name, c['biome'], s, c['boss'])
                # 'p': [[metres, % of spawns at this star]], kept only where a band changes it.
                p = []
                for metres, table in chances:
                    pct = round(table.get(s, 0.0), 4)
                    if not p or p[-1][1] != pct:
                        p.append([metres, pct])
                return {'dm': sls.scaling(name, c['biome'], s, c['boss'])['damage_multiplier'],
                        'req': required, 'opt': optional, 'free': free, 'p': p}
            # 'by': the same scaling at every star count up to the reachable max, for the By stars tab.
            by = [at(s) for s in range(top + 1)]
            typical = stars.typical_chances(chances, weights.get(c['biome']) or world.band_weights(c['biome'], bands))
            creatures[name] = {'b': c['biome'], 'boss': c['boss'], 'hp': c['health'], 'atk': attacks,
                               'max': {'stars': top, 'dist': distance, **by[top]}, 'by': by,
                               'typ': [round(typical.get(s, 0.0), 4) for s in range(top + 1)],
                               'nova': [*stars.nova_base(raw_attacks[name]), sls.novas(name, c['biome'], top, c['boss'])]}

    return {'profile': profile, 'scraped_at': manifest.get('scraped_at'), 'biomes': biomes['biomes'],
            'sets': sets, 'pieces': pieces, 'foods': foods, 'potions': potions, 'powers': powers, 'effects': chosen,
            'creatures': creatures,
            'stages': {'original': stage(*raw), 'noArmor': stage(*no_armor)},
            'bands': bands, 'band_weights': weights, 'world_radius': world.radius,
            'nova': {n: [*stars.NOVAS[n], *power] for n, power in sls.nova_power().items()}, 'no_attack': skipped,
            'food_states': spec.FOOD_STATES, 'el_caps': _el_caps(), 'el': eldefense.table(EPICLOOT), 'slots': _gear_slots(items),
            'star_dmg': [sls.cfg['EnemyDamageLevelMultiplier'], sls.cfg['BossEnemyDamageMultiplier']], 'missing': sorted(set(missing))}


def page(data):
    """The whole page as text, with the data and the Epic Loot script put in."""
    payload = json.dumps(data, separators=(',', ':')).replace('</', '<\\/')
    return TEMPLATE.read_text(encoding='utf-8').replace('/*EPICLOOT*/', EPICLOOT_JS.read_text(encoding='utf-8')) \
        .replace('/*DATA*/null', payload)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--profile', default='s9')
    parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        data = build(args.profile)
    except (OSError, KeyError) as error:
        print(error, file=sys.stderr)
        return 1
    args.out.write_text(page(data), encoding='utf-8')
    print(f"{args.out}: {len(data['sets'])} sets, {len(data['pieces'])} items, {len(data['foods'])} foods, "
          f"{len(data['effects'])} status effects, {len(data['creatures'])} creatures")
    if data['missing']:
        print(f"Not in the {args.profile} dump (skipped): {', '.join(data['missing'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
