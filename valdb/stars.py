"""Star Level System (SLS) star floor and per-star scaling.

Reads the server's StarLevelSystem/LevelSettings.yaml and MidnightsFX.StarLevelSystem.cfg.
Keys are matched without regard to case (the file mixes 'BiomeMaxLevelOverride' and
'biomeMaxLevelOverride').

Star floor: chance tables map a star count to its chance. The floor is the highest star
count reached by an unbroken run of 100% entries from 1 star: {1: 100, 2: 100, 3: 10} is 2
stars. Spawn chances above the floor are ignored; the caller adds stars on purpose instead.
The biome table (else defaultCreatureLevelUpChance) sets the floor; a creature's own
customCreatureLevelUpChance can only raise it.

Scaling, as in the SLS source (HealthModifications.cs, DamagePatches.cs), stars = level - 1:
  health = base * BaseHealth + base * HealthPerLevel * stars
  damage = base * (1 + stars * DamagePerLevel) * BaseDamage
HealthPerLevel defaults to EnemyHealthMultiplier (BossEnemyHealthMultiplier for bosses).
DamagePerLevel of 0 falls back to EnemyDamageLevelMultiplier (BossEnemyDamageMultiplier).
Biome 'All' values, then the biome's, then the creature's, each override the one before.
World difficulty level and SLS modifiers (Big, Brutal...) are not applied.
"""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT.parent / 'valheim_server' / 'config' / 'server'
CFG_KEYS = ('EnemyHealthMultiplier', 'EnemyDamageLevelMultiplier', 'BossEnemyHealthMultiplier',
            'BossEnemyDamageMultiplier', 'MaxLevel', 'MaxBossLevel')
DAMAGE_TYPES = {'blunt': 'Blunt', 'slash': 'Slash', 'pierce': 'Pierce', 'fire': 'Fire', 'frost': 'Frost',
                'lightning': 'Lightning', 'poison': 'Poison', 'spirit': 'Spirit'}


def ci(mapping, key, default=None):
    """Case-insensitive dict lookup."""
    if not isinstance(mapping, dict):
        return default
    if key in mapping:
        return mapping[key]
    lowered = key.lower()
    for k, v in mapping.items():
        if isinstance(k, str) and k.lower() == lowered:
            return v
    return default


def parse_cfg(path):
    values = {}
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        name, _, value = line.partition('=')
        name = name.strip()
        if name in CFG_KEYS:
            values[name] = float(value.strip())
    missing = [k for k in CFG_KEYS if k not in values]
    if missing:
        raise ValueError(f'{path} is missing {", ".join(missing)}')
    return values


# Baseline star chance: the highest star count whose chance is at least this (unbroken from 1).
# 100 = guaranteed floor; 10 = "middle of the road" (anything under 10% is ignored).
BASELINE_CHANCE = 10.0


def floor_from_table(table, threshold=100.0):
    stars = 0
    while table and float(table.get(stars + 1, table.get(str(stars + 1), 0)) or 0) >= threshold:
        stars += 1
    return stars


# Guaranteed elemental infusions (requiredModifiers). SLS Flame/Frost/Poison/Lightning.cs:
#   bonus = basePower + perlevelPower * level   (level = stars + 1)
# added as bonus x the hit's total damage (DamageModifications.AddDamagesToHit), after star scaling.
# ElementalChaos adds the same amount to ONE random element per hit, capped at 5x; modelled as
# its average, an equal share to each. Server rule: fire, frost or lightning only. (The local
# SLS source's ElementalChaos.cs list also has spirit and poison.)
INFUSIONS = {'Fire': 'fire', 'Frost': 'frost', 'Poison': 'poison', 'Lightning': 'lightning'}
CHAOS = ('fire', 'frost', 'lightning')


class StarSettings:
    def __init__(self, level_settings, cfg, modifiers=None):
        self.levels = level_settings or {}
        self.cfg = cfg
        self.modifiers = modifiers or {}

    @classmethod
    def load(cls, sls_dir=DEFAULT_DIR):
        sls_dir = Path(sls_dir)
        levels = yaml.safe_load((sls_dir / 'StarLevelSystem' / 'LevelSettings.yaml').read_text(encoding='utf-8'))
        mods_path = sls_dir / 'StarLevelSystem' / 'Modifiers.yaml'
        mods = yaml.safe_load(mods_path.read_text(encoding='utf-8')) if mods_path.exists() else {}
        return cls(levels, parse_cfg(sls_dir / 'MidnightsFX.StarLevelSystem.cfg'), mods)

    def required_modifiers(self, prefab, biome):
        out = {}
        for layer in self._layers(prefab, biome):
            out.update(ci(layer, 'requiredModifiers') or {})
        return out

    def infusions(self, prefab, biome, stars):
        """{damage type: fraction of the hit's total added} from guaranteed modifiers, plus notes."""
        added, notes = {}, []
        for name, tier in self.required_modifiers(prefab, biome).items():
            if name not in INFUSIONS and name != 'ElementalChaos':
                continue
            section = ci(self.modifiers, f'{str(tier).lower()}Modifiers') or {}
            config = ci(ci(section, name, {}), 'config') or {}
            base, per = float(ci(config, 'basePower', 0) or 0), float(ci(config, 'perlevelPower', 0) or 0)
            value = base + per * (stars + 1)
            if name == 'ElementalChaos':
                value = min(value, 5.0)
                for kind in CHAOS:
                    added[kind] = added.get(kind, 0.0) + value / len(CHAOS)
                notes.append(f'ElementalChaos {tier} {value:.0%} (random element; averaged)')
            else:
                added[INFUSIONS[name]] = added.get(INFUSIONS[name], 0.0) + value
                notes.append(f'{name} {tier} +{value:.0%} {INFUSIONS[name]}')
        return added, notes

    def biome(self, name):
        return ci(ci(self.levels, 'biomeConfiguration', {}), name, {}) if name else {}

    def creature(self, prefab):
        return ci(ci(self.levels, 'creatureConfiguration', {}), prefab, {}) or {}

    def _layers(self, prefab, biome):
        return [self.biome('All') or {}, self.biome(biome) or {}, self.creature(prefab)]

    def chance_table(self, prefab, biome):
        for source, layer in (('creature', self.creature(prefab)), ('biome', self.biome(biome))):
            table = ci(layer, 'customCreatureLevelUpChance')
            if table:
                return source, table
        return 'default', ci(self.levels, 'defaultCreatureLevelUpChance', {}) or {}

    def max_stars(self, prefab, biome, boss):
        cap = self.cfg['MaxBossLevel' if boss else 'MaxLevel']
        biome_cap = ci(self.biome(biome), 'biomeMaxLevelOverride')
        creature_cap = ci(self.creature(prefab), 'creatureMaxLevelOverride')
        cap = creature_cap if creature_cap is not None else biome_cap if biome_cap is not None else cap
        return int(cap) - 1

    def floor_stars(self, prefab, biome, threshold=None):
        """The biome's floor (else the default's); a creature's own table can only raise it.

        Note: in SLS itself (LevelSelection.cs) a creature table REPLACES the biome table, so a
        creature entry of {1: 100} spawns at 1 star even in a 3-star biome. The balance tool
        uses the biome as the baseline on purpose.
        """
        threshold = BASELINE_CHANCE if threshold is None else threshold
        biome_table = ci(self.biome(biome), 'customCreatureLevelUpChance')
        base_source, base = ('biome', biome_table) if biome_table else \
            ('default', ci(self.levels, 'defaultCreatureLevelUpChance', {}) or {})
        floor = floor_from_table(base, threshold)
        own = ci(self.creature(prefab), 'customCreatureLevelUpChance')
        if own and floor_from_table(own, threshold) > floor:
            return floor_from_table(own, threshold), 'creature'
        return floor, base_source

    def scaling(self, prefab, biome, stars, boss=False):
        base = {'BaseHealth': 1.0, 'BaseDamage': 1.0}
        per = {'HealthPerLevel': self.cfg['BossEnemyHealthMultiplier' if boss else 'EnemyHealthMultiplier'],
               'DamagePerLevel': 0.0}
        received = {t: 1.0 for t in DAMAGE_TYPES}
        for layer in self._layers(prefab, biome):
            for key in base:
                value = ci(ci(layer, 'creatureBaseValueModifiers', {}), key)
                if value is not None:
                    base[key] = float(value)
            for key in per:
                value = ci(ci(layer, 'creaturePerLevelValueModifiers', {}), key)
                if value is not None:
                    per[key] = float(value)
            mods = ci(layer, 'damageRecievedModifiers') or ci(layer, 'damageReceivedModifiers') or {}
            for kind, label in DAMAGE_TYPES.items():
                value = ci(mods, label)
                if value is not None:
                    received[kind] = float(value)
        damage_per_star = per['DamagePerLevel'] or self.cfg['BossEnemyDamageMultiplier' if boss else 'EnemyDamageLevelMultiplier']
        return {'stars': stars,
                'health_multiplier': base['BaseHealth'] + per['HealthPerLevel'] * stars,
                'damage_multiplier': (1 + stars * damage_per_star) * base['BaseDamage'],
                'health_per_star': per['HealthPerLevel'], 'damage_per_star': damage_per_star,
                'base_health': base['BaseHealth'], 'base_damage': base['BaseDamage'],
                'damage_received': received}
