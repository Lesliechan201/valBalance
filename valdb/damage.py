"""Staged hit-damage model (before skill roll and target defenses).

Every modifier applies at each stage it can reach; ModifyDamage never applies twice.

  1. Base damage at quality: base + per_level * (quality - 1).
  2. Epic Loot added damage (AddFireDamage, AddPoisonDamage...): % of the original total.
  3. Physical stage, blunt/slash/pierce:
       x (1 + ModifyPhysicalDamage + ModifyDamage + specific type modifier)
  4. Conversions (Fader NecroticFire): the highest physical type, already modified in
     step 3, is removed and added as value x amount to fire AND to poison.
  5. Elemental stage, ELEMENTAL types:
       damage that was already elemental x (1 + ModifyElementalDamage + ModifyDamage + specific)
       converted damage                   x (1 + ModifyElementalDamage + specific)
     Converted damage already received ModifyDamage in step 3, so it gets no second dose.
  6. Valheim multipliers that scale the whole hit: attack multiplier, missing-health bonus.

ModifyDamage here means ModifyDamage + CoinHoarder bonus + DodgeBuff (when active), the
same general increase weapon.py uses.

Example: 100 blunt, ModifyPhysicalDamage 10%, ModifyDamage 0, NecroticFire 1.0,
ModifyElementalDamage 20% -> 110 blunt -> 110 fire + 110 poison -> 132 fire + 132 poison.
"""
from . import conversions

TYPES = ('blunt', 'slash', 'pierce', 'fire', 'frost', 'lightning', 'poison', 'spirit')
PHYSICAL = ('blunt', 'slash', 'pierce')
# Damage types ModifyElementalDamage reaches. Assumed: every non-physical type. Confirm in game.
ELEMENTAL = ('fire', 'frost', 'lightning', 'poison', 'spirit')
SPECIFIC = {'blunt': 'ModifyBluntDamage', 'slash': 'ModifySlashingDamage', 'pierce': 'ModifyPiercingDamage',
            'fire': 'ModifyFireDamage', 'frost': 'ModifyFrostDamage', 'lightning': 'ModifyLightningDamage',
            'poison': 'ModifyPoisonDamage', 'spirit': 'ModifySpiritDamage'}


def coin_bonus(coin_hoarder, coins):
    import weapon  # existing model; same CoinHoarder curve
    return weapon.coin_bonus(coin_hoarder, coins)


def hit(weapon, effects, coins=0, dodge_buff_active=False, missing_health=0.0):
    """Per-type damage of one hit before skill roll and target defenses.

    weapon:  base_damage, per_quality, quality, attack_damage_multiplier, damage_per_missing_hp
    effects: Epic Loot totals by effect name (as summed from equipped items)
    Returns {'damage': {...}, 'stages': {...}} so every step can be shown or checked.
    """
    q = weapon['quality'] - 1
    base = {t: weapon['base_damage'].get(t, 0.0) + q * weapon['per_quality'].get(t, 0.0) for t in TYPES}
    original = sum(base.values())
    added = dict(base)
    for effect, kind in (('AddBluntDamage', 'blunt'), ('AddSlashingDamage', 'slash'),
                         ('AddPiercingDamage', 'pierce'), ('AddFireDamage', 'fire'),
                         ('AddFrostDamage', 'frost'), ('AddLightningDamage', 'lightning'),
                         ('AddPoisonDamage', 'poison'), ('AddSpiritDamage', 'spirit')):
        added[kind] += original * effects.get(effect, 0.0) / 100

    general = effects.get('ModifyDamage', 0.0) / 100 + coin_bonus(effects.get('CoinHoarder', 0.0), coins)
    if dodge_buff_active:
        general += effects.get('DodgeBuff', 0.0) / 100
    physical_mod = effects.get('ModifyPhysicalDamage', 0.0) / 100
    elemental_mod = effects.get('ModifyElementalDamage', 0.0) / 100

    def specific(kind):
        return effects.get(SPECIFIC[kind], 0.0) / 100

    physical = dict(added)
    for t in PHYSICAL:
        physical[t] = added[t] * (1 + physical_mod + general + specific(t))

    converted_into = {t: 0.0 for t in TYPES}
    after_conversion, applied = conversions.apply_all(physical, {'necrotic_fire': effects.get('NecroticFire', 0.0)})
    for change in applied:
        converted_into['fire'] += change['added_fire']
        converted_into['poison'] += change['added_poison']

    final = dict(after_conversion)
    for t in ELEMENTAL:
        native = after_conversion[t] - converted_into[t]
        final[t] = (native * (1 + elemental_mod + general + specific(t))
                    + converted_into[t] * (1 + elemental_mod + specific(t)))
    for t in TYPES:
        if t not in PHYSICAL and t not in ELEMENTAL:
            final[t] *= 1 + general + specific(t)

    scale = weapon.get('attack_damage_multiplier', 1.0) * (1 + missing_health * weapon.get('damage_per_missing_hp', 0.0))
    final = {t: v * scale for t, v in final.items()}
    return {'damage': final,
            'stages': {'base': base, 'added': added, 'physical_modified': physical,
                       'after_conversion': after_conversion, 'conversions': applied,
                       'modifiers': {'general': general, 'physical': physical_mod, 'elemental': elemental_mod,
                                     'scale': scale}}}
