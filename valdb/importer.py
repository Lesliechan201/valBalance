"""Import an Enforcer character export and rebuild it from the item database.

    python -m valdb.importer <export.yaml> [--weapon PREFAB] [--db db] [--out out/players]

The export supplies layout only: which prefabs, at what quality, in which slot, with which
Epic Loot strings. Every stat comes from db/items.yaml and every effect is checked against
the Epic Loot database. On success it writes:
  <out>/<name>/profile.yaml                    resolved equipment, foods, skills, effect totals
  <out>/<name>/weapons/<prefab>-q<N>.json      weapon.py-compatible profile per weapon
"""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path

import yaml

from . import damage, dots, epicloot, timing

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import weapon as weapon_model  # noqa: E402  existing damage model, used unchanged

TYPES = weapon_model.TYPES
WEAPON_TYPES = {'OneHandedWeapon', 'TwoHandedWeapon', 'TwoHandedWeaponLeft', 'Bow'}
OFFHAND_TYPES = {'Shield', 'Torch'}
TYPE_SLOTS = {'Helmet': 'helmet', 'Chest': 'chest', 'Legs': 'legs', 'Shoulder': 'cape',
              'Utility': 'utility', 'Trinket': 'trinket'}
EXTRASLOTS = {'Helmet': 'helmet', 'Chest': 'chest', 'Legs': 'legs', 'Shoulder': 'cape',
              'Utility': 'utility1', 'Trinket': 'trinket'}
DEFAULT_SLOTS = ('helmet', 'chest', 'legs', 'cape', 'utility1', 'utility2', 'trinket', 'weapon', 'offhand')
ARMOR_SLOTS = ('helmet', 'chest', 'legs', 'cape')
ADDED_DAMAGE = {'AddBluntDamage': 'blunt', 'AddSlashingDamage': 'slash', 'AddPiercingDamage': 'pierce',
                'AddFireDamage': 'fire', 'AddFrostDamage': 'frost', 'AddLightningDamage': 'lightning',
                'AddPoisonDamage': 'poison', 'AddSpiritDamage': 'spirit'}
MODEL_EFFECTS = set(ADDED_DAMAGE) | {'ModifyDamage', 'CoinHoarder', 'DodgeBuff', 'PoisonToTrueDamage',
                                     'ChanceDoubleDamage', 'NecroticFire', 'ModifyPhysicalDamage',
                                     'ModifyElementalDamage'} | set(damage.SPECIFIC.values())
# Effects known or likely to change hit damage that the model does not apply yet.
DAMAGE_RELATED = {'ModifyDamageLowHealth', 'HeadHunter',
                  'Onslaught', 'Infusion', 'AncestralSlam', 'ModifyBackstab', 'ModifyStaggerDamage',
                  'ModifyAttackSpeed', 'ModifyAttackSpeedLowHealth', 'ChainLightning'}
BASE_HEALTH, BASE_STAMINA = 25, 50


class ImportError_(ValueError):
    pass


def finite(value, label, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < minimum:
        raise ImportError_('Invalid ' + label)
    return value


def load_db(db_dir):
    db_dir = Path(db_dir)
    path = db_dir / 'items.yaml'
    if not path.exists():
        raise ImportError_(f'{path} not found; run python -m valdb.build first')
    data = yaml.safe_load(path.read_text(encoding='utf-8'))
    el = epicloot.EpicLootDB.load(db_dir / 'epicloot')
    # PoisonToTrueDamage comes from a patch on some servers, so it is optional.
    missing = (set(ADDED_DAMAGE) | {'ModifyDamage'}) - set(el.effects)
    if missing:
        raise ImportError_('Epic Loot database lacks effects the damage model needs: ' + ', '.join(sorted(missing)))
    return data['items'], data['manifest'], el


def read_export(path):
    raw = Path(path).read_bytes()
    if len(raw) > 5_000_000:
        raise ImportError_('Export exceeds 5 MB')
    data = yaml.safe_load(raw)
    if not isinstance(data, dict) or not isinstance(data.get('name'), str) or not data['name'].strip():
        raise ImportError_('Expected an Enforcer export with name, playerItems and skillLevels')
    items, skills = data.get('playerItems'), data.get('skillLevels')
    if not isinstance(items, list) or not isinstance(skills, dict):
        raise ImportError_('playerItems must be a list and skillLevels must be a mapping')
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('prefabName'), str):
            raise ImportError_('Each playerItems entry needs prefabName')
        quality = finite(item.get('mQuality', 1), 'quality of ' + item['prefabName'], 1)
        if int(quality) != quality:
            raise ImportError_('Quality must be a whole number: ' + item['prefabName'])
        item.setdefault('mEquipped', False)  # Enforcer omits default (false) fields
        if not isinstance(item['mEquipped'], bool):
            raise ImportError_('mEquipped must be true or false: ' + item['prefabName'])
        if not isinstance(item.get('mCustomdata', {}), dict):
            raise ImportError_('mCustomdata must be a mapping: ' + item['prefabName'])
    return data, hashlib.sha256(raw).hexdigest()


def stats_at(record, quality):
    q = quality - 1
    out = {'damage': {k: record['damage'][k] + q * record['damage_per_level'][k]
                      for k in record['damage'] if record['damage'][k] or record['damage_per_level'][k]}}
    for field in ('armor', 'block_power', 'deflection_force'):
        base, per = record.get(field) or 0, record.get(field + '_per_level') or 0
        if base or per:
            out[field] = base + q * per
    if not out['damage']:
        del out['damage']
    return out


def resolve_item(entry, items, el):
    prefab, quality = entry['prefabName'], int(entry.get('mQuality', 1))
    record = items.get(prefab)
    if record is None:
        return None, [{'level': 'error', 'message': f'{prefab} is not in the item database'}]
    findings = []
    if record.get('max_quality') and quality > record['max_quality']:
        findings.append({'level': 'note', 'message': f"Quality {quality} above crafted max {record['max_quality']}; "
                                                      'per-level stats extended linearly'})
    magic_text = entry.get('mCustomdata', {}).get(epicloot.KEY)
    totals, magic = {}, None
    if magic_text:
        try:
            magic = epicloot.decode(magic_text)
        except (ValueError, json.JSONDecodeError):
            return None, [{'level': 'error', 'message': f'{prefab}: malformed Epic Loot data'}]
        if epicloot.encode(magic) != magic_text:
            findings.append({'level': 'note', 'message': 'Epic Loot string does not round-trip byte-for-byte'})
        totals, found = epicloot.validate(el, magic, record)
        findings += found
    other = sorted(k for k in entry.get('mCustomdata', {}) if k != epicloot.KEY and not k.startswith('ExtraSlots'))
    resolved = {'prefab': prefab, 'quality': quality, 'item_type': record['item_type'],
                'skill': record['skill'], 'source': record.get('source'),
                **stats_at(record, quality)}
    if magic:
        resolved['epicloot'] = {'rarity': epicloot.RARITIES[magic['Rarity']], 'name': magic.get('DisplayName'),
                                'effects': totals}
    if other:
        resolved['other_custom_data'] = other
        findings.append({'level': 'note', 'message': 'Custom data not modelled: ' + ', '.join(other)})
    if findings:
        resolved['findings'] = findings
    return resolved, findings


def assign_slots(equipped):
    """Equipped items -> default slots plus 'extra' list (ExtraSlots or duplicate pieces)."""
    slots = {s: None for s in DEFAULT_SLOTS}
    extra, utilities = [], []
    for item, entry in equipped:
        hint = entry.get('mCustomdata', {}).get('ExtraSlotsEquippedSlot')
        kind = item['item_type']
        if kind == 'Utility':
            # The vanilla Utility slot first, then ExtraSlots utilities in their slot order.
            utilities.append((0 if hint == 'Utility' else 1, hint or '', item))
            continue
        if kind in WEAPON_TYPES:
            slot = 'weapon' if slots['weapon'] is None else 'offhand'
        elif kind in OFFHAND_TYPES:
            slot = 'offhand'
        else:
            slot = EXTRASLOTS.get(hint) or TYPE_SLOTS.get(kind)
        if slot in slots and slots[slot] is None:
            slots[slot] = item
        else:  # a second piece for an occupied slot (unique items, slot mods)
            same = sum(1 for e in extra if e['slot'].startswith(slot or kind.lower()))
            extra.append({'slot': f'{slot or kind.lower()}{same + 2}', **item})
    for number, (_, _, item) in enumerate(sorted(utilities, key=lambda u: u[:2]), start=1):
        if number <= 2:
            slots[f'utility{number}'] = item
        else:
            extra.append({'slot': f'utility{number}', **item})
    slots['extra'] = extra
    return slots


def weapon_profile(name, weapon_item, record, skill, totals, coins, export_sha):
    attack = record.get('attack') or {}
    added = {t: 0.0 for t in TYPES}
    for effect, kind in ADDED_DAMAGE.items():
        added[kind] = totals.get(effect, 0.0)
    return {
        'version': 1, 'character': name, 'character_snapshot': export_sha,
        'skill': skill, 'coins': coins,
        'weapon': {'prefab': weapon_item['prefab'], 'quality': weapon_item['quality'],
                   'base_damage': {t: record['damage'].get(t, 0.0) for t in TYPES},
                   'per_quality': {t: record['damage_per_level'].get(t, 0.0) for t in TYPES},
                   'attack_damage_multiplier': attack.get('damage_multiplier', 1.0) or 1.0,
                   'damage_per_missing_hp': attack.get('damage_multiplier_per_missing_hp') or 0.0,
                   'attack_stamina': attack.get('stamina'), 'attack_animation': attack.get('animation'),
                   'skill_type': record['skill'], 'source': record.get('source')},
        'effects': {'added_damage_percent': added,
                    'modify_damage_percent': totals.get('ModifyDamage', 0.0),
                    'coin_hoarder': totals.get('CoinHoarder', 0.0),
                    'dodge_buff_percent': totals.get('DodgeBuff', 0.0),
                    'poison_conversion_percent': min(100.0, totals.get('PoisonToTrueDamage', 0.0)),
                    'double_damage_chance_percent': totals.get('ChanceDoubleDamage', 0.0),
                    'double_damage_multiplier': 2,
                    # Fader shard; applied by valdb.conversions, not by weapon.strike yet.
                    'necrotic_fire': totals.get('NecroticFire', 0.0)},
        'epicloot_totals': dict(sorted(totals.items())),
        'not_modelled_effects': {k: v for k, v in sorted(totals.items()) if k not in MODEL_EFFECTS},
        'timing': timing.for_record(record),  # from data/attack_speed_log.csv by animation name
    }


def damage_summary(profile):
    """Staged model in valdb.damage (physical mods -> conversion -> elemental mods)."""
    lo, hi = weapon_model.skill_range(profile['skill'])
    result = damage.hit(profile['weapon'], profile['epicloot_totals'], coins=profile['coins'])
    raw, converted = result['damage'], result['stages']['conversions']
    rows = {}
    for label, roll in (('min_roll', lo), ('average_roll', (lo + hi) / 2), ('max_roll', hi)):
        rolled = {t: v * roll for t, v in raw.items()}
        rows[label] = {t: round(v, 2) for t, v in rolled.items() if v}
        rows[label]['immediate'] = round(sum(rolled[t] for t in weapon_model.IMMEDIATE), 2)
        rows[label]['over_time'] = round(sum(rolled[t] for t in ('fire', 'poison', 'spirit')), 2)
        rows[label]['dot'] = {k: {f: (round(v, 2) if v is not None else None) for f, v in e.items()}
                              for k, e in dots.schedule(rolled).items()}
        rows[label]['dealt_by_seconds'] = {s: round(rows[label]['immediate'] + dots.dealt_by(rolled, s), 2)
                                           for s in (1, 5, 15)}
    return {'skill_roll_range': [round(lo, 3), round(hi, 3)],
            'per_hit_before_target_defenses': rows,
            'conversions': [dict(c, amount=round(c['amount'], 2), added_fire=round(c['added_fire'], 2),
                                 added_poison=round(c['added_poison'], 2), skill_roll='before roll',
                                 elemental_modifiers='applied afterwards, without ModifyDamage')
                            for c in converted],
            'modifiers': {k: round(v, 4) for k, v in result['stages']['modifiers'].items()},
            'note': 'immediate = blunt/slash/pierce/frost/lightning. Fire burns over 5 s, poison over 15 s '
                    '(simplified, see valdb.dots). dealt_by_seconds = immediate + DoT dealt by then, one hit, '
                    'no refresh/stacking. No double damage, backstab, stagger or target resistances.'}


def import_export(path, db_dir, out_dir, weapon_choice=None):
    items, manifest, el = load_db(db_dir)
    data, export_sha = read_export(path)
    name = data['name'].strip()
    errors, report = [], {'character': name, 'export_sha256': export_sha, 'items': {}}

    equipped, carried_weapons = [], []
    for entry in data['playerItems']:
        record = items.get(entry['prefabName'])
        if entry['mEquipped'] or (record and record['item_type'] in WEAPON_TYPES):
            resolved, findings = resolve_item(entry, items, el)
            errors += [dict(f, item=entry['prefabName']) for f in findings if f['level'] == 'error']
            if resolved is None:
                continue
            if entry['mEquipped']:
                equipped.append((resolved, entry))
            elif resolved['item_type'] in WEAPON_TYPES:
                carried_weapons.append((resolved, entry))
    if errors:
        raise ImportError_('Import stopped; nothing written:\n' + '\n'.join(
            f"  {e['item']}: {e['message']}" for e in errors))
    warnings = [(r['prefab'], f) for r, _ in equipped + carried_weapons
                for f in r.get('findings', []) if f['level'] == 'warning']

    slots = assign_slots(equipped)
    totals = {}
    for resolved, _ in equipped:
        for k, v in resolved.get('epicloot', {}).get('effects', {}).items():
            totals[k] = totals.get(k, 0) + v

    foods = []
    for entry in data['playerItems']:
        hint = entry.get('mCustomdata', {}).get('ExtraSlotsEquippedSlot', '')
        record = items.get(entry['prefabName'])
        if hint.startswith('Food') and record and record.get('food'):
            foods.append({'prefab': entry['prefabName'], 'slot': hint, **record['food']})
    foods.sort(key=lambda f: f['slot'])
    skills = {k: v for k, v in data['skillLevels'].items() if isinstance(k, str) and not k.isdigit()}
    coins = sum(i.get('mStack', 1) for i in data['playerItems'] if i['prefabName'] == 'Coins')
    # Player.GetBodyArmor counts helmet, chest, legs and cape only. Utility and trinket
    # prefabs carry a serialized armor value that the game does not add.
    body = [s for k, s in slots.items() if k in ARMOR_SLOTS and s] + \
           [e for e in slots['extra'] if e['item_type'] in ('Helmet', 'Chest', 'Legs', 'Shoulder')]
    armor = sum(s.get('armor', 0) for s in body)

    weapons = [w for w, _ in equipped if w['item_type'] in WEAPON_TYPES] + [w for w, _ in carried_weapons]
    if weapon_choice:
        weapons = [w for w in weapons if w['prefab'] == weapon_choice]
        if not weapons:
            raise ImportError_(f'{weapon_choice} is not carried by {name}')
    elif slots['weapon'] is not None:
        weapons = [slots['weapon']]

    out = Path(out_dir) / name
    (out / 'weapons').mkdir(parents=True, exist_ok=True)
    weapon_files = []
    skipped = []
    for w in weapons:
        record = items[w['prefab']]
        if record['skill'] in (None, 'None'):  # Skills.SkillType.None: bombs and other throwables: no skill, no damage profile
            skipped.append(w['prefab'])
            continue
        skill = skills.get(record['skill'])
        if skill is None and not weapon_choice:  # tools with mod skills the export does not name
            skipped.append(w['prefab'])
            continue
        if skill is None:
            raise ImportError_(f"{name} has no {record['skill']} skill level for {w['prefab']}")
        # Damage effects apply from every equipped item; a carried weapon adds its own.
        weapon_totals = dict(totals)
        if w is not slots['weapon']:
            for k, v in w.get('epicloot', {}).get('effects', {}).items():
                weapon_totals[k] = weapon_totals.get(k, 0) + v
        profile = weapon_profile(name, w, record, min(100, skill), weapon_totals, coins, export_sha)
        profile['damage_summary'] = damage_summary(profile)
        profile['equipped'] = w is slots['weapon']
        target = out / 'weapons' / f"{w['prefab']}-q{w['quality']}.json"
        target.write_text(json.dumps(profile, indent=2), encoding='utf-8')
        weapon_files.append((target, profile))

    profile = {
        'schema_version': 1, 'name': name, 'tier': 'imported', 'biome': None,
        'source': {'export_sha256': export_sha, 'db_built_at': manifest['built_at']},
        'skills': skills,
        'equipment': slots,
        'carried_weapons': [w['prefab'] + f" q{w['quality']}" for w, _ in carried_weapons],
        'skipped_weapons': skipped,
        'foods': foods,
        'foods_note': 'Taken from the ExtraSlots food bar; the export does not record what is eaten.',
        'buffs': sorted(k for k in (data.get('activeCharacterEffects') or {})),
        'totals': {'armor_before_effects': round(armor, 2),
                   'food_health': sum(f['health'] or 0 for f in foods),
                   'health_before_effects': BASE_HEALTH + sum(f['health'] or 0 for f in foods),
                   'stamina_before_effects': BASE_STAMINA + sum(f['stamina'] or 0 for f in foods),
                   'epicloot_effects': dict(sorted(totals.items()))},
    }
    profile['warnings'] = [f'{prefab}: {f["message"]}' for prefab, f in warnings]
    (out / 'profile.yaml').write_text(yaml.safe_dump(profile, sort_keys=False, allow_unicode=True, width=120),
                                      encoding='utf-8')
    return out / 'profile.yaml', weapon_files, profile


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('export', type=Path)
    parser.add_argument('--weapon', help='Prefab of a carried weapon to build (default: equipped, else all carried)')
    parser.add_argument('--db', type=Path, default=ROOT / 'db')
    parser.add_argument('--out', type=Path, default=ROOT / 'out' / 'players')
    args = parser.parse_args(argv)
    try:
        profile_path, weapons, profile = import_export(args.export, args.db, args.out, args.weapon)
    except ImportError_ as error:
        print(error, file=sys.stderr)
        return 1
    print('Wrote', profile_path)
    for slot, item in profile['equipment'].items():
        if slot == 'extra':
            for e in item:
                print(f"  {e['slot']:<10} {e['prefab']} q{e['quality']}")
        elif item:
            print(f"  {slot:<10} {item['prefab']} q{item['quality']}" + (f"  armor {item['armor']:g}" if item.get('armor') else ''))
    for path, w in weapons:
        s = w['damage_summary']['per_hit_before_target_defenses']
        print(f"Wrote {path}\n  {w['weapon']['prefab']} q{w['weapon']['quality']} ({w['weapon']['skill_type']} {w['skill']:g}, "
              f"{'equipped' if w['equipped'] else 'carried'}), per hit before target defenses:")
        for label in ('min_roll', 'average_roll', 'max_roll'):
            row = s[label]
            dot = ', '.join(f"{k} {e['total']:g} over {e['seconds']:g}s ({e['per_second']:g}/s)" if e['seconds']
                            else f"{k} {e['total']:g} (untimed)" for k, e in row['dot'].items())
            by = ', '.join(f'{t}s {v:g}' for t, v in row['dealt_by_seconds'].items())
            print(f"    {label:<13} immediate {row['immediate']:>7g} | {dot or 'no DoT'} | dealt by {by}")
        for c in w['damage_summary']['conversions']:
            print(f"  {c['effect']} {c['value']:g}: {c['amount']:g} {c['converted']} -> "
                  f"+{c['added_fire']:g} fire and +{c['added_poison']:g} poison (before skill roll)")
        related = {k: v for k, v in w['not_modelled_effects'].items() if k in DAMAGE_RELATED}
        if related:
            print('  damage effects not applied yet:', ', '.join(f'{k} {v:g}' for k, v in related.items()))
    if profile['warnings']:
        print(f"{len(profile['warnings'])} warnings (kept the player's values; see profile.yaml):")
        for line in profile['warnings']:
            print('  ' + line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
