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

Typical distance: World reads the world radius and biome distance ranges (Expand World) and weights
each distance band by its ring area inside the biome. Death novas: nova_base, nova_power, novas.
"""
import math
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = ROOT.parent / 'valheim_server' / 'config' / 'server'
CFG_KEYS = ('EnemyHealthMultiplier', 'EnemyDamageLevelMultiplier', 'BossEnemyHealthMultiplier',
            'BossEnemyDamageMultiplier', 'MaxLevel', 'MaxBossLevel')
OPTIONAL_CFG = {'EnableDistanceLevelScalingBonus': False, 'MaxMajorModifiersPerCreature': 1.0,
                'MaxMajorModifiersPerBoss': 0.0, 'LimitCreatureModifiersToCreatureStarLevel': True,
                'MaxMinorModifiersPerCreature': 1.0, 'MaxMinorModifiersPerBoss': 0.0}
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
        name, value = name.strip(), value.strip()
        if name in CFG_KEYS:
            values[name] = float(value)
        elif name in OPTIONAL_CFG:
            values[name] = value.lower() == 'true' if isinstance(OPTIONAL_CFG[name], bool) else float(value)
    for name, default in OPTIONAL_CFG.items():
        values.setdefault(name, default)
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
# its average, an equal share to each (ElementalChaos.cs rolls fire, frost, lightning, spirit, poison).
INFUSIONS = {'Fire': 'fire', 'Frost': 'frost', 'Poison': 'poison', 'Lightning': 'lightning'}
CHAOS = ('fire', 'frost', 'lightning', 'spirit', 'poison')

# Death novas (SLS DeathNova.cs): {modifier: (element, blunt fraction, element fraction)} of
# base x power x enemy damage rate.
NOVAS = {'FireNova': ('fire', 0.25, 0.5), 'PoisonNova': ('poison', 0.16, 1.0),
         'FrostNova': ('frost', 0.25, 0.5), 'LightningNova': ('lightning', 0.16, 0.5)}


def nova_base(attacks):
    """(weapon damage a death nova scales from, how it was found) for a creatures.yaml attack table.

    SLSExtensions.EstimateCharacterDamage(Average): the mean over m_defaultItems of the item prefab's
    physical + 0.5 x elemental damage (poison and spirit included), 0-500, no stars. Items without an
    attack are not in the data, so a gap in the list counts as an item with no damage ('gaps').
    With no default damage the source takes the weapon in hand (elements whole, spirit / 2,
    poison / 6); which random weapon that is varies, so it is the mean of those that hit ('random').
    0 = neither ('none'): the source then uses 10 x level.
    """
    default, other = {}, {}
    for attack in attacks.values():
        d = {k[2:]: float(v or 0) for k, v in attack['base_damage'].items()}
        g = lambda *keys: sum(d.get(k, 0.0) for k in keys)
        slot = re.fullmatch(r'm_defaultItems\[(\d+)\]', attack['equipment_source'])
        if slot:
            default[int(slot[1])] = (g('damage', 'blunt', 'slash', 'pierce')
                                     + 0.5 * g('fire', 'frost', 'lightning', 'poison', 'spirit'))
        else:
            other[attack['item']] = (g('blunt', 'slash', 'pierce', 'fire', 'frost', 'lightning')
                                     + g('spirit') / 2 + g('poison') / 6)
    clamp = lambda v: min(max(v, 0.0), 500.0)
    if sum(default.values()) > 0:
        count = max(default) + 1
        return clamp(sum(default.values()) / count), 'default' if count == len(default) else 'gaps'
    hits = [v for v in other.values() if v > 0]
    return (clamp(sum(hits) / len(hits)), 'random') if hits else (0.0, 'none')


class World:
    """World radius (metres) and biome distance ranges from the server's Expand World config."""
    RADIUS = 10000.0

    def __init__(self, radius=RADIUS, entries=()):
        self.radius, self.entries = radius, list(entries or ())

    @classmethod
    def load(cls, sls_dir=DEFAULT_DIR):
        sls_dir, radius, entries = Path(sls_dir), cls.RADIUS, []
        size, biomes = sls_dir / 'expand_world_size.cfg', sls_dir / 'expand_world' / 'expand_world.yaml'
        if size.exists():
            found = re.search(r'^World radius\s*=\s*([\d.]+)', size.read_text(encoding='utf-8-sig'), re.M)
            radius = float(found[1]) if found else radius
        if biomes.exists():
            entries = yaml.safe_load(biomes.read_text(encoding='utf-8-sig')) or []
        return cls(radius, entries)

    def ranges(self, biome):
        """[(inner, outer)] metres from the world centre, disjoint; the whole world when not configured.

        The first matching entry wins, so an earlier entry with no other condition than distance ends
        the ones after it. An off-centre circle is reduced to the distances it can reach.
        """
        spans, taken = [], []
        for entry in self.entries:
            offset = math.hypot(float(entry.get('centerX', 0)), float(entry.get('centerY', 0)))
            low = max(0.0, float(entry.get('minDistance', 0)) - offset)
            high = min(1.0, float(entry.get('maxDistance', 1)) + offset)
            if low >= high:
                continue
            if str(entry.get('biome', '')).lower() == str(biome).lower():
                spans += _outside((low, high), taken + spans)
            elif not offset and not any(k in entry for k in ('amount', 'minAltitude', 'maxAltitude', 'minSector', 'maxSector')):
                taken.append((low, high))
        return [(a * self.radius, b * self.radius) for a, b in sorted(spans)] or [(0.0, self.radius)]

    def band_weights(self, biome, bands):
        """Share of the biome's ring area in each distance band; bands = ascending start distances."""
        ends = list(bands[1:]) + [math.inf]
        areas = [sum(max(0.0, min(b, end) ** 2 - max(a, start) ** 2) if min(b, end) > max(a, start) else 0.0
                     for a, b in self.ranges(biome)) for start, end in zip(bands, ends)]
        return [area / sum(areas) for area in areas]


def _outside(span, blocks):
    """The parts of span not covered by blocks."""
    parts = [span]
    for low, high in blocks:
        parts = [(a, b) for x, y in parts for a, b in ((x, min(y, low)), (max(x, high), y)) if a < b]
    return parts


def typical_chances(chances, weights):
    """{stars: % of spawns}: the star_chances tables averaged with one weight per band."""
    out = {}
    for (_, table), weight in zip(chances, weights):
        for stars, pct in table.items():
            out[stars] = out.get(stars, 0.0) + pct * weight
    return out


def most_common(table):
    """The star count with the highest chance; the lower one on a tie."""
    return min(table, key=lambda s: (-round(table[s], 6), s))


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

    def major_infusions(self, prefab, biome, stars, boss=False):
        """Elemental majors a creature at this star count has or can roll (CreatureModifiers.SelectModifiers).

        Returns (required, optional, free): [[element or 'chaos', power]] for the guaranteed majors and
        for the rollable ones, and how many more majors it can roll. Required majors use up the
        MaxMajorModifiers slots first, and with LimitCreatureModifiersToCreatureStarLevel a creature
        has at most one modifier per star. Power = basePower + perlevelPower x level, chaos capped at 5.
        """
        section = ci(self.modifiers, 'majorModifiers') or {}

        def power(name):
            config = ci(ci(section, name, {}), 'config') or {}
            value = float(ci(config, 'basePower', 0) or 0) + float(ci(config, 'perlevelPower', 0) or 0) * (stars + 1)
            return min(value, 5.0) if name == 'ElementalChaos' else value

        kind = lambda name: 'chaos' if name == 'ElementalChaos' else INFUSIONS[name]
        required_majors = [n for n, tier in self.required_modifiers(prefab, biome).items() if str(tier).lower() == 'major']
        required = [[kind(n), power(n)] for n in required_majors if n in INFUSIONS or n == 'ElementalChaos']
        cfg = {**OPTIONAL_CFG, **self.cfg}
        slots = int(cfg['MaxMajorModifiersPerBoss' if boss else 'MaxMajorModifiersPerCreature'])
        if cfg['LimitCreatureModifiersToCreatureStarLevel']:
            slots = min(slots, stars)
        free = max(0, slots - len(required_majors))
        optional = [[kind(n), power(n)] for n in list(INFUSIONS) + ['ElementalChaos']
                    if n in section and n not in required_majors
                    and prefab not in (ci(ci(section, n, {}), 'unallowedCreatures') or [])]
        return required, optional, free

    def nova_power(self):
        """{nova: [BasePower, PerlevelPower]} from the minor modifiers; power = base + per x level."""
        out = {}
        for name in NOVAS:
            config = ci(ci(ci(self.modifiers, 'minorModifiers') or {}, name, {}), 'config') or {}
            out[name] = [float(ci(config, 'basePower', 0) or 0), float(ci(config, 'perlevelPower', 0) or 0)]
        return out

    def novas(self, prefab, biome, top, boss=False):
        """{nova: fewest stars it needs}: 0 = guaranteed (required), n = can roll from n stars, absent = never.

        CreatureModifiers.SelectCreatureModifiers: required modifiers use up slots, and with
        LimitCreatureModifiersToCreatureStarLevel each modifier needs a star. top = reachable max stars.
        """
        cfg, section = {**OPTIONAL_CFG, **self.cfg}, ci(self.modifiers, 'minorModifiers') or {}
        required = {n: str(tier).lower() for n, tier in self.required_modifiers(prefab, biome).items()}
        slots = cfg['MaxMinorModifiersPerBoss' if boss else 'MaxMinorModifiersPerCreature']
        own = ci(self.creature(prefab), 'maxMinorModifiers')
        slots = slots if own is None or int(own) < 0 else int(own)
        free = slots > sum(tier == 'minor' for tier in required.values())
        need = len(required) + 1 if cfg['LimitCreatureModifiersToCreatureStarLevel'] else 0
        out = {}
        for name in NOVAS:
            entry = ci(section, name)
            allowed = ci(entry, 'allowedCreatures') or [prefab]
            if required.get(name) == 'minor':
                out[name] = 0
            elif (free and entry and need <= top and prefab in allowed
                  and prefab not in (ci(entry, 'unallowedCreatures') or [])):
                out[name] = max(need, 1)
        return out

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
        """Star cap (LevelSelection.GetMaxCreatureLevel): every cap is in stars; max level = cap + 1.

        CreatureMaxLevelOverride beats everything; bosses ignore the biome cap.
        """
        cap = self.cfg['MaxBossLevel' if boss else 'MaxLevel']
        biome_cap = ci(self.biome(biome), 'biomeMaxLevelOverride')
        creature_cap = ci(self.creature(prefab), 'creatureMaxLevelOverride')
        if biome_cap and not boss:
            cap = biome_cap
        if creature_cap is not None and int(creature_cap) > -1:
            cap = creature_cap
        return int(cap)

    def distance_bands(self):
        """{metres: bonus table}, or {} when either distance switch is off."""
        if not ci(self.levels, 'enableDistanceLevelBonus') or not self.cfg.get('EnableDistanceLevelScalingBonus', True):
            return {}
        bands = ci(self.levels, 'distanceLevelBonus') or {}
        return {int(d): {int(k): float(v) for k, v in t.items()} for d, t in sorted(bands.items(), key=lambda x: int(x[0]))}

    def distance_influence(self, prefab, biome):
        value = 1.0
        for layer in (self.biome('All'), self.biome(biome)):
            v = ci(layer or {}, 'distanceScaleModifier')
            if v is not None:
                value = float(v)
        v = ci(self.creature(prefab), 'distanceScaleModifier')
        return float(v) if v is not None and float(v) != 1 else value

    def reachable_max_stars(self, prefab, biome, boss):
        """Highest star count any spawn can roll, and the distance band (metres, 0 = none) it needs.

        LevelSelection.DetermineLevelRollResult: one roll in [0, 100) walks the table's keys (levels)
        and stops at the first whose chance the roll meets, so a key with chance 0 ends the walk and
        the last key takes what is left. A distance band adds its chances x DistanceScaleModifier and
        adds keys above the table's lowest one (at 0 when the modifier is 0). Night, world rate and
        zone bonuses only scale chances, so they never reach a higher key. Conditional tiers are off
        on the server and not modelled.
        """
        max_level = self.max_stars(prefab, biome, boss) + 1
        best = (0, 0)
        for distance, merged in self._banded_tables(prefab, biome):
            level = 0
            for key in sorted(merged):
                level = min(key, max_level)
                if merged[key] <= 0 or key >= max_level:
                    break
            if level - 1 > best[0]:
                best = (level - 1, distance)
        return best

    def _banded_tables(self, prefab, biome):
        """[(metres, merged chance table)] for no band and each distance band (see reachable_max_stars)."""
        table = {int(k): float(v) for k, v in self.chance_table(prefab, biome)[1].items()}
        influence = self.distance_influence(prefab, biome)
        out = []
        for distance, bonus in [(0, {})] + list(self.distance_bands().items()):
            merged = dict(table)
            lowest = min(merged) if merged else None
            for key, value in bonus.items():
                if key in merged:
                    merged[key] += value * influence
                elif lowest is None or key > lowest:
                    merged[key] = value * influence
            out.append((distance, merged))
        return out

    def star_chances(self, prefab, biome, boss):
        """[(metres, {stars: % of spawns})] for no band and each distance band.

        Same walk as reachable_max_stars: a roll in [0, 100) stops at the first key whose chance it
        meets, so key k takes (what is left) - chance[k]; the last key or the cap takes the rest.
        Night, world rate and zone bonuses are not modelled.
        """
        max_level = self.max_stars(prefab, biome, boss) + 1
        out = []
        for distance, merged in self._banded_tables(prefab, biome):
            chances, left, keys = {}, 100.0, sorted(merged)
            for i, key in enumerate(keys):
                stars = min(key, max_level) - 1
                if key >= max_level or i == len(keys) - 1:
                    chances[stars] = chances.get(stars, 0.0) + left
                    break
                cut = max(merged[key], 0.0)
                if cut < left:
                    chances[stars] = chances.get(stars, 0.0) + left - cut
                    left = cut
                if left <= 0:
                    break
            out.append((distance, chances or {0: 100.0}))
        return out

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
