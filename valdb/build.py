"""Build the item database from installed game and mod files.

    python -m valdb.build --bepinex "<profile>/BepInEx" [--game "<Valheim folder>"]

Writes db/items.yaml and a snapshot of the Epic Loot database in db/epicloot/. Re-running is
fast: unchanged bundles come from db/.cache. Exit status is nonzero if any source failed.
"""
import argparse
import datetime
import json
import shutil
import sys
from pathlib import Path

import yaml

from . import armory, unity_items

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GAME = Path(r'C:\Program Files (x86)\Steam\steamapps\common\Valheim')
DEFAULT_DB = ROOT / 'db'
EPICLOOT_FILES = ('magiceffects.json', 'shardstones.json')


def build(game_dir, bepinex_dir, db_dir=DEFAULT_DB, log=print):
    game_dir, bepinex_dir, db_dir = Path(game_dir), Path(bepinex_dir), Path(db_dir)
    plugins, config = bepinex_dir / 'plugins', bepinex_dir / 'config'
    vanilla = unity_items.vanilla_sources(game_dir)
    mods = unity_items.mod_sources(plugins) if plugins.is_dir() else []
    log(f'Sources: {len(vanilla)} vanilla bundles, {len(mods)} mod files with bundles')
    results = unity_items.scan(vanilla + mods, db_dir / '.cache', log=log)

    items, origin, conflicts, errors = {}, {}, [], []
    for path in vanilla + mods:
        result = results[str(path)]
        source = 'vanilla' if path in vanilla else path.relative_to(plugins).parts[0]
        errors += [{'source': str(path), **e} for e in result['errors']]
        for prefab, record in result['items'].items():
            if prefab in items:
                # First registration wins (vanilla is read first, as the game registers it first).
                kept = {k: v for k, v in items[prefab].items() if k != 'source'}
                if kept != record:
                    conflicts.append({'prefab': prefab, 'kept': origin[prefab], 'ignored': source,
                                      'fields': sorted(k for k in record if record[k] != kept.get(k))})
                continue
            items[prefab], origin[prefab] = dict(record, source=source), source

    overlays = {}
    for dll in mods:
        if dll.name == 'ValheimArmory.dll':
            own = set(results[str(dll)]['items'])
            overlays['ValheimArmory'] = armory.overlay(items, dll, config, own)

    epicloot_dir = config / 'EpicLoot' / 'baseconfig'
    snapshot = db_dir / 'epicloot'
    snapshot.mkdir(parents=True, exist_ok=True)
    epicloot = {}
    for name in EPICLOOT_FILES:
        source = epicloot_dir / name
        if not source.exists():
            raise FileNotFoundError(f'Epic Loot database file missing: {source}')
        shutil.copy2(source, snapshot / name)
        epicloot[name] = {'source': str(source), 'sha256': unity_items.sha256(source)}
    patches = sorted(p.name for p in (config / 'EpicLoot' / 'patches').glob('*.json')) \
        if (config / 'EpicLoot' / 'patches').is_dir() else []

    manifest = {
        'schema_version': 1,
        'built_at': datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='seconds'),
        'game_dir': str(game_dir), 'bepinex_dir': str(bepinex_dir),
        'sources': {'vanilla_bundles': len(vanilla),
                    'mod_files': {str(p.relative_to(plugins)): unity_items.sha256(p) for p in mods},
                    'epicloot': epicloot,
                    'epicloot_patches_not_applied': patches},
        'overlays': overlays, 'conflicts': conflicts, 'errors': errors,
        'counts': {'items': len(items),
                   'by_source': {s: sum(1 for o in origin.values() if o == s) for s in sorted(set(origin.values()))}},
    }
    (db_dir / 'items.yaml').write_text(
        yaml.safe_dump({'manifest': manifest, 'items': dict(sorted(items.items()))},
                       sort_keys=False, allow_unicode=True, width=120), encoding='utf-8')
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--game', type=Path, default=DEFAULT_GAME, help='Valheim install folder')
    parser.add_argument('--bepinex', type=Path, required=True, help='Mod profile BepInEx folder')
    parser.add_argument('--db', type=Path, default=DEFAULT_DB)
    args = parser.parse_args(argv)
    manifest = build(args.game, args.bepinex, args.db)
    print(json.dumps({'items': manifest['counts'], 'overlays': manifest['overlays'],
                      'conflicts': len(manifest['conflicts']), 'errors': len(manifest['errors']),
                      'epicloot_patches_not_applied': manifest['sources']['epicloot_patches_not_applied']},
                     indent=1))
    return 1 if manifest['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
