"""Damage conversions applied to a hit after Epic Loot added damage and ModifyDamage.

NecroticFire (Fader shardstone, shardstones.json -> Shards.Fader.UniformEffect):
  converts 100% of the hit's highest physical damage type into fire AND poison, each at
  value x that amount. The physical damage is removed, not kept.
  Example at Ancient (1.2): 200 blunt -> 0 blunt, +240 fire, +240 poison.
  Several Fader shards add their values together.

Assumptions to confirm in game:
  - Applied after added-damage % and ModifyDamage, before target resistances.
  - "Physical" means blunt, slash and pierce; ties go to the first of blunt, slash, pierce.
"""
PHYSICAL = ('blunt', 'slash', 'pierce')


def necrotic_fire(damage, value):
    """Return a new damage-by-type dict with the conversion applied, plus what changed."""
    if not value:
        return dict(damage), None
    if value < 0:
        raise ValueError('NecroticFire value must not be negative')
    source = max(PHYSICAL, key=lambda t: damage.get(t, 0))  # max() keeps the first on ties
    amount = damage.get(source, 0)
    if amount <= 0:
        return dict(damage), None
    out = dict(damage)
    out[source] = 0.0
    out['fire'] = out.get('fire', 0) + amount * value
    out['poison'] = out.get('poison', 0) + amount * value
    return out, {'effect': 'NecroticFire', 'value': value, 'converted': source,
                 'amount': amount, 'added_fire': amount * value, 'added_poison': amount * value}


def apply_all(damage, effects):
    """Every conversion the tool knows, in order. Returns (damage, list of applied conversions)."""
    applied = []
    damage, change = necrotic_fire(damage, effects.get('necrotic_fire', 0))
    if change:
        applied.append(change)
    return damage, applied
