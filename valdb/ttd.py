"""Time to die (TTD): how long creatures at a chosen star level take to kill an imported player.

    python -m valdb.ttd out/players/<name>/profile.yaml --biome AshLands [--plus-stars 1]
                        [--stars Troll=+2] [--creature Troll ...] [--health 400]

Ideal (worst) case: the creature repeats one attack every time its AI attack cooldown
(ai_attack_interval in the creature data) allows, every attack lands, and the player never
blocks, dodges, heals or regenerates. Each attack is reported; the table shows the attack that
kills fastest. TTD is measured from the first hit landing; HTD counts the hits that land.

Player defenses, in the order the game applies them:
  1. Epic Loot resistance per type: specific + group (physical or elemental) resistance,
     clamped to the specific effect's MaxResistance (ModifyResistance.cs).
  2. Damage modifiers from equipped items (e.g. Resistant to frost): the strongest one wins.
  3. Armor on the combined blunt+slash+pierce+fire+frost+lightning, scaled onto every type:
     dmg - armor if armor < dmg/2, else dmg^2 / (4 * armor) (Character.ApplyArmor).
Body armor = helmet, chest, legs, cape, each x (1 + that item's ModifyArmor %).
Health = (25 + food health + IncreaseHealth) x (1 + PercentHealth %) (IncreasePlayerBaseStats.cs).
Food health is at full value (--food full) or at the earliest re-eat point, half the burn time
left, where Player.UpdateFood gives 0.5 ^ 0.3 = 81.2% (--food refresh).
Fire, poison and spirit from creature attacks tick and stack per valdb.dots.
Not modelled: AvoidDamageTaken, low-health armor and effects, BulkUp, block, parry, healing.
"""
import argparse
import csv
import json
import math
import sys
from pathlib import Path

import yaml

from . import creatures as creature_db, presets, spec, stars as sls, ttk
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
TYPES = creature_db.TYPES
# HitData.DamageTypes.ApplyArmor: the armored total includes poison and spirit too.
ARMORED = ('blunt', 'slash', 'pierce', 'fire', 'frost', 'lightning', 'poison', 'spirit')
# Damage over time, never an upfront hit: reported as its own total, not counted in HTD.
OVER_TIME = ('poison',)
PHYSICAL = ('blunt', 'slash', 'pierce')
BODY_SLOTS = ('helmet', 'chest', 'legs', 'cape')
BODY_TYPES = ('Helmet', 'Chest', 'Legs', 'Shoulder')
BASE_HEALTH = 25.0
RESIST_EFFECT = {'blunt': 'AddBluntResistancePercentage', 'slash': 'AddSlashingResistancePercentage',
                 'pierce': 'AddPiercingResistancePercentage', 'fire': 'AddFireResistancePercentage',
                 'frost': 'AddFrostResistancePercentage', 'lightning': 'AddLightningResistancePercentage',
                 'poison': 'AddPoisonResistancePercentage', 'spirit': 'AddSpiritResistancePercentage'}
MODIFIER = {'Normal': 1.0, 'Resistant': 0.5, 'Weak': 1.5, 'Immune': 0.0, 'Ignore': 1.0, 'VeryResistant': 0.25,
            'VeryWeak': 2.0, 'SlightlyResistant': 0.75, 'SlightlyWeak': 1.25}
MAX_SECONDS = 600.0
# World difficulty: damage players take from creatures (Game.m_enemyDamageRate). Server setting.
DIFFICULTY = 1.5


def apply_armor(damage, armor):
    if armor <= 0:
        return damage
    if armor < damage / 2:
        return damage - armor
    return min(1.0, damage / (armor * 4)) * damage


def resistance_caps(effects):
    """{effect: cap fraction} from an effect table ({Type: entry}) or a magiceffects.json path."""
    if not isinstance(effects, dict):
        effects, _ = presets.effective_effects(effects)
    caps = {}
    for name, entry in effects.items():
        config = entry.get('Config') or {}
        if 'MaxResistance' in config:
            caps[name] = max(0.0, min(1.0, config['MaxResistance'] / 100))
    return caps


def _equipped(profile):
    slots = profile['equipment']
    return [item for slot, item in slots.items() if slot != 'extra' and item] + list(slots.get('extra') or [])


def player_defense(profile, items, caps, health_override=None):
    effects = profile['totals']['epicloot_effects']
    equipped = _equipped(profile)
    body = [item for slot, item in profile['equipment'].items() if slot in BODY_SLOTS and item] + \
           [e for e in profile['equipment'].get('extra') or [] if e.get('item_type') in BODY_TYPES]
    armor = sum((item.get('armor') or 0) * (1 + item.get('epicloot', {}).get('effects', {}).get('ModifyArmor', 0) / 100)
                for item in body)

    resist = {}
    for kind in TYPES:
        group = 'AddPhysicalResistancePercentage' if kind in PHYSICAL else 'AddElementalResistancePercentage'
        total = (effects.get(RESIST_EFFECT[kind], 0) + effects.get(group, 0)) / 100
        resist[kind] = max(0.0, min(total, caps.get(RESIST_EFFECT[kind], 1.0)))

    modifiers = {kind: 1.0 for kind in TYPES}
    sources = {}
    for item in equipped:
        record = items.get(item['prefab']) or {}
        for kind, name in (record.get('damage_modifiers') or {}).items():
            if kind not in modifiers:
                continue
            value = MODIFIER.get(name, 1.0)
            current = modifiers[kind]
            resisting = value < 1 or current < 1
            if (resisting and value < current) or (not resisting and value > current):
                modifiers[kind] = value
                sources[kind] = f"{name} ({item['prefab']})"

    base = profile['totals']['health_before_effects']
    health = (base + effects.get('IncreaseHealth', 0)) * (1 + effects.get('PercentHealth', 0) / 100)
    return {'health': health_override if health_override else health, 'health_from_gear': health,
            'armor': armor, 'resistance': resist, 'damage_modifiers': modifiers, 'modifier_sources': sources}


def damage_taken(hit, defense):
    """One creature hit (by type, after stars) -> damage by type the player takes.

    The world difficulty multiplier (Game.m_enemyDamageRate) scales the hit first, as in
    Character.RPC_Damage, before resistance and armor.
    """
    scale = defense.get('difficulty', 1.0)
    after = {t: v * scale * (1 - defense['resistance'][t]) * defense['damage_modifiers'][t] for t, v in hit.items()}
    total = sum(after.get(t, 0.0) for t in ARMORED)
    ratio = apply_armor(total, defense['armor']) / total if total > 0 else 1.0
    return {t: v * ratio for t, v in after.items()}


def attack_result(attack, interval, defense):
    taken = damage_taken(attack['damage'], defense)
    fight = ttk.simulate(defense['health'], [(interval, taken)], max_seconds=MAX_SECONDS)
    poison = sum(taken.get(t, 0.0) for t in OVER_TIME)
    per_hit = sum(v for t, v in taken.items() if t not in OVER_TIME)
    return {'raw_hit': attack['total'], 'raw_before_infusion': attack.get('base_total', attack['total']),
            'taken_per_hit': per_hit, 'poison_total': poison, 'taken': taken,
            'interval_s': interval,
            # Hits to die ignores timing: health / upfront damage per hit. Poison is listed apart.
            'htd': math.ceil(defense['health'] / per_hit) if per_hit > 0 else None,
            'ttd_s': fight['seconds'] - interval if fight else None,
            'killed_by': fight['killed_by'] if fight else f'alive after {MAX_SECONDS:g} s'}


def report(profile, creatures, defense, settings, plus_stars=0, overrides=None, exact_stars=None):
    """exact_stars: put every creature at this star count (per-creature overrides still win)."""
    overrides = overrides or {}
    default = ('=', exact_stars) if exact_stars is not None else ('+', plus_stars)
    rows = []
    for name, creature in sorted(creatures.items()):
        floor, source = settings.floor_stars(name, creature['biome'])
        kind, amount = overrides.get(name.lower(), default)
        used = max(0, floor + amount if kind == '+' else amount)
        scaling = settings.scaling(name, creature['biome'], used, creature['boss'])
        infusions, infusion_notes = settings.infusions(name, creature['biome'], used)
        scaled = creature_db.at_stars(creature, scaling, infusions)
        attacks = {}
        for key, attack in scaled['attacks'].items():
            interval = attack.get('interval')
            if attack['total'] <= 0:
                continue
            interval = interval or 1.0  # timing is not used for HTD
            attacks[key] = attack_result(attack, interval, defense)
        timed = [(k, a) for k, a in attacks.items() if a['ttd_s'] is not None]
        fastest = min(timed, key=lambda kv: kv[1]['ttd_s'], default=(None, None))
        hardest = max(attacks.items(), key=lambda kv: kv[1]['taken_per_hit'], default=(None, None))
        rows.append({'creature': name, 'biome': creature['biome'], 'boss': creature['boss'],
                     'floor_stars': floor, 'floor_source': source, 'stars': used, 'creature_health': scaled['health'],
                     'damage_multiplier': scaling['damage_multiplier'], 'infusions': infusion_notes,
                     'fastest_kill_attack': fastest[0], 'fastest_kill': fastest[1],
                     'hardest_hit_attack': hardest[0], 'hardest_hit': hardest[1], 'attacks': attacks})
    return {'character': profile['name'], 'defense': defense, 'plus_stars': plus_stars,
            'overrides': {k: f'{a}{n}' for k, (a, n) in overrides.items()},
            'scenario': 'Worst case: one attack repeated at its AI cooldown; every hit lands; no block, dodge, '
                        'heal or regen; AvoidDamageTaken and low-health effects ignored.',
            'creatures': rows}


def _short(attack):
    return (attack or '-').split(':')[0]


def _fmt(value, digits=1):
    return '-' if value is None else f'{value:.{digits}f}'


def _yaml(path):
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    return yaml.load(Path(path).read_text(encoding='utf-8'), Loader=loader)


def data(store, db=ROOT / 'db', sls_dir=sls.DEFAULT_DIR):
    """Every static input, parsed once and kept in the store until its files change."""
    db, sls_dir = Path(db), Path(sls_dir)
    patch_dir = sls_dir / 'EpicLoot' / 'patches'
    patches = sorted(patch_dir.glob('*.magiceffects.json')) if patch_dir.is_dir() else []
    snapshot = db / 'epicloot' / 'magiceffects.json'
    items = store.get('items', [db / 'items.yaml'], lambda: _yaml(db / 'items.yaml')['items'])
    effects = store.get('epicloot', [snapshot, *patches],
                        lambda: presets.effective_effects(snapshot, patch_dir)[0])
    settings = store.get('sls', [sls_dir / 'MidnightsFX.StarLevelSystem.cfg',
                                 sls_dir / 'StarLevelSystem' / 'LevelSettings.yaml',
                                 sls_dir / 'StarLevelSystem' / 'Modifiers.yaml'],
                         lambda: sls.StarSettings.load(sls_dir))
    everyone = store.get('creatures', [creature_db.BALANCE / 'creatures.yaml', creature_db.BALANCE / 'creature-roles.yaml'],
                         creature_db.load)
    return items, effects, settings, everyone


def compute(store, profile_path, biome=None, creatures=(), plus_stars=0, star_overrides=(), health=None,
            preset=None, db=ROOT / 'db', sls_dir=sls.DEFAULT_DIR, exact_stars=None, difficulty=DIFFICULTY,
            food_state='full'):
    items, effects, settings, everyone = data(store, db, sls_dir)
    profile = store.get(('profile', str(profile_path)), [profile_path], lambda: _yaml(profile_path))
    if 'totals' not in profile:  # hand-written spec / template
        profile = spec.build(profile, items, biome, preset, effects, food_state)
    health = health or (profile.get('overrides') or {}).get('health')
    defense = dict(player_defense(profile, items, resistance_caps(effects), health), difficulty=difficulty)
    chosen = dict(creature_db.in_biome(everyone, biome)) if biome else {}
    for name in creatures:
        match = next((n for n in everyone if n.lower() == name.lower()), None)
        if match is None:
            raise ValueError(f'Unknown creature {name}')
        chosen[match] = everyone[match]
    if not chosen:
        raise ValueError('Choose creatures with a biome and/or creature names')
    return report(profile, chosen, defense, settings, plus_stars, ttk.parse_star_overrides(star_overrides),
                  exact_stars), profile


def write_csv(result, profile, stream=sys.stdout):
    d = result['defense']
    out = csv.writer(stream, lineterminator='\n')
    out.writerow(['player', 'preset', 'difficulty', 'health', 'armor', *(f'res_{t}' for t in TYPES), 'foods'])
    out.writerow([result['character'], profile.get('preset', ''), d.get('difficulty', 1.0),
                  round(d['health'], 1), round(d['armor'], 1),
                  *(round(d['resistance'][t], 4) for t in TYPES),
                  ';'.join(f['prefab'] for f in profile.get('foods') or [])])
    out.writerow(['creature', 'htd', 'attack', 'stars', 'raw', 'infused', 'taken', 'infusion'])
    for row in sorted(result['creatures'], key=lambda r: r['creature']):
        for key, a in sorted(row['attacks'].items(), key=lambda kv: -kv[1]['taken_per_hit']):
            name = _short(key) + ('/secondary' if key.endswith('secondaryAttack') else '')
            out.writerow([row['creature'], htd_text(a), name, row['stars'], round(a['raw_before_infusion']),
                          round(a['raw_hit']), round(a['taken_per_hit']), ';'.join(row['infusions'])])


def htd_text(a):
    """'3', '1 (158)' for a one-shot, '(P) 328' for pure poison, '3 + (P) 76' for a mixed hit."""
    parts = []
    if a['htd'] is not None:
        parts.append(f"1 ({round(a['taken_per_hit'])})" if a['htd'] == 1 else str(a['htd']))
    if a.get('poison_total', 0) >= 0.5:
        parts.append(f"(P) {round(a['poison_total'])}")
    return ' + '.join(parts) or '-'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('profile', type=Path, help='Armor-set template or importer profile.yaml')
    parser.add_argument('--biome')
    parser.add_argument('--creature', action='append', default=[])
    parser.add_argument('--plus-stars', type=int, default=0)
    parser.add_argument('--stars', action='append', default=[], help='NAME=+N (add) or NAME=N (exact)')
    parser.add_argument('--preset', help='Epic Loot preset for templates: ' + ', '.join(presets.PRESETS))
    parser.add_argument('--health', type=float, help='Override player max health')
    parser.add_argument('--food', choices=spec.FOOD_STATES, default='full',
                        help='Templates only: full = just eaten, refresh = earliest re-eat point (half burn time left)')
    parser.add_argument('--difficulty', type=float, default=DIFFICULTY, help='Damage players take x this')
    parser.add_argument('--sls-dir', type=Path, default=sls.DEFAULT_DIR)
    parser.add_argument('--db', type=Path, default=ROOT / 'db')
    parser.add_argument('--json', type=Path, help='Also write the full result as JSON to this file')
    args = parser.parse_args(argv)
    try:
        result, profile = compute(Store(), args.profile, args.biome, args.creature, args.plus_stars, args.stars,
                                  args.health, args.preset, args.db, args.sls_dir, difficulty=args.difficulty,
                                  food_state=args.food)
    except (OSError, ValueError, KeyError) as error:
        print(error, file=sys.stderr)
        return 1
    if args.json:
        args.json.write_text(json.dumps(result, indent=2), encoding='utf-8')
    write_csv(result, profile)
    return 0


if __name__ == '__main__':
    sys.exit(main())
