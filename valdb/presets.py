"""Epic Loot presets for armor-set templates, and the effective Epic Loot effect table.

Effective table = db/epicloot/magiceffects.json with the server's EpicLoot patch files
(<server>/EpicLoot/patches/*.magiceffects.json) applied for simple
"$.MagicItemEffects[?(@.Type == 'X')].Field" Overwrite patches.

Each biome has a loot rarity tier (BIOME_RARITY). "Max" means MaxValue at that rarity; an
effect that cannot roll there (NoRoll, or rarity not in AllowedRarities) counts as 0.

  specific = every specific resistance (blunt, slash, pierce, fire, frost, lightning, poison,
             spirit): one roll each, at the given fraction of that effect's max.
  group    = physical (PDR) and elemental (EDR) resistance: the given fraction of the max
             summed across the set's pieces allowed to roll it (helmet, chest, legs).

  preset    pre-Epic (Magic, Rare)      Epic and later
  vanilla   nothing                     nothing
  weak      specific 50%                group 10% (a single bad PDR/EDR roll; no specific)
  medium    group 40%                   group 40%
  strong    group 80%                   group 80%
"""
import json
import re
from pathlib import Path

PATCH = re.compile(r"\$\.MagicItemEffects\[\?\(@\.Type == '([^']+)'\)\]\.(\w+)$")
GROUPS = ('AddPhysicalResistancePercentage', 'AddElementalResistancePercentage')
SPECIFIC = ('AddBluntResistancePercentage', 'AddSlashingResistancePercentage', 'AddPiercingResistancePercentage',
            'AddFireResistancePercentage', 'AddFrostResistancePercentage', 'AddLightningResistancePercentage',
            'AddPoisonResistancePercentage', 'AddSpiritResistancePercentage')
PRE_EPIC = ('Magic', 'Rare')
# preset: {'pre_epic' | 'epic': {'specific': fraction of one max roll, 'group': fraction of summed max}}
PRESETS = {
    'vanilla': {'pre_epic': {}, 'epic': {}},
    # PDR excludes specific physical and EDR excludes specific elemental resistance, so weak
    # switches from specific rolls to a single bad PDR/EDR roll once those can roll (Epic).
    'weak': {'pre_epic': {'specific': 0.50}, 'epic': {'group': 0.10}},
    'medium': {'pre_epic': {'group': 0.40}, 'epic': {'group': 0.40}},
    'strong': {'pre_epic': {'group': 0.80}, 'epic': {'group': 0.80}},
}
# Loot rarity tier per biome. No biome drops Ancient.
BIOME_RARITY = {'meadows': 'Magic', 'blackforest': 'Rare', 'swamp': 'Rare', 'mountain': 'Epic', 'plains': 'Epic',
                'mistlands': 'Legendary', 'ashlands': 'Legendary', 'deepnorth': 'Mythic'}


def effective_effects(snapshot_path, patch_dir=None):
    data = json.loads(Path(snapshot_path).read_text(encoding='utf-8'))['MagicItemEffects']
    effects = {k: dict(v) for k, v in data.items()} if isinstance(data, dict) else {e['Type']: dict(e) for e in data}
    applied = 0
    if patch_dir and Path(patch_dir).is_dir():
        for path in sorted(Path(patch_dir).glob('*.magiceffects.json')):
            for patch in json.loads(path.read_text(encoding='utf-8')).get('Patches', []):
                match = PATCH.match(patch.get('Path', ''))
                if match and patch.get('Action') == 'Overwrite' and match.group(1) in effects:
                    effects[match.group(1)][match.group(2)] = patch['Value']
                    applied += 1
    return effects, applied


def biome_rarity(biome):
    rarity = BIOME_RARITY.get((biome or '').replace(' ', '').lower())
    if rarity is None:
        raise ValueError(f'No rarity tier for biome {biome!r}; known: {", ".join(BIOME_RARITY)}')
    return rarity


def max_value(entry, rarity):
    """MaxValue at that rarity, or 0 when the effect cannot roll at that rarity."""
    req = entry.get('Requirements') or {}
    if req.get('NoRoll') or (req.get('AllowedRarities') and rarity not in req['AllowedRarities']):
        return 0.0
    return float(((entry.get('ValuesPerRarity') or {}).get(rarity) or {}).get('MaxValue') or 0)


def preset_effects(preset, pieces, effects, biome):
    """{effect: total} a preset adds for the equipped pieces [{'item_type': ...}] at the biome's rarity."""
    if preset not in PRESETS:
        raise ValueError(f'Unknown preset {preset!r}; known: {", ".join(PRESETS)}')
    rarity = biome_rarity(biome)
    rule = PRESETS[preset]['pre_epic' if rarity in PRE_EPIC else 'epic']
    out = {}
    if rule.get('specific'):
        for name in SPECIFIC:
            value = rule['specific'] * max_value(effects.get(name) or {}, rarity)
            if value:
                out[name] = value
    if rule.get('group'):
        for name in GROUPS:
            entry = effects.get(name) or {}
            allowed = set((entry.get('Requirements') or {}).get('AllowedItemTypes') or [])
            count = sum(1 for p in pieces if not allowed or p['item_type'] in allowed)
            value = rule['group'] * max_value(entry, rarity) * count
            if value:
                out[name] = value
    return out
