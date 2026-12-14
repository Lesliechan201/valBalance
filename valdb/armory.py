"""Valheim Armory overlay.

Armory rewrites its item stats from MidnightsFX.ValheimArmory.cfg when the game loads, so
the bundle values are only defaults. Config sections are keyed by an internal name
("[Hammers - Flametal nature sledge]", keys "Flametalnaturesledge-blunt"). The DLL registers
each item as (internal name, prefab, asset name) in that order, so the prefab is the first
string after the internal name that is a prefab in Armory's own bundle. Every mapping is
checked against both the config and the bundle; anything unmatched is reported, not guessed.
"""
import re
from pathlib import Path

DAMAGE = ('blunt', 'slash', 'pierce', 'chop', 'pickaxe', 'fire', 'frost', 'lightning', 'poison', 'spirit')
FIELDS = {'block_armor': 'block_power', 'block_armor_per_level': 'block_power_per_level',
          'block_force': 'deflection_force', 'block_force_per_level': 'deflection_force_per_level',
          'parry': 'timed_block_bonus', 'durability': 'max_durability',
          'durability_per_level': 'durability_per_level', 'attack_force': 'attack_force',
          'movement_speed': 'movement_modifier'}
ATTACK_FIELDS = {'stamina': 'stamina', 'eitr': 'eitr', 'adrenaline': 'adrenaline',
                 'flat_health_cost': 'health', 'percent_health_cost': 'health_percentage',
                 'force_multiply': 'force_multiplier'}
CONFIG_NAME = 'MidnightsFX.ValheimArmory.cfg'


def parse_cfg(path):
    """BepInEx cfg -> {section: {key: raw string}}."""
    sections, current = {}, None
    for line in Path(path).read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        if line.startswith('[') and line.endswith(']'):
            current = sections.setdefault(line[1:-1], {})
        elif '=' in line and current is not None:
            key, value = line.split('=', 1)
            current[key.strip()] = value.strip()
    return sections


def dll_strings(dll_path):
    """.NET user strings (UTF-16LE) from the code part of the DLL, before any embedded bundle."""
    data = Path(dll_path).read_bytes()
    end = data.find(b'UnityFS\x00')
    data = data[:end] if end > 0 else data
    return [m.group().decode('utf-16-le') for m in re.finditer(rb'(?:[\x20-\x7e]\x00){3,}', data)]


def map_sections(sections, strings, bundle_prefabs):
    """{section: prefab}, plus a list of sections that could not be mapped."""
    positions = {}
    for index, value in enumerate(strings):
        positions.setdefault(value, []).append(index)
    mapping, unmapped = {}, []
    for section in sections:
        if ' - ' not in section:
            continue  # general settings, not an item
        name = section.split(' - ', 1)[1]
        prefab = None
        for index in positions.get(name, []):
            prefab = next((s for s in strings[index + 1:index + 4] if s in bundle_prefabs), None)
            if prefab:
                break
        if prefab:
            mapping[section] = prefab
        else:
            unmapped.append(section)
    return mapping, unmapped


def number(raw):
    try:
        return float(raw)
    except ValueError:
        return None


def apply(items, sections, mapping):
    """Overwrite bundle stats with config values. Returns {prefab: {field: value}} applied."""
    applied = {}
    for section, prefab in mapping.items():
        item = items.get(prefab)
        if item is None:
            continue
        prefix = re.sub(r'[^A-Za-z0-9]', '', section.split(' - ', 1)[1]) + '-'
        changes = {}
        for key, raw in sections[section].items():
            if not key.startswith(prefix):
                continue
            field, value = key[len(prefix):], number(raw)
            if value is None:
                continue
            if field in DAMAGE:
                item['damage'][field] = value
            elif field.endswith('_per_level') and field[:-10] in DAMAGE:
                item['damage_per_level'][field[:-10]] = value
            elif field in FIELDS:
                item[FIELDS[field]] = value
            elif field.startswith(('primary_attack_', 'secondary_attack_')):
                which, rest = field.split('_attack_', 1)
                target = item['attack' if which == 'primary' else 'secondary_attack']
                if target is None or rest not in ATTACK_FIELDS:
                    item.setdefault('mod_config', {})[field] = value
                    continue
                target[ATTACK_FIELDS[rest]] = value
            else:
                item.setdefault('mod_config', {})[field] = value  # kept, not interpreted
                continue
            changes[field] = value
        item['source_overlay'] = {'mod': 'ValheimArmory', 'section': section}
        applied[prefab] = changes
    return applied


def overlay(items, plugin_dll, config_dir, bundle_prefabs):
    cfg = Path(config_dir) / CONFIG_NAME
    if not cfg.exists():
        return {'status': 'config not found; bundle defaults used', 'config': str(cfg)}
    sections = parse_cfg(cfg)
    mapping, unmapped = map_sections(sections, dll_strings(plugin_dll), bundle_prefabs)
    applied = apply(items, sections, mapping)
    return {'status': 'applied', 'config': str(cfg), 'mapped_sections': len(mapping),
            'unmapped_sections': unmapped, 'items_changed': len(applied)}
