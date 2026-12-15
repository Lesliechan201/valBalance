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

Epic Loot defenses are entered by hand on the Character sheet; their resistance caps come
from the server's magiceffects.json and patches (valdb.ttd.resistance_caps).
"""
import argparse
import json
import re
import sys
from pathlib import Path

import yaml

from . import creatures as creature_db, presets, spec, stars, ttd

ROOT = Path(__file__).resolve().parent.parent
DUMPS = ROOT / 'data' / 'recipemanager'
BIOMES_FILE = Path(__file__).resolve().parent / 'biomes.yaml'
TEMPLATE = Path(__file__).resolve().parent / 'armorview.template.html'
DEFAULT_OUT = ROOT / 'web' / 'armor.html'
TYPES = creature_db.TYPES
# Vanilla debuffs that change damage taken; vanilla temporary buffs (meads etc.) are left out.
DEBUFFS = ('Wet', 'Cold', 'Freezing')
Loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
EPICLOOT = stars.DEFAULT_DIR / 'EpicLoot'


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
            'sb': [bonus['name'], bonus.get('size', 0), bonus.get('statusEffect')] if bonus.get('name') else None,
            'eq': effects.get('equipped'), 'adr': effects.get('fullAdrenaline'), 'rc': recipe}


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
                             'e': food.get('eitr', 0), 'd': food.get('duration', 0)}

    used = {}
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

    creatures = {}
    sls = stars.StarSettings.load()
    for name, c in creature_db.load().items():
        if not c['biome'] or c['excluded']:
            continue
        attacks = [[key.split(':')[0], {t: v for t, v in a['damage'].items() if v}]
                   for key, a in c['attacks'].items() if a['total'] > 0]
        if attacks:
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
            creatures[name] = {'b': c['biome'], 'boss': c['boss'], 'hp': c['health'], 'atk': attacks,
                               'max': {'stars': top, 'dist': distance, **by[top]}, 'by': by}

    return {'profile': profile, 'scraped_at': manifest.get('scraped_at'), 'biomes': biomes['biomes'],
            'sets': sets, 'pieces': pieces, 'foods': foods, 'effects': chosen, 'creatures': creatures,
            'food_states': spec.FOOD_STATES, 'el_caps': _el_caps(), 'missing': sorted(set(missing))}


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
    payload = json.dumps(data, separators=(',', ':')).replace('</', '<\\/')
    args.out.write_text(TEMPLATE.read_text(encoding='utf-8').replace('/*DATA*/null', payload), encoding='utf-8')
    print(f"{args.out}: {len(data['sets'])} sets, {len(data['pieces'])} items, {len(data['foods'])} foods, "
          f"{len(data['effects'])} status effects, {len(data['creatures'])} creatures")
    if data['missing']:
        print(f"Not in the {args.profile} dump (skipped): {', '.join(data['missing'])}")
    return 0


if __name__ == '__main__':
    sys.exit(main())
