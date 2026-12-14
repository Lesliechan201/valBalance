"""Creature health, resistances and attack damage, read from the extracted creature data.

Source: workbench-source/Balance/creatures.yaml (serialized prefab values from the game
bundles) and creature-roles.yaml (biome group per creature). Values are vanilla base values,
before stars, SLS, world difficulty and the player's defenses.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
BALANCE = ROOT / 'workbench-source' / 'Balance'
TYPES = ('blunt', 'slash', 'pierce', 'fire', 'frost', 'lightning', 'poison', 'spirit')
# HitData.DamageModifier enum, in order: Normal, Resistant, Weak, Immune, Ignore,
# VeryResistant, VeryWeak, SlightlyResistant, SlightlyWeak.
MODIFIER = {0: 1.0, 1: 0.5, 2: 1.5, 3: 0.0, 4: 0.0, 5: 0.25, 6: 2.0, 7: 0.75, 8: 1.25}
BIOMES = {'Meadows': 'Meadows', 'Black Forest': 'BlackForest', 'Swamp': 'Swamp', 'Mountain': 'Mountain',
          'Plains': 'Plains', 'Mistlands': 'Mistlands', 'Ashlands': 'AshLands', 'Deep North': 'DeepNorth'}
# Boss and miniboss groups carry no biome; these are where each one is fought.
BOSS_BIOMES = {'Eikthyr': 'Meadows', 'gd_king': 'BlackForest', 'Bonemass': 'Swamp', 'Dragon': 'Mountain',
               'GoblinKing': 'Plains', 'SeekerQueen': 'Mistlands', 'Fader': 'AshLands'}


def _loader():
    return getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def load(balance_dir=BALANCE):
    balance_dir = Path(balance_dir)
    data = yaml.load((balance_dir / 'creatures.yaml').read_text(encoding='utf-8'), Loader=_loader())
    roles = yaml.safe_load((balance_dir / 'creature-roles.yaml').read_text(encoding='utf-8'))
    groups = {name: entry for name, entry in roles['creatures'].items()}
    out = {}
    for name, c in data['creatures'].items():
        role = groups.get(name, {})
        native = {t: MODIFIER.get(c.get('native_damage_modifiers', {}).get('m_' + t, 0), 1.0) for t in TYPES}
        attacks = {}
        for key, a in (c.get('attacks') or {}).items():
            payload = a.get('base_payload') or {}
            damage = {t: float(payload.get('m_' + t, 0.0) or 0.0) for t in TYPES}
            attacks[key] = {'animation': a.get('animation'), 'damage': damage, 'total': sum(damage.values()),
                            'interval': a.get('ai_attack_interval'),
                            'projectile': bool(a.get('projectile')), 'status_effect': bool(a.get('status_effect'))}
        out[name] = {'health': float(c['base_health']), 'boss': bool(c.get('native_boss')),
                     'native': native, 'attacks': attacks,
                     'group': role.get('group'), 'role': role.get('role'),
                     'biome': BIOMES.get(role.get('group')) or BOSS_BIOMES.get(name),
                     'excluded': name in (roles.get('excluded_prefabs') or {})}
    return out


def in_biome(creatures, biome):
    return {n: c for n, c in creatures.items() if c['biome'] and c['biome'].lower() == biome.lower() and not c['excluded']}


def at_stars(creature, scaling, infusions=None):
    """Health and per-attack damage (before player defenses) at the given SLS scaling.

    infusions: {type: fraction} from stars.StarSettings.infusions, added as fraction x the
    scaled hit's total.
    """
    factor = scaling['damage_multiplier']
    attacks = {}
    for k, a in creature['attacks'].items():
        damage = {t: v * factor for t, v in a['damage'].items() if v}
        total = sum(damage.values())
        for kind, fraction in (infusions or {}).items():
            if total:
                damage[kind] = damage.get(kind, 0.0) + total * fraction
        attacks[k] = {'damage': damage, 'total': sum(damage.values()), 'base_total': total,
                      'animation': a['animation'], 'projectile': a['projectile'], 'interval': a.get('interval')}
    return {'health': creature['health'] * scaling['health_multiplier'], 'attacks': attacks}
