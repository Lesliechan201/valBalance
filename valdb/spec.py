"""Build a player profile from a hand-written spec (players/player-template.yaml format).

The result has the same shape valdb.importer writes, so valdb.ttd reads either. Item stats
come from db/items.yaml at the given quality; Epic Loot effects are taken from each item's
'effects' map as written.
"""
from .importer import ARMOR_SLOTS, BASE_HEALTH, BASE_STAMINA, stats_at

# Player.UpdateFood: a food gives its listed health x (time left / burn time) ^ 0.3.
FOOD_DECAY_EXPONENT = 0.3
# Food.CanEatAgain: a food can be eaten again once less than half its burn time is left.
# full = just eaten; refresh = the earliest moment it can be eaten again (0.5 ^ 0.3 = 81.2%).
FOOD_STATES = {'full': 1.0, 'refresh': 0.5 ** FOOD_DECAY_EXPONENT}


def build(spec, items, biome=None, preset=None, effects_table=None, food_state='full'):
    """biome: used when the spec's foods are 'best' (the best foods of that biome).
    preset: overrides the spec's 'preset' (vanilla, weak...); needs effects_table.
    food_state: a FOOD_STATES key; scales food health only (stamina and eitr are not used)."""
    if food_state not in FOOD_STATES:
        raise ValueError(f'Unknown food state {food_state!r}; known: {", ".join(FOOD_STATES)}')
    equipment, totals = {'extra': []}, {}
    if spec.get('foods') == 'best':
        from .templates import best_foods
        spec = dict(spec, foods=best_foods(biome or spec.get('biome')))
    entries = [(slot, item) for slot, item in (spec.get('equipment') or {}).items() if slot != 'extra' and item]
    entries += [(e.get('slot', 'extra'), e) for e in (spec.get('equipment') or {}).get('extra') or []]
    for slot, item in entries:
        record = items.get(item['prefab'])
        if record is None:
            raise ValueError(f"{item['prefab']} is not in db/items.yaml")
        quality = int(item.get('quality') or 1)
        resolved = {'prefab': item['prefab'], 'quality': quality, 'item_type': record['item_type'],
                    **stats_at(record, quality), 'epicloot': {'effects': dict(item.get('effects') or {})}}
        resolved.update(item.get('stats') or {})
        for name, value in resolved['epicloot']['effects'].items():
            totals[name] = totals.get(name, 0) + value
        if slot in equipment or slot == 'extra':
            equipment['extra'].append(dict(resolved, slot=slot))
        else:
            equipment[slot] = resolved
    foods = []
    for food in spec.get('foods') or []:
        record = items.get(food['prefab'])
        if record is None or not record.get('food'):
            raise ValueError(f"{food['prefab']} is not a food in db/items.yaml")
        foods.append({'prefab': food['prefab'], **record['food'], **{k: v for k, v in food.items() if k != 'prefab'}})
    for name, value in (spec.get('effects') or {}).items():
        totals[name] = totals.get(name, 0) + value
    preset = preset or spec.get('preset') or 'vanilla'
    if preset != 'vanilla':
        from .presets import preset_effects
        pieces = [i for s, i in equipment.items() if s != 'extra' and i] + equipment['extra']
        for name, value in preset_effects(preset, pieces, effects_table or {}, biome or spec.get('biome')).items():
            totals[name] = totals.get(name, 0) + value
    food_health = sum(f['health'] or 0 for f in foods) * FOOD_STATES[food_state]
    return {'schema_version': 1, 'name': spec['name'], 'preset': preset, 'tier': spec.get('tier'), 'biome': spec.get('biome'),
            'skills': spec.get('skills') or {}, 'equipment': equipment, 'foods': foods, 'food_state': food_state,
            'totals': {'armor_before_effects': sum((equipment.get(s) or {}).get('armor', 0) for s in ARMOR_SLOTS),
                       'food_health': food_health, 'health_before_effects': BASE_HEALTH + food_health,
                       'stamina_before_effects': BASE_STAMINA + sum(f['stamina'] or 0 for f in foods),
                       'epicloot_effects': totals},
            'overrides': spec.get('overrides') or {}}
