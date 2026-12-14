"""Epic Loot magic-item database and MagicItemComponent string codec.

Database files (EpicLoot/baseconfig): magiceffects.json and shardstones.json. Their format is
both this tool's database and what Epic Loot reads at run time, so they are loaded as-is.

The string stored in an item's mCustomdata under
"randyknapp.mods.epicloot#EpicLoot.MagicItemComponent" is compact JSON (Newtonsoft):
  {"Version":3,"Rarity":<0-5>,"Effects":[{"Version":1,"EffectValue":v,"EffectType":t},...],
   "TypeNameOverride":null,"AugmentedEffectIndex":-1,"AugmentedEffectIndices":[...],
   "TemperedEffectIndices":[...],"DisplayName":"...","LegendaryID":null,"SetID":null,
   "IsUnidentified":false,"SocketCount":n,
   "Sockets":[{"Version":2,"Effect":{...effect...},"SourcePrefab":"<Color>_<Rarity>_ShardStone",
               "SourceRarity":<0-5>,"ShardType":k,"StackMultiplier":m}, ...]}
Socket EffectValue is already multiplied by StackMultiplier.
"""
import json
from pathlib import Path

KEY = 'randyknapp.mods.epicloot#EpicLoot.MagicItemComponent'
RARITIES = ('Magic', 'Rare', 'Epic', 'Legendary', 'Mythic', 'Ancient')
FIELD_ORDER = ('Version', 'Rarity', 'Effects', 'TypeNameOverride', 'AugmentedEffectIndex',
               'AugmentedEffectIndices', 'TemperedEffectIndices', 'DisplayName', 'LegendaryID',
               'SetID', 'IsUnidentified', 'SocketCount', 'Sockets')
TOLERANCE = 1e-3
RUNESTONE_BONUS = 1.08  # observed in exports (36 -> 38.88, 175 -> 189); source rule not located yet


class EpicLootDB:
    def __init__(self, magiceffects, shardstones, sources=None):
        self.effects = {e['Type']: e for e in magiceffects['MagicItemEffects']}
        self.shards = shardstones['Shards']
        self.sources = sources or {}

    @classmethod
    def load(cls, baseconfig_dir):
        folder = Path(baseconfig_dir)
        paths = {name: folder / (name + '.json') for name in ('magiceffects', 'shardstones')}
        data = {name: json.loads(path.read_text(encoding='utf-8-sig')) for name, path in paths.items()}
        return cls(data['magiceffects'], data['shardstones'], {n: str(p) for n, p in paths.items()})

    def value_range(self, effect_type, rarity):
        values = self.effects.get(effect_type, {}).get('ValuesPerRarity')
        if not values:
            return None
        entry = values.get(rarity)
        return entry and (entry['MinValue'], entry['MaxValue'], entry.get('Increment'))

    def shard_value(self, source_prefab, category):
        """(effect_type, value at StackMultiplier 1) for a shardstone in an item category."""
        parts = source_prefab.split('_')
        if len(parts) < 3 or parts[-1] != 'ShardStone':
            raise ValueError('Unrecognised shardstone prefab ' + source_prefab)
        color, rarity = '_'.join(parts[:-2]), parts[-2]
        shard = self.shards.get(color)
        if shard is None:
            raise ValueError('Unknown shard colour ' + color)
        entry = shard.get('TypeEffects', {}).get(category) or shard.get('UniformEffect')
        if entry is None:
            raise ValueError(f'{color} shard has no effect for {category}')
        if rarity not in entry['ValuesPerRarity']:
            raise ValueError(f'{color} shard has no {rarity} value')
        return entry['EffectType'], entry['ValuesPerRarity'][rarity]


def shard_category(item):
    """Item record (from unity_items) -> shardstones.json TypeEffects key."""
    kind, skill = item.get('item_type'), item.get('skill')
    simple = {'Helmet': 'Head', 'Chest': 'Chest', 'Legs': 'Legs', 'Shoulder': 'Shoulders',
              'Utility': 'Utility', 'Trinket': 'Trinket', 'Shield': 'Shield'}
    if kind in simple:
        return simple[kind]
    if kind == 'Bow' or skill in ('Bows', 'Crossbows'):
        return 'RangedWeapon'
    if skill in ('ElementalMagic', 'BloodMagic'):
        return 'MagicWeapon'
    if kind in ('OneHandedWeapon', 'TwoHandedWeapon', 'TwoHandedWeaponLeft', 'Torch'):
        return 'MeleeWeapon'
    return None


# ---- codec -------------------------------------------------------------------------------

def decode(text):
    if not text:
        return None
    data = json.loads(text)
    if not isinstance(data, dict) or 'Effects' not in data or 'Rarity' not in data:
        raise ValueError('Not a MagicItemComponent string')
    return data


def encode(magic):
    """Compact JSON in Epic Loot's field order. Unknown extra fields are kept at the end."""
    ordered = {k: magic[k] for k in FIELD_ORDER if k in magic}
    ordered.update({k: v for k, v in magic.items() if k not in ordered})
    return json.dumps(ordered, separators=(',', ':'), ensure_ascii=False)


def effect(effect_type, value):
    return {'Version': 1, 'EffectValue': float(value), 'EffectType': effect_type}


def build_effect(db, effect_type, rarity, value=None):
    """Effect at a given rarity; value defaults to the rarity maximum and must be in range."""
    if effect_type not in db.effects:
        raise ValueError('Unknown effect ' + effect_type)
    limits = db.value_range(effect_type, rarity)
    if value is None:
        if limits is None:
            raise ValueError(effect_type + ' has no rolled value; pass value explicitly')
        value = limits[1]
    elif limits and not limits[0] - TOLERANCE <= value <= limits[1] + TOLERANCE:
        raise ValueError(f'{effect_type} {value} outside {rarity} range {limits[0]}-{limits[1]}')
    return effect(effect_type, value)


def build_socket(db, source_prefab, category, stack_multiplier=1.0, shard_type=0):
    effect_type, value = db.shard_value(source_prefab, category)
    rarity = source_prefab.split('_')[-2]
    return {'Version': 2, 'Effect': effect(effect_type, value * stack_multiplier),
            'SourcePrefab': source_prefab, 'SourceRarity': RARITIES.index(rarity),
            'ShardType': shard_type, 'StackMultiplier': float(stack_multiplier)}


def build_magic_item(rarity, effects, display_name, sockets=(), socket_count=None,
                     augmented=(), tempered=()):
    """Assemble a MagicItemComponent string from built effects and sockets."""
    return encode({'Version': 3, 'Rarity': RARITIES.index(rarity), 'Effects': list(effects),
                   'TypeNameOverride': None, 'AugmentedEffectIndex': -1,
                   'AugmentedEffectIndices': list(augmented), 'TemperedEffectIndices': list(tempered),
                   'DisplayName': display_name, 'LegendaryID': None, 'SetID': None,
                   'IsUnidentified': False,
                   'SocketCount': len(sockets) if socket_count is None else socket_count,
                   'Sockets': list(sockets)})


# ---- validation --------------------------------------------------------------------------

def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _range_finding(db, kind, value, rarity, where, tags=()):
    """Compare a rolled value with magiceffects.json. None when it fits."""
    limits = db.value_range(kind, rarity)
    if limits is None:
        return None
    low, high, step = limits
    suffix = f" ({', '.join(tags)})" if tags else ''
    if value > high + TOLERANCE:
        return {'level': 'warning', where[0]: where[1],
                'message': f'{kind} {value:g} is {value / high:.3f}x the {rarity} maximum {high:g}{suffix}'}
    if value < low - TOLERANCE:
        return {'level': 'warning', where[0]: where[1],
                'message': f'{kind} {value:g} below the {rarity} minimum {low:g}{suffix}'}
    if step and abs((value - low) / step - round((value - low) / step)) > 0.01:
        return {'level': 'note', where[0]: where[1],
                'message': f'{kind} {value:g} is between {rarity} roll steps of {step:g}{suffix}'}
    return None


def validate(db, magic, item):
    """Check a decoded item against the database. Returns (totals, findings).

    Levels:
      error   - the data cannot be interpreted (bad rarity, non-numeric value); import stops.
      warning - valid data that the database does not explain (effect missing from
                magiceffects.json, value outside the configured range, shard value mismatch).
                The item's own value is kept: it is what the player actually has.
      note    - unusual but expected (tempered/augmented, off-step rolls, item-type rules).
    """
    findings, totals = [], {}
    rarity_index = magic.get('Rarity')
    if not isinstance(rarity_index, int) or not 0 <= rarity_index < len(RARITIES):
        return {}, [{'level': 'error', 'message': f'Unknown rarity {rarity_index}'}]
    rarity = RARITIES[rarity_index]
    tempered = set(magic.get('TemperedEffectIndices') or [])
    augmented = set(magic.get('AugmentedEffectIndices') or [])
    for index, entry in enumerate(magic.get('Effects') or []):
        kind, value = entry.get('EffectType'), entry.get('EffectValue')
        if not isinstance(kind, str) or not _number(value):
            findings.append({'level': 'error', 'message': f'Effect {index} has no type or numeric value'})
            continue
        totals[kind] = totals.get(kind, 0) + value
        definition = db.effects.get(kind)
        if definition is None:
            findings.append({'level': 'warning', 'effect': kind,
                             'message': f'{kind} is not in magiceffects.json (added by another mod?)'})
            continue
        allowed = definition.get('Requirements', {}).get('AllowedItemTypes')
        if allowed and item.get('item_type') not in allowed and not (
                'Staff' in allowed and item.get('skill') in ('ElementalMagic', 'BloodMagic')):
            findings.append({'level': 'note', 'effect': kind,
                             'message': f"Item type {item.get('item_type')} not in AllowedItemTypes"})
        tags = [t for t, s in (('tempered', tempered), ('augmented', augmented)) if index in s]
        finding = _range_finding(db, kind, value, rarity, ('effect', kind), tags)
        if finding:
            findings.append(finding)
    category = shard_category(item)
    sockets = magic.get('Sockets') or []
    if len(sockets) > (magic.get('SocketCount') or 0):
        findings.append({'level': 'warning', 'message': 'More sockets filled than SocketCount'})
    for socket in sockets:
        entry, prefab = socket.get('Effect') or {}, socket.get('SourcePrefab', '')
        kind, value = entry.get('EffectType'), entry.get('EffectValue')
        if not isinstance(kind, str) or not _number(value):
            findings.append({'level': 'error', 'socket': prefab, 'message': 'Socket effect has no type or numeric value'})
            continue
        totals[kind] = totals.get(kind, 0) + value
        if prefab.startswith('EtchedRunestone'):
            # Etched runestones carry an ordinary magic effect rolled at the stone's rarity.
            stone_rarity = prefab[len('EtchedRunestone'):]
            if stone_rarity not in RARITIES:
                findings.append({'level': 'warning', 'socket': prefab, 'message': 'Unknown runestone rarity'})
            elif kind not in db.effects:
                findings.append({'level': 'warning', 'socket': prefab,
                                 'message': f'{kind} is not in magiceffects.json'})
            else:
                finding = _range_finding(db, kind, value, stone_rarity, ('socket', prefab), ('etched runestone',))
                limits = db.value_range(kind, stone_rarity)
                if finding and limits and value <= limits[1] * RUNESTONE_BONUS + TOLERANCE:
                    finding['level'] = 'note'  # observed: etched stones roll up to 8% over the table
                if finding:
                    findings.append(finding)
            continue
        try:
            expected_type, base = db.shard_value(prefab, category)
        except ValueError as error:
            findings.append({'level': 'warning', 'socket': prefab, 'message': str(error)})
            continue
        expected = base * socket.get('StackMultiplier', 1.0)
        if kind != expected_type or abs(value - expected) > TOLERANCE:
            findings.append({'level': 'warning', 'socket': prefab,
                             'message': f'{kind} {value:g}; shardstones.json gives {expected_type} {expected:g}'})
    return totals, findings
