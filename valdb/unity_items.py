"""Extract item stats (ItemDrop shared data) from Unity bundles without starting Valheim.

Sources:
- Vanilla: every bundle in valheim_Data/StreamingAssets/SoftRef/Bundles.
- Mods: any file under BepInEx/plugins that is a Unity bundle or a DLL with an embedded one.

Results are cached per source file (path, size, mtime) so rebuilding after a game or mod
update only re-reads the files that changed.
"""
import hashlib
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

SIGNATURE = b'UnityFS\x00'
DAMAGE_KEYS = ('damage', 'blunt', 'slash', 'pierce', 'chop', 'pickaxe',
               'fire', 'frost', 'lightning', 'poison', 'spirit')
ITEM_TYPES = {0: 'None', 1: 'Material', 2: 'Consumable', 3: 'OneHandedWeapon', 4: 'Bow',
              5: 'Shield', 6: 'Helmet', 7: 'Chest', 9: 'Ammo', 10: 'Customization', 11: 'Legs',
              12: 'Hands', 13: 'Trophy', 14: 'TwoHandedWeapon', 15: 'Torch', 16: 'Misc',
              17: 'Shoulder', 18: 'Utility', 19: 'Tool', 20: 'Attach_Atgeir', 21: 'Fish',
              22: 'TwoHandedWeaponLeft', 23: 'AmmoNonEquipable', 24: 'Trinket'}
SKILLS = {0: 'None', 1: 'Swords', 2: 'Knives', 3: 'Clubs', 4: 'Polearms', 5: 'Spears',
          6: 'Blocking', 7: 'Axes', 8: 'Bows', 9: 'ElementalMagic', 10: 'BloodMagic',
          11: 'Unarmed', 12: 'Pickaxes', 13: 'WoodCutting', 14: 'Crossbows'}
DAMAGE_TYPE_FLAGS = {1: 'blunt', 2: 'slash', 4: 'pierce', 8: 'chop', 16: 'pickaxe', 32: 'fire',
                     64: 'frost', 128: 'lightning', 256: 'poison', 512: 'spirit'}
MODIFIERS = {0: 'Normal', 1: 'Resistant', 2: 'Weak', 3: 'Immune', 4: 'Ignore',
             5: 'VeryResistant', 6: 'VeryWeak', 7: 'SlightlyResistant', 8: 'SlightlyWeak'}
CACHE_VERSION = 1


def damages(value):
    value = value or {}
    return {k: float(value.get('m_' + k, 0.0)) for k in DAMAGE_KEYS}


def attack(value):
    if not value or not value.get('m_attackAnimation'):
        return None
    return {'animation': value['m_attackAnimation'],
            'attack_type': value.get('m_attackType'),
            'stamina': value.get('m_attackStamina'),
            'eitr': value.get('m_attackEitr'),
            'health': value.get('m_attackHealth'),
            'health_percentage': value.get('m_attackHealthPercentage'),
            'adrenaline': value.get('m_attackAdrenaline'),
            'damage_multiplier': value.get('m_damageMultiplier', 1.0),
            'force_multiplier': value.get('m_forceMultiplier'),
            'stagger_multiplier': value.get('m_staggerMultiplier'),
            'speed_factor': value.get('m_speedFactor'),
            'projectiles': value.get('m_projectiles'),
            'projectile_bursts': value.get('m_projectileBursts'),
            'damage_multiplier_per_missing_hp': value.get('m_damageMultiplierPerMissingHP'),
            'damage_multiplier_by_total_health_missing': value.get('m_damageMultiplierByTotalHealthMissing')}


def item_record(shared, item_data):
    """Keep the gameplay fields the balance tools use. Raw enum ints are kept beside names."""
    g = shared.get
    return {
        'name_token': g('m_name'),
        'item_type': ITEM_TYPES.get(g('m_itemType'), g('m_itemType')),
        'skill': SKILLS.get(g('m_skillType'), g('m_skillType')),
        'max_quality': g('m_maxQuality'),
        'damage': damages(g('m_damages')),
        'damage_per_level': damages(g('m_damagesPerLevel')),
        'attack_force': g('m_attackForce'),
        'backstab_bonus': g('m_backstabBonus'),
        'attack': attack(g('m_attack')),
        'secondary_attack': attack(g('m_secondaryAttack')),
        'armor': g('m_armor'),
        'armor_per_level': g('m_armorPerLevel'),
        'block_power': g('m_blockPower'),
        'block_power_per_level': g('m_blockPowerPerLevel'),
        'deflection_force': g('m_deflectionForce'),
        'deflection_force_per_level': g('m_deflectionForcePerLevel'),
        'timed_block_bonus': g('m_timedBlockBonus'),
        'damage_modifiers': {DAMAGE_TYPE_FLAGS.get(m.get('m_type'), m.get('m_type')):
                             MODIFIERS.get(m.get('m_modifier'), m.get('m_modifier'))
                             for m in g('m_damageModifiers') or []},
        'movement_modifier': g('m_movementModifier'),
        'eitr_regen_modifier': g('m_eitrRegenModifier'),
        'max_durability': g('m_maxDurability'),
        'durability_per_level': g('m_durabilityPerLevel'),
        'food': ({'health': g('m_food'), 'stamina': g('m_foodStamina'), 'eitr': g('m_foodEitr'),
                  'regen': g('m_foodRegen'), 'burn_time': g('m_foodBurnTime')}
                 if (g('m_food') or g('m_foodStamina') or g('m_foodEitr')) else None),
        'set': ({'name': g('m_setName'), 'size': g('m_setSize')} if g('m_setName') else None),
        'weight': g('m_weight'),
        'prefab_quality': item_data.get('m_quality'),
    }


def bundle_blobs(path):
    """Yield (offset, bytes) for each Unity bundle in a bundle file or a DLL."""
    data = path.read_bytes()
    if data.startswith(SIGNATURE):
        yield 0, data
        return
    offset = data.find(SIGNATURE)
    while offset != -1:
        yield offset, data[offset:]
        offset = data.find(SIGNATURE, offset + 1)


def scan_file(path):
    """Return {'items': {prefab: record}, 'errors': [...]} for one source file."""
    import UnityPy  # imported per worker
    path = Path(path)
    items, errors = {}, []
    for offset, blob in bundle_blobs(path):
        try:
            env = UnityPy.load(blob)
        except Exception as error:  # an embedded match can be a false positive
            errors.append({'offset': offset, 'error': 'not a loadable bundle: ' + str(error)[:120]})
            continue
        for obj in env.objects:
            if obj.type.name != 'MonoBehaviour':
                continue
            try:
                tree = obj.read_typetree()
            except Exception:
                continue  # scripts without a type tree are not item drops
            item_data = tree.get('m_itemData')
            if not isinstance(item_data, dict) or 'm_shared' not in item_data:
                continue
            try:
                owner = obj.assets_file.objects[tree['m_GameObject']['m_PathID']]
                prefab = owner.read().m_Name
            except Exception as error:
                errors.append({'offset': offset, 'error': 'item without GameObject: ' + str(error)[:120]})
                continue
            record = item_record(item_data['m_shared'], item_data)
            if prefab in items and items[prefab] != record:
                errors.append({'offset': offset, 'error': 'conflicting duplicate prefab ' + prefab})
                continue
            items[prefab] = record
    return {'items': items, 'errors': errors}


def _fingerprint(path):
    stat = path.stat()
    return [str(path), stat.st_size, int(stat.st_mtime)]


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def scan(paths, cache_dir, workers=None, log=print):
    """Scan many files with a per-file cache. Returns {path: scan_file result}."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    results, todo = {}, []
    for path in paths:
        key = hashlib.sha1(json.dumps(_fingerprint(path)).encode()).hexdigest()
        cached = cache_dir / (key + '.json')
        if cached.exists():
            entry = json.loads(cached.read_text(encoding='utf-8'))
            if entry.get('cache_version') == CACHE_VERSION:
                results[str(path)] = entry['result']
                continue
        todo.append((path, cached))
    if todo:
        log(f'Reading {len(todo)} of {len(paths)} files (others cached)...')
        with ProcessPoolExecutor(max_workers=workers or max(1, (os.cpu_count() or 2) - 1)) as pool:
            for (path, cached), result in zip(todo, pool.map(scan_file, [str(p) for p, _ in todo], chunksize=4)):
                cached.write_text(json.dumps({'cache_version': CACHE_VERSION, 'result': result}), encoding='utf-8')
                results[str(path)] = result
    return results


def vanilla_sources(game_dir):
    folder = Path(game_dir) / 'valheim_Data' / 'StreamingAssets' / 'SoftRef' / 'Bundles'
    if not folder.is_dir():
        raise FileNotFoundError(f'Valheim bundle folder not found: {folder}')
    return sorted(p for p in folder.iterdir() if p.is_file())


def mod_sources(plugins_dir):
    """Every plugin file that is, or embeds, a Unity bundle."""
    found = []
    for path in sorted(Path(plugins_dir).rglob('*')):
        if not path.is_file() or path.suffix.lower() in ('.md', '.png', '.json', '.txt', '.cfg', '.yaml', '.yml'):
            continue
        with open(path, 'rb') as stream:
            head = stream.read(8)
        if head == SIGNATURE or (path.suffix.lower() == '.dll' and SIGNATURE in path.read_bytes()):
            found.append(path)
    return found
