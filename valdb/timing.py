"""Melee attack timing per animation, from data/attack_speed_log.csv.

The CSV was measured in game (AttackTimeLogs): each row is the time between one hit and the
hit before it (delta_s) at a chain level, at several attack speeds. Only the 'default' speed
rows are used. One combo = the chain levels in order; repeating the combo forever is the
ideal, uninterrupted attack loop.

- Several samples of the same hit: the median is used.
- Chain levels like '2a' and '2b' are two hits on the same chain step (dual axes).
- The last chain step of a multi-step combo deals 2x (Valheim's last-chain multiplier). This
  matches data/weapon_dps_baseline.csv (3 hits = 4x, unarmed 2 hits = 3x, dual axes 6 hits = 8x).
- Bows, crossbows and magic are not timed on purpose: their timing varies too much to balance on.
"""
import csv
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / 'data' / 'attack_speed_log.csv'
LAST_CHAIN_MULTIPLIER = 2.0
NOT_TIMED = 'Not timed: bows, crossbows and magic are not balanced on timing.'


def _chain_key(level):
    match = re.fullmatch(r'(\d+)([a-z]*)', level.strip())
    if not match:
        raise ValueError(f'Unreadable chain level {level!r}')
    return int(match.group(1)), match.group(2)


def load(path=CSV):
    """{animation: {'hits': [{'chain', 'delay_s', 'multiplier', 'samples'}], 'cycle_s'}}"""
    groups = {}
    with open(path, newline='', encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            if row['animSetSpeed'] != 'default':
                continue
            groups.setdefault(row['animation'], {}).setdefault(row['chain_level'], []).append(float(row['delta_s']))
    table = {}
    for animation, chains in sorted(groups.items()):
        levels = sorted(chains, key=_chain_key)
        last = _chain_key(levels[-1])[0]
        multi_step = len({_chain_key(level)[0] for level in levels}) > 1
        hits = [{'chain': level, 'delay_s': statistics.median(chains[level]),
                 'multiplier': LAST_CHAIN_MULTIPLIER if multi_step and _chain_key(level)[0] == last else 1.0,
                 'samples': len(chains[level])} for level in levels]
        table[animation] = {'hits': hits, 'cycle_s': sum(h['delay_s'] for h in hits)}
    return table


def for_attack(attack, table):
    """Timing for one item attack record (its 'animation'), or None when the animation is untimed."""
    if not attack:
        return None
    return table.get(attack.get('animation'))


def for_record(record, table=None):
    """Primary and secondary timing for a weapon record from db/items.yaml."""
    table = load() if table is None else table
    out = {}
    for mode in ('attack', 'secondary_attack'):
        attack = record.get(mode) or {}
        timed = for_attack(attack, table)
        key = 'primary' if mode == 'attack' else 'secondary'
        out[key] = (dict(timed, animation=attack.get('animation')) if timed
                    else {'animation': attack.get('animation'), 'note': NOT_TIMED if attack else 'No attack'})
    return out
