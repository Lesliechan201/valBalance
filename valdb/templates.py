"""Generate the default armor-set templates (players/sets/<set>.yaml).

    python -m valdb.templates            # writes every vanilla set at quality 2

One template per vanilla armor set: helmet, chest, legs, cape at quality 2 (QUALITY), no
Epic Loot (preset: vanilla). Foods are 'best': valdb.ttd swaps in the best health foods of
the biome you run against (BEST_FOODS). Bespoke sets are hand-written files in the same
format; add a row to SETS to make a new default.
"""
import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'players' / 'sets'
# Highest upgrade reachable while a set's biome is current (progression and resources).
QUALITY = 2

# name: (biome, helmet, chest, legs, cape)
SETS = {
    'meadows-rags': ('Meadows', None, 'ArmorRagsChest', 'ArmorRagsLegs', 'CapeDeerHide'),
    'meadows-leather': ('Meadows', 'HelmetLeather', 'ArmorLeatherChest', 'ArmorLeatherLegs', 'CapeDeerHide'),
    'blackforest-troll': ('BlackForest', 'HelmetTrollLeather', 'ArmorTrollLeatherChest', 'ArmorTrollLeatherLegs', 'CapeTrollHide'),
    'blackforest-bronze': ('BlackForest', 'HelmetBronze', 'ArmorBronzeChest', 'ArmorBronzeLegs', 'CapeTrollHide'),
    'swamp-iron': ('Swamp', 'HelmetIron', 'ArmorIronChest', 'ArmorIronLegs', 'CapeTrollHide'),
    'swamp-root': ('Swamp', 'HelmetRoot', 'ArmorRootChest', 'ArmorRootLegs', 'CapeTrollHide'),
    'mountain-silver': ('Mountain', 'HelmetDrake', 'ArmorWolfChest', 'ArmorWolfLegs', 'CapeWolf'),
    'mountain-fenris': ('Mountain', 'HelmetFenring', 'ArmorFenringChest', 'ArmorFenringLegs', 'CapeWolf'),
    'plains-padded': ('Plains', 'HelmetPadded', 'ArmorPaddedCuirass', 'ArmorPaddedGreaves', 'CapeLox'),
    'plains-lox': ('Plains', 'HelmetLox', 'ArmorLoxChest', 'ArmorLoxLegs', 'CapeLox'),
    'mistlands-carapace': ('Mistlands', 'HelmetCarapace', 'ArmorCarapaceChest', 'ArmorCarapaceLegs', 'CapeFeather'),
    'mistlands-eitr': ('Mistlands', 'HelmetMage', 'ArmorMageChest', 'ArmorMageLegs', 'CapeFeather'),
    'ashlands-flametal': ('AshLands', 'HelmetFlametal', 'ArmorFlametalChest', 'ArmorFlametalLegs', 'CapeAsh'),
    'ashlands-askvin': ('AshLands', 'HelmetAshlandsMediumHood', 'ArmorAshlandsMediumChest', 'ArmorAshlandsMediumlegs', 'CapeAsksvin'),
    'ashlands-embla': ('AshLands', 'HelmetMage_Ashlands', 'ArmorMageChest_Ashlands', 'ArmorMageLegs_Ashlands', 'CapeAsh'),
    'deepnorth-heavy': ('DeepNorth', 'HelmetDNHeavy', 'ArmorDeepNorthHeavyChest', 'ArmorDeepNorthHeavylegs', 'CapeDeepNorth'),
    'deepnorth-medium': ('DeepNorth', 'HelmetDNMediumHood', 'ArmorDeepNorthMediumChest', 'ArmorDeepNorthMediumlegs', 'CapeDeepNorth'),
    'deepnorth-mage': ('DeepNorth', 'HelmetDNMage', 'ArmorDeepNorthMageChest', 'ArmorDeepNorthMagelegs', 'CapeDeepNorthMage'),
}

# Best three health foods available once a biome is reached.
BEST_FOODS = {
    'Meadows': ('CookedMeat', 'CookedDeerMeat', 'NeckTailGrilled'),
    'BlackForest': ('DeerStew', 'CookedDeerMeat', 'MinceMeatSauce'),
    'Swamp': ('Sausages', 'BlackSoup', 'DeerStew'),
    'Mountain': ('SerpentStew', 'WolfMeatSkewer', 'Sausages'),
    'Plains': ('SerpentStew', 'LoxPie', 'FishWraps'),
    'Mistlands': ('MisthareSupreme', 'MeatPlatter', 'HoneyGlazedChicken'),
    'AshLands': ('PiquantPie', 'MashedMeat', 'FierySvinstew'),
    'DeepNorth': ('MooseKebab', 'SealSoup', 'SmokedMooseMeat'),
}


def best_foods(biome):
    for name, foods in BEST_FOODS.items():
        if biome and name.lower() == biome.lower():
            return [{'prefab': f} for f in foods]
    raise ValueError(f'No best-food list for biome {biome!r}; known: {", ".join(BEST_FOODS)}')


def build_set(name, items):
    biome, *pieces = SETS[name]
    equipment = {}
    for slot, prefab in zip(('helmet', 'chest', 'legs', 'cape'), pieces):
        if prefab is None:
            equipment[slot] = None
            continue
        record = items.get(prefab)
        if record is None:
            raise ValueError(f'{name}: {prefab} is not in db/items.yaml')
        equipment[slot] = {'prefab': prefab, 'quality': min(QUALITY, int(record.get('max_quality') or 1))}
    equipment.update(utility1=None, utility2=None, trinket=None, weapon=None, offhand=None, extra=[])
    return {'schema_version': 1, 'name': name, 'preset': 'vanilla', 'biome': biome,
            'equipment': equipment, 'foods': 'best', 'effects': {}, 'overrides': {'health': None}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--db', type=Path, default=ROOT / 'db')
    parser.add_argument('--out', type=Path, default=OUT)
    args = parser.parse_args(argv)
    loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)
    items = yaml.load((args.db / 'items.yaml').read_text(encoding='utf-8'), Loader=loader)['items']
    missing = [f for foods in BEST_FOODS.values() for f in foods if not (items.get(f) or {}).get('food')]
    if missing:
        print('Foods not in db/items.yaml: ' + ', '.join(missing), file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for name in SETS:
        try:
            template = build_set(name, items)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        (args.out / f'{name}.yaml').write_text(yaml.safe_dump(template, sort_keys=False), encoding='utf-8')
        print(args.out / f'{name}.yaml')
    return 0


if __name__ == '__main__':
    sys.exit(main())
