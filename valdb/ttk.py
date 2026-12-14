"""Ideal time to kill (TTK) for an imported weapon against creatures at a chosen star level.

    python -m valdb.ttk <weapon.json> --biome Plains [--plus-stars 1] [--stars Troll=+2]
                        [--creature Troll ...] [--attack primary|secondary]

<weapon.json> is a file written by valdb.importer (out/players/<name>/weapons/...).

Ideal scenario: the player repeats the attack combo with no pauses, misses, blocks, dodges,
stagger or procs (no double damage, chain lightning or backstab). The first hit lands one
combo step after the fight starts. Fire, spirit and poison tick and stack per valdb.dots.

Damage per hit = valdb.damage (gear and Epic Loot) x skill roll x combo-step multiplier
x creature native resistance x SLS damage-received modifier. Creature health and damage use
the star floor from LevelSettings.yaml plus the stars you add (valdb.stars). Creature damage is
raw, before the player's armor and resistances.
"""
import argparse
import json
import sys
from pathlib import Path

import yaml

from . import creatures as creature_db, damage, dots, stars as sls, timing

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import weapon as weapon_model  # noqa: E402

IMMEDIATE = weapon_model.IMMEDIATE
ROLLS = ('min', 'average', 'max')
MAX_SECONDS = 600.0
STEP = 0.01
DPS_WINDOW = 60.0


def roll_factors(skill):
    lo, hi = weapon_model.skill_range(skill)
    return {'min': lo, 'average': (lo + hi) / 2, 'max': hi}


def attack_plan(profile, record, mode, table):
    """(timing, per-hit damage before skill roll and target) for 'primary' or 'secondary'."""
    attack = record.get('attack' if mode == 'primary' else 'secondary_attack') or {}
    timed = timing.for_attack(attack, table)
    if not timed:
        raise ValueError(f"{record.get('item_type')} {mode} attack '{attack.get('animation')}' has no timing. "
                         + timing.NOT_TIMED)
    weapon = dict(profile['weapon'], attack_damage_multiplier=attack.get('damage_multiplier') or 1.0)
    return timed, damage.hit(weapon, profile['epicloot_totals'], coins=profile['coins'])['damage']


def combo(per_hit, timed, roll, target):
    """[(delay_s, damage by type)] for one combo against one target."""
    return [(h['delay_s'], {t: v * roll * h['multiplier'] * target[t] for t, v in per_hit.items() if v})
            for h in timed['hits']]


def simulate(health, steps, max_seconds=MAX_SECONDS, step=STEP):
    """Attack forever until health reaches 0. Returns {'seconds', 'hits', 'killed_by', 'dealt'}."""
    state, hp, now, hits = dots.DotState(), health, 0.0, 0
    while now < max_seconds:
        delay, hit = steps[hits % len(steps)]
        end = now + delay
        while now < end - 1e-12:
            dt = min(step, end - now)
            dealt = state.advance(dt)
            if dealt >= hp > 0:
                return {'seconds': now + dt * hp / dealt, 'hits': hits, 'killed_by': 'damage over time'}
            hp -= dealt
            now += dt
        hits += 1
        immediate = sum(hit.get(t, 0.0) for t in IMMEDIATE)
        state.apply(hit)
        if immediate >= hp:
            return {'seconds': now, 'hits': hits, 'killed_by': 'hit'}
        hp -= immediate
    return None


def sustained_dps(steps, seconds=DPS_WINDOW):
    """Damage per second of the uninterrupted loop on a target that never dies."""
    state, now, hits, total = dots.DotState(), 0.0, 0, 0.0
    while True:
        delay, hit = steps[hits % len(steps)]
        if now + delay > seconds:
            return (total + state.advance(seconds - now)) / seconds
        total += state.advance(delay)
        now += delay
        hits += 1
        total += sum(hit.get(t, 0.0) for t in IMMEDIATE)
        state.apply(hit)


def parse_star_overrides(values):
    """['Troll=+2', 'Lox=3'] -> {'troll': ('+', 2), 'lox': ('=', 3)}"""
    out = {}
    for value in values or []:
        name, _, amount = value.partition('=')
        amount = amount.strip()
        if not name or not amount.lstrip('+-').isdigit():
            raise ValueError(f'--stars expects NAME=+N or NAME=N, got {value!r}')
        out[name.strip().lower()] = ('+', int(amount)) if amount[0] in '+-' else ('=', int(amount))
    return out


def report(profile, record, mode, creatures, settings, table, plus_stars=0, overrides=None):
    overrides = overrides or {}
    timed, per_hit = attack_plan(profile, record, mode, table)
    rolls = roll_factors(profile['skill'])
    rows = []
    for name, creature in sorted(creatures.items(), key=lambda kv: kv[1]['health']):
        floor, source = settings.floor_stars(name, creature['biome'])
        kind, amount = overrides.get(name.lower(), ('+', plus_stars))
        used = max(0, floor + amount if kind == '+' else amount)
        scaling = settings.scaling(name, creature['biome'], used, creature['boss'])
        scaled = creature_db.at_stars(creature, scaling)
        target = {t: creature['native'][t] * scaling['damage_received'][t] for t in creature_db.TYPES}
        result = {}
        for roll_name, roll in rolls.items():
            steps = combo(per_hit, timed, roll, target)
            fight = simulate(scaled['health'], steps)
            result[roll_name] = dict(fight or {'seconds': None, 'hits': None, 'killed_by': f'not dead in {MAX_SECONDS:g} s'},
                                     dps=sustained_dps(steps))
        strongest = max(scaled['attacks'].items(), key=lambda kv: kv[1]['total'], default=(None, None))
        rows.append({'creature': name, 'role': creature['role'], 'boss': creature['boss'], 'biome': creature['biome'],
                     'floor_stars': floor, 'floor_source': source, 'stars': used,
                     'over_max_stars': used > settings.max_stars(name, creature['biome'], creature['boss']),
                     'health': scaled['health'], 'scaling': scaling, 'target_multipliers': target,
                     'ttk': result, 'attacks': scaled['attacks'],
                     'strongest_attack': strongest[0], 'strongest_attack_damage': strongest[1]['total'] if strongest[1] else 0.0})
    return {'character': profile['character'], 'weapon': profile['weapon']['prefab'],
            'quality': profile['weapon']['quality'], 'skill': profile['skill'], 'attack': mode,
            'animation': record.get('attack' if mode == 'primary' else 'secondary_attack', {}).get('animation'),
            'combo': timed, 'plus_stars': plus_stars, 'overrides': {k: f'{a}{n}' for k, (a, n) in overrides.items()},
            'scenario': 'Ideal: uninterrupted attack loop; no misses, blocks, stagger or procs.',
            'creatures': rows}


def _load_record(db_dir, prefab):
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    items = yaml.load((Path(db_dir) / 'items.yaml').read_text(encoding='utf-8'), Loader=loader)['items']
    if prefab not in items:
        raise ValueError(f'{prefab} is not in {db_dir}/items.yaml; rebuild with python -m valdb.build')
    return items[prefab]


def _fmt(value, digits=1):
    return '-' if value is None else f'{value:.{digits}f}'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('weapon', type=Path, help='Weapon JSON written by valdb.importer')
    parser.add_argument('--biome', help='Biome from LevelSettings.yaml, e.g. Plains, AshLands, DeepNorth')
    parser.add_argument('--creature', action='append', default=[], help='Creature prefab (repeatable)')
    parser.add_argument('--plus-stars', type=int, default=0, help='Stars added to every creature floor')
    parser.add_argument('--stars', action='append', default=[], help='Per creature: NAME=+N (add) or NAME=N (exact)')
    parser.add_argument('--attack', choices=('primary', 'secondary'), default='primary')
    parser.add_argument('--sls-dir', type=Path, default=sls.DEFAULT_DIR,
                        help='Folder holding MidnightsFX.StarLevelSystem.cfg and StarLevelSystem/LevelSettings.yaml')
    parser.add_argument('--db', type=Path, default=ROOT / 'db')
    parser.add_argument('--out', type=Path, default=ROOT / 'out' / 'reports')
    args = parser.parse_args(argv)
    try:
        profile = json.loads(args.weapon.read_text(encoding='utf-8'))
        record = _load_record(args.db, profile['weapon']['prefab'])
        settings = sls.StarSettings.load(args.sls_dir)
        everyone = creature_db.load()
        chosen = {}
        if args.biome:
            chosen.update(creature_db.in_biome(everyone, args.biome))
        for name in args.creature:
            match = next((n for n in everyone if n.lower() == name.lower()), None)
            if match is None:
                raise ValueError(f'Unknown creature {name}')
            chosen[match] = everyone[match]
        if not chosen:
            raise ValueError('Choose creatures with --biome and/or --creature')
        result = report(profile, record, args.attack, chosen, settings, timing.load(),
                        args.plus_stars, parse_star_overrides(args.stars))
    except (OSError, ValueError, KeyError) as error:
        print(error, file=sys.stderr)
        return 1

    label = (args.biome or 'creatures') + f'-plus{args.plus_stars}'
    target = args.out / result['character'] / f"{result['weapon']}-q{result['quality']}-{args.attack}-{label}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, indent=2), encoding='utf-8')

    combo_text = ' + '.join(f"{h['delay_s']:.3f}s x{h['multiplier']:g}" for h in result['combo']['hits'])
    print(f"{result['character']}: {result['weapon']} q{result['quality']} {args.attack} ({result['animation']}: "
          f"{combo_text} = {result['combo']['cycle_s']:.3f}s per combo), skill {result['skill']:g}, "
          f"+{args.plus_stars} stars over floor")
    print(f"{'creature':<24}{'floor':>6}{'stars':>6}{'health':>10}{'TTK min':>9}{'TTK avg':>9}{'TTK max':>9}"
          f"{'hits':>6}{'DPS avg':>9}  strongest attack (raw)")
    for row in result['creatures']:
        t = row['ttk']
        flag = ' (over max level)' if row['over_max_stars'] else ''
        print(f"{row['creature']:<24}{row['floor_stars']:>6}{row['stars']:>6}{row['health']:>10.0f}"
              f"{_fmt(t['max']['seconds']):>9}{_fmt(t['average']['seconds']):>9}{_fmt(t['min']['seconds']):>9}"
              f"{t['average']['hits'] if t['average']['hits'] is not None else '-':>6}{t['average']['dps']:>9.0f}  "
              f"{row['strongest_attack'] or '-'} {row['strongest_attack_damage']:.0f}{flag}")
    print('TTK min/max use the max/min skill roll. Ideal loop: no misses, blocks, stagger or procs.')
    print('Wrote', target)
    return 0


if __name__ == '__main__':
    sys.exit(main())
