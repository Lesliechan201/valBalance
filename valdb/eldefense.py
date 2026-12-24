"""Every Epic Loot defense, with the server's values, for the armor page.

table() reads the server's Epic Loot config (magiceffects, shardstones, loottables and legendaries, each with
its patches) and returns what web/armor.html embeds as DATA.el. No roll value is written here: the registry
below only names the effects, says where each one sits in the damage formula and whether hits to die counts it.

Order of a creature's hit on a player (EpicLoot SharedCharacterRpcDamagePatch, vanilla Character.RPC_Damage,
EpicLoot SharedPlayerPostArmorDamagePatch); valdb/armorview.epicloot.js follows it:
  1 conversion, 2 avoid, 3 % resistance, 4 night, 5 offset, 6 difficulty, 7 eitr barrier, 8 block,
  9 gear and effect modifiers, 10 armor, 11 eitr shield, 12 coins, 13 health.
"""
import json
import re
from pathlib import Path

from . import presets

RARITIES = ('Magic', 'Rare', 'Epic', 'Legendary', 'Mythic', 'Ancient')
# Groups: htd = counted in hits to die, avg = only in the average, via = changes eitr or slowdown that HTD uses,
# block = only when blocking, sustain = healing panel, other = listed only.
STEPS = {'convert': '1 Damage conversion', 'avoid': '2 Avoid', 'resist': '3 Resistance %', 'night': '4 Night reduction',
         'offset': '5 Offset', 'barrier': '7 Eitr barrier (before armor)', 'block': '8 Block', 'mods': '9 Gear modifiers',
         'armor': '10 Armor', 'shield': '11 Eitr shield (after armor)', 'coins': '12 Coins (after armor)',
         'health': '13 Max health', 'eitr': 'Eitr pool', 'regen': 'Eitr regen', 'slow': 'Slowdown', 'heal': 'Healing',
         'dodge': 'On a perfect dodge', 'death': 'On death', 'other': 'Outside a creature hit'}
_R = 'Add{}ResistancePercentage'
# type: (name, step, group, unit, note)
EFFECTS = {
    'PhysToFire': ('Physical to fire', 'convert', 'htd', '%', 'Share of blunt, slash and pierce that arrives as fire'),
    'PhysToFrost': ('Physical to frost', 'convert', 'htd', '%', 'Share of blunt, slash and pierce that arrives as frost'),
    'PhysToPoison': ('Physical to poison', 'convert', 'htd', '%', 'Moves damage into poison, which HTD leaves out'),
    'PhysToLightning': ('Physical to lightning', 'convert', 'htd', '%', 'Share of blunt, slash and pierce that arrives as lightning'),
    'AvoidDamageTaken': ('Avoid damage', 'avoid', 'avg', '%', 'Chance to cancel the whole hit'),
    'AvoidDamageTakenLowHealth': ('Avoid damage at low health', 'avoid', 'avg', '%', 'Chance to cancel the whole hit at low health'),
    _R.format('Physical'): ('Physical resistance (PDR)', 'resist', 'htd', '%', 'Blunt, slash and pierce'),
    _R.format('Elemental'): ('Elemental resistance (EDR)', 'resist', 'htd', '%', 'Fire, frost, lightning, poison and spirit'),
    _R.format('Blunt'): ('Blunt resistance', 'resist', 'htd', '%', ''),
    _R.format('Slashing'): ('Slash resistance', 'resist', 'htd', '%', ''),
    _R.format('Piercing'): ('Pierce resistance', 'resist', 'htd', '%', ''),
    _R.format('Fire'): ('Fire resistance', 'resist', 'htd', '%', ''),
    _R.format('Frost'): ('Frost resistance', 'resist', 'htd', '%', ''),
    _R.format('Lightning'): ('Lightning resistance', 'resist', 'htd', '%', ''),
    _R.format('Poison'): ('Poison resistance', 'resist', 'htd', '%', 'Poison is listed beside HTD'),
    _R.format('Spirit'): ('Spirit resistance', 'resist', 'htd', '%', ''),
    'DamageReductionAtNight': ('Damage reduction at night', 'night', 'htd', '%', 'Whole hit, at night only'),
    'OffSetAttack': ('Offset attack', 'offset', 'other', '%', 'Whole hit, only within 0.5 s of the third swing of a combo'),
    'EitrBarrier': ('Eitr barrier', 'barrier', 'htd', '%', 'Takes its share of the raw hit, paid in eitr'),
    'SlightlyWeakToFire': ('Slightly weak to fire', 'mods', 'htd', '', 'Set drawback'),
    'WeakToFire': ('Weak to fire', 'mods', 'htd', '', 'Set drawback'),
    'VeryWeakToFire': ('Very weak to fire', 'mods', 'htd', '', 'Set drawback'),
    'ModifyArmor': ('Armor', 'armor', 'htd', '%', 'Armor of the piece it is on; from a set, of every piece'),
    'ModifyArmorLowHealth': ('Armor at low health', 'armor', 'htd', '%', 'Every piece, once at low health'),
    'ModifyLowHealth': ('Low health starts earlier', 'armor', 'htd', '%', 'Added to the 30% where low health starts'),
    'DayArmor': ('Armor by day', 'armor', 'htd', '%', 'Every piece, by day only'),
    'ArmorFromMovementPenalty': ('Armor from slowdown', 'armor', 'htd', '%', 'Every piece, in full at the reference slowdown'),
    'ReduceArmorIncreaseDamage': ('Less armor for more damage', 'armor', 'htd', '%', 'Takes armor away from every piece'),
    'EitrShield': ('Eitr shield', 'shield', 'htd', '%', 'Share of what is left after armor, paid 1 eitr per damage'),
    'Coinplated': ('Coinplated', 'coins', 'htd', '%', 'Damage blocked per coin, from a share of the purse'),
    'IncreaseHealth': ('Health', 'health', 'htd', '', 'Flat'),
    'BulkUp': ('Bulk up', 'health', 'htd', '%', 'Of base and food health; health regen drops by the same share'),
    'BloodDrinker': ('Blood drinker', 'health', 'htd', '%', 'Heals this share of your damage and takes max health away'),
    'PercentHealth': ('Health %', 'health', 'htd', '%', 'Of the whole pool'),
    'ConvertHealthToEitr': ('Health to eitr', 'health', 'htd', '%', 'Moves max health into eitr'),
    'IncreaseEitr': ('Eitr', 'eitr', 'via', '', 'Flat'),
    'PercentEitr': ('Eitr %', 'eitr', 'via', '%', ''),
    'DeepWell': ('Deep well', 'eitr', 'via', '%', 'More eitr, slower eitr regen'),
    'HeartyEitr': ('Eitr from health', 'eitr', 'via', '%', 'Of max health'),
    'EnergeticEitr': ('Eitr from stamina', 'eitr', 'via', '%', 'Of max stamina'),
    'DartingThoughts': ('Darting thoughts', 'regen', 'via', '%', 'Faster eitr regen, half that share less max eitr'),
    'ModifyEitrRegen': ('Eitr regen', 'regen', 'via', '%', ''),
    'ModifyEitrRegenLowHealth': ('Eitr regen at low health', 'regen', 'via', '%', ''),
    'IncreaseStamina': ('Stamina', 'eitr', 'via', '', 'Counts only through Eitr from stamina'),
    'PercentStamina': ('Stamina %', 'eitr', 'via', '%', 'Counts only through Eitr from stamina'),
    'ModifyMovementSpeed': ('Movement speed', 'slow', 'via', '%', 'Lowers the slowdown that armor from slowdown needs'),
    'ModifyMovementSpeedLowHealth': ('Movement speed at low health', 'slow', 'via', '%', ''),
    'RemoveSpeedPenalty': ('No speed penalty', 'slow', 'via', '', 'The piece stops slowing you'),
    'ModifyBlockPower': ('Block power', 'block', 'block', '%', ''),
    'ModifyBlockPowerLowHealth': ('Block power at low health', 'block', 'block', '%', ''),
    'ModifyBlockForce': ('Block force', 'block', 'block', '%', 'Push back on a block'),
    'ModifyParry': ('Parry', 'block', 'block', '%', 'Block power and force on a parry'),
    'ModifyParryLowHealth': ('Parry at low health', 'block', 'block', '%', ''),
    'ModifyParryWindow': ('Parry window', 'block', 'block', ' ms', 'Added time to parry'),
    'ModifyBlockStaminaUse': ('Block stamina', 'block', 'block', '%', 'Less stamina per block'),
    'Duelist': ('Duelist', 'block', 'block', '%', "Of the weapon's damage as block power, off hand empty"),
    'Warding': ('Warding', 'block', 'block', '%', 'Of max stamina, spent to soak physical damage on a block'),
    'ElementalWarding': ('Elemental warding', 'block', 'block', '%', 'Of max eitr, spent to soak elemental damage on a block'),
    'AnchoredBlock': ('Anchored block', 'block', 'block', '', 'Block power per 1% slowdown'),
    'BurdenedBlock': ('Burdened block', 'block', 'block', '', 'Block power per weight step over the threshold'),
    'BloodBaseBlock': ('Blood block', 'block', 'block', '', 'Block power, costs health to raise the guard'),
    'BloodStaggerBlock': ('Blood stagger block', 'block', 'block', '%', 'Less stagger while blocking, costs health'),
    'Immovable': ('Immovable', 'block', 'block', '', 'No stagger or push while blocking'),
    'LuckyBlock': ('Lucky block', 'block', 'block', '%', 'Chance to stagger the attacker'),
    'PhysToFireOnBlock': ('Physical to fire on block', 'block', 'block', '%', ''),
    'PhysToFrostOnBlock': ('Physical to frost on block', 'block', 'block', '%', ''),
    'PhysToPoisonOnBlock': ('Physical to poison on block', 'block', 'block', '%', ''),
    'PhysToLightningOnBlock': ('Physical to lightning on block', 'block', 'block', '%', ''),
    'AddBlockingSkill': ('Blocking skill', 'block', 'block', '', 'Levels'),
    'BlockAsDodgeAsBlock': ('Block and dodge share skill', 'block', 'block', '%', ''),
    'EitrWeave': ('Eitr weaving', 'block', 'block', '%', 'Of max eitr back on a parry'),
    'ReduceStaggerTaken': ('Less stagger taken', 'block', 'block', '%', 'Blocking or not; stagger is not part of HTD'),
    'EitrGainOnBlock': ('Eitr on block', 'block', 'block', '', 'Per block'),
    'LifeGainOnBlock': ('Health on block', 'heal', 'sustain', '', 'Per block'),
    'ModifyHealthRegen': ('Health regen', 'heal', 'sustain', '%', ''),
    'ModifyHealthRegenLowHealth': ('Health regen at low health', 'heal', 'sustain', '%', ''),
    'AddHealthRegen': ('Health per regen tick', 'heal', 'sustain', '', 'Every 10 s'),
    'DayHealthRegen': ('Health regen by day', 'heal', 'sustain', '%', ''),
    'RestingHealthRegen': ('Health regen while resting', 'heal', 'sustain', '%', ''),
    'BloodMagicLevelIncreasesHealthRegen': ('Health regen from blood magic', 'heal', 'sustain', '%', 'In full at skill 100'),
    'AdrenalineIncreasesHealthRegen': ('Health regen on adrenaline', 'heal', 'sustain', '%', 'Short burst when the trinket fires'),
    'GiantsBlood': ("Giant's blood", 'heal', 'sustain', '', '4% health regen per point'),
    'LifeSteal': ('Life steal', 'heal', 'sustain', '%', 'Of damage dealt'),
    'LifeStealLowHealth': ('Life steal at low health', 'heal', 'sustain', '%', 'Of damage dealt'),
    'LifeGainOnHit': ('Health on hit', 'heal', 'sustain', '', 'Per hit'),
    'HealthGainPerXDamageDone': ('Health per damage dealt', 'heal', 'sustain', '', 'Each time the damage step is reached'),
    'HealthOnEitrUse': ('Health per eitr spent', 'heal', 'sustain', '', 'Each time the eitr step is reached'),
    'DecreaseMeadCooldown': ('Mead cooldown', 'heal', 'sustain', '%', 'Health, stamina and eitr meads can be drunk again sooner'),
    'DecreaseForsakenCooldown': ('Forsaken cooldown', 'other', 'other', '%', 'Your own forsaken power is ready again sooner'),
    'LifeAfterKill': ('Health on kill', 'heal', 'sustain', '', 'Per kill'),
    'LifeSiphon': ('Life siphon', 'heal', 'sustain', '%', 'Of damage dealt to a siphoned target'),
    'EitrLeech': ('Eitr leech', 'heal', 'sustain', '%', 'Of damage dealt, as eitr'),
    'PerfectDodgeGivesHealth': ('Health on perfect dodge', 'dodge', 'sustain', '%', 'Of max health'),
    'PerfectDodgeGivesStamina': ('Stamina on perfect dodge', 'dodge', 'sustain', '%', 'Of max stamina'),
    'PerfectDodgeGivesEitr': ('Eitr on perfect dodge', 'dodge', 'sustain', '%', 'Of max eitr'),
    'PerfectDodgeGivesSpeed': ('Speed on perfect dodge', 'dodge', 'sustain', '%', 'Short burst'),
    'PerfectDodge': ('Stamina regen on perfect dodge', 'dodge', 'sustain', '%', 'Per stack'),
    'DodgeBuff': ('Damage after a dodge', 'dodge', 'sustain', '%', 'For 10 s'),
    'Undying': ('Undying', 'death', 'other', '', 'Back to full health once per 20 minutes; shown as extra hits'),
    'Bulwark': ('Bulwark', 'other', 'other', '', 'Activated: no damage for 5 s'),
    'ReflectDamage': ('Reflect damage', 'other', 'other', '%', 'Sent back, does not lower the hit'),
    'RollCleanse': ('Dodge shortens burning and poison', 'other', 'other', ' s', 'Per roll'),
    'ReduceFallDamage': ('Fall damage', 'other', 'other', '', 'Flat reduction'),
    'FeatherFall': ('Feather fall', 'other', 'other', '', 'No fall damage'),
    'IncreaseHeatResistance': ('Heat resistance', 'other', 'other', '%', 'Lava and Ashlands heat'),
    'Waterproof': ('Waterproof', 'other', 'other', '', 'Not wet in rain'),
    'Warmth': ('Warmth', 'other', 'other', '', 'No cold'),
    'InstantMead': ('Instant mead', 'other', 'other', '', 'At low health'),
    'AutoMead': ('Auto mead', 'other', 'other', '', 'At low health'),
}
# What each gear slot is to Epic Loot: item types, skill, item properties, shardstone slot.
_WEAPON = {'ItemHasBlockPower', 'ItemHasParryPower', 'ItemHasPhysicalDamage', 'ItemUsesStaminaOnAttack', 'ItemUsesDurability'}
SLOTS = {
    'helmet': (('Helmet',), None, {'ItemHasArmor', 'ItemHasNegativeMovementSpeedModifier'}, 'Head'),
    'chest': (('Chest',), None, {'ItemHasArmor', 'ItemHasNegativeMovementSpeedModifier'}, 'Chest'),
    'legs': (('Legs',), None, {'ItemHasArmor', 'ItemHasNegativeMovementSpeedModifier'}, 'Legs'),
    'cape': (('Shoulder',), None, {'ItemHasArmor', 'ItemHasNegativeMovementSpeedModifier'}, 'Shoulders'),
    'utility': (('Utility',), None, {'ItemHasArmor'}, 'Utility'),
    'trinket': (('Trinket',), None, set(), 'Trinket'),
    'shield': (('Shield',), 'Blocking', {'ItemHasBlockPower', 'ItemHasParryPower'}, 'Shield'),
    'tower': (('Shield',), 'Blocking', {'ItemHasBlockPower', 'ItemHasNoParryPower'}, 'Shield'),
    'onehand': (('OneHandedWeapon',), 'Swords', _WEAPON, 'MeleeWeapon'),
    'twohand': (('TwoHandedWeapon',), 'Swords', _WEAPON, 'MeleeWeapon'),
    'bow': (('Bow', 'Bows'), 'Bows', _WEAPON, 'RangedWeapon'),
    'staff': (('TwoHandedWeapon', 'Staff'), 'ElementalMagic',
              (_WEAPON - {'ItemUsesStaminaOnAttack'}) | {'ItemUsesEitrOnAttack', 'ItemHasElementalDamage'}, 'MagicWeapon'),
    'bloodstaff': (('TwoHandedWeapon', 'Staff'), 'BloodMagic',
                   (_WEAPON - {'ItemUsesStaminaOnAttack'}) | {'ItemUsesEitrOnAttack', 'ItemUsesHealthOnAttack'}, 'MagicWeapon'),
}
# Config values EpicLoot falls back to in code when the server's files do not set them.
CODE_CONFIG = {'Coinplated': {'PoolPercent': 10}, 'BloodDrinker': {'MaxHealthPercentPerValue': 2.5, 'MinHealthReduction': 10},
               'EitrBarrier': {'Cooldown': 5, 'MinEitr': 5, 'DamagePerEitr': 1}, 'DeepWell': {'EitrRegenReduction': 30},
               'HealthGainPerXDamageDone': {'DamagePerTrigger': 200}, 'HealthOnEitrUse': {'EitrPerTrigger': 100}}
PATH = re.compile(r"\$((?:\['[^']+'\])+)$")


def effective_json(directory, name):
    """baseconfig/<name>.json with the patches that overwrite one $['A']['B'] path. A required patch to a
    path that is not there raises, so a stale value never reaches the page unnoticed."""
    directory = Path(directory)
    data = json.loads((directory / 'baseconfig' / f'{name}.json').read_text(encoding='utf-8-sig'))
    files = [json.loads(p.read_text(encoding='utf-8-sig')) for p in sorted((directory / 'patches').glob(f'*.{name}.json'))]
    applied = 0
    for file in sorted(files, key=lambda f: f.get('Priority', 0)):
        for patch in file.get('Patches', []):
            match = PATH.match(patch.get('Path', ''))
            if not match or patch.get('Action') != 'Overwrite':
                if name == 'shardstones':
                    raise ValueError(f"{name}: patch not understood: {patch.get('Action')} {patch.get('Path')}")
                continue
            *parents, last = re.findall(r"\['([^']+)'\]", match.group(1))
            node = data
            for key in parents:
                node = node.get(key) if isinstance(node, dict) else None
            if not isinstance(node, dict):
                if patch.get('Require', file.get('RequireAll')):
                    raise ValueError(f"{name}: patch path not found: {patch['Path']}")
                continue
            node[last] = patch['Value']
            applied += 1
    return data, applied


def can_roll(requirements, kind):
    """Whether an effect with these Requirements may roll on a gear slot (rarity is checked apart)."""
    req = requirements or {}
    types, skill, has, _ = SLOTS[kind]
    if req.get('NoRoll'):
        return False
    allowed, excluded = req.get('AllowedItemTypes') or [], req.get('ExcludedItemTypes') or []
    if allowed and not set(types) & set(allowed) or set(types) & set(excluded):
        return False
    if req.get('AllowedItemNames') or req.get('MustHaveEffectTypes'):
        return False
    if req.get('AllowedSkillTypes') and skill not in req['AllowedSkillTypes'] or skill in (req.get('ExcludedSkillTypes') or []):
        return False
    return all((key in has) == bool(value) for key, value in req.items()
               if key.startswith(('ItemHas', 'ItemUses')) and value is not None)


def _ranges(entry):
    """{rarity: [min, max, step]}; an effect without values (yes or no) counts as 1."""
    req = entry.get('Requirements') or {}
    values = {r: v for r, v in (entry.get('ValuesPerRarity') or {}).items() if r in RARITIES and v}
    rarities = [r for r in RARITIES if (not req.get('AllowedRarities') or r in req['AllowedRarities'])
                and r not in (req.get('ExcludedRarities') or [])]
    if not values:
        return {r: [1, 1, 1] for r in rarities}, True
    return {r: [values[r]['MinValue'], values[r]['MaxValue'], values[r].get('Increment', 1)] for r in rarities if r in values}, False


def table(directory):
    """The page's Epic Loot data, or None when the server config is not checked out."""
    directory = Path(directory)
    if not (directory / 'baseconfig' / 'magiceffects.json').is_file():
        return None
    effects, _ = presets.effective_effects(directory / 'baseconfig' / 'magiceffects.json', directory / 'patches')
    shardstones, _ = effective_json(directory, 'shardstones')
    loot, _ = effective_json(directory, 'loottables')
    legendaries, _ = effective_json(directory, 'legendaries')

    fx = {}
    for kind, (name, step, group, unit, note) in EFFECTS.items():
        entry = effects.get(kind) or {}
        ranges, valueless = _ranges(entry) if entry else ({}, False)
        roll = [k for k in SLOTS if can_roll(entry.get('Requirements'), k)] if entry and ranges else []
        fx[kind] = {'n': name, 'st': STEPS[step], 'g': group, 'u': unit, 'd': note, 'roll': roll, 'v': ranges if roll else {},
                    'x': [t for t in (entry.get('Requirements') or {}).get('ExclusiveEffectTypes') or [] if t != kind and t in EFFECTS],
                    'cfg': {**CODE_CONFIG.get(kind, {}), **(entry.get('Config') or {})}, **({'yes': True} if valueless else {})}
    for kind, entry in fx.items():      # exclusion works both ways
        for other in entry['x']:
            if kind not in fx[other]['x']:
                fx[other]['x'].append(kind)

    shards = {}
    for color, shard in shardstones['Shards'].items():
        slots = {}
        for kind, (_, _, _, shard_slot) in SLOTS.items():
            effect = shard.get('UniformEffect') or (shard.get('TypeEffects') or {}).get(shard_slot)
            if effect and effect['EffectType'] in fx:
                slots[kind] = [effect['EffectType'], {r: v for r, v in effect['ValuesPerRarity'].items() if r in shard['Rarities']}]
                fx[effect['EffectType']]['cfg'] = {**fx[effect['EffectType']]['cfg'], **(effect.get('Config') or {})}
        if slots:
            shards[color] = slots

    # Shards.ExclusiveCategories: of these, a player wears one per category (UniqueShardGuard).
    one = {category: [c for c, s in shardstones['Shards'].items() if s.get('Category') == category] for category in ('Boss', 'Unique')}

    sets = {}
    for entry in legendaries.get('LegendarySets', []) + legendaries.get('MythicSets', []):
        bonuses = []
        for bonus in entry['SetBonuses']:
            effect = bonus['Effect']
            if effect['Type'] not in fx:
                continue
            flat = (effect.get('Values') or {}).get('MinValue', 1)
            per = effect.get('ValuesPerRarity') or {}
            bonuses.append([bonus['Count'], effect['Type'], {r: (per.get(r) or {}).get('MinValue', flat) for r in entry['Rarities']}])
        if bonuses:
            sets[entry['ID']] = {'size': max(b['Count'] for b in entry['SetBonuses']), 'b': bonuses}

    # Effects the server gives no way to get (Coinplated today) stay listed; the page says so.
    got = {t for t, e in fx.items() if e['roll']} | {t for s in shards.values() for t, _ in s.values()} | \
          {t for s in sets.values() for _, t, _ in s['b']}
    for kind, entry in fx.items():
        if kind not in got:
            entry['none'] = True
    return {'rarities': list(RARITIES), 'counts': loot['MagicEffectsCount'], 'fx': fx, 'shards': shards, 'one': one, 'sets': sets,
            'biome_rarity': presets.BIOME_RARITY, 'slow_ref': shardstones['Global']['Values']['MovementPenaltyReference']}
