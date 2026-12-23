"""Write tuning changes exported from the armor page into RecipeManager override files.

    python -m valdb.tune [changes.json] [--profile s9] [--dry-run]

The page's Tune mode exports valbalance-changes.json; with no path the newest one in Downloads is used.
Each change becomes an 'action: Modify' entry (or 'Add', when the change says so) in valheim_server/config/server/RecipeManager/Items.yaml
or StatusEffects.yaml (merged into any entry already there; lists such as resistances replace the
whole list, as RecipeManager does). --profile also writes the same entries into that Gale profile's
RecipeManager folder so a local game can pick them up with RM_Items_Reload / a restart.

Only the comment header above the top-level key is kept; anything below it is rewritten as plain
YAML. Nothing is deployed to the live server.
"""
import argparse
import copy
import difflib
import json
import sys
from pathlib import Path

import yaml

from . import stars
from .scrape import GALE

SERVER_RM = stars.DEFAULT_DIR / 'RecipeManager'
DOWNLOADS = Path.home() / 'Downloads'
# changes.json section -> (file, top-level key)
FILES = {'items': ('Items.yaml', 'itemAdditions'), 'statusEffects': ('StatusEffects.yaml', 'statusEffects')}


def deep_merge(base, extra):
    """Dicts merge key by key; anything else (lists included) replaces."""
    out = copy.deepcopy(base)
    for key, value in extra.items():
        out[key] = deep_merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else copy.deepcopy(value)
    return out


def _split(text, key):
    """(header lines, parsed entries) of an override file; the header is everything above `key:`."""
    lines = text.splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith(f'{key}:'):
            body = yaml.safe_load(''.join(lines[i:])) or {}
            return lines[:i], body.get(key) or {}
    return lines, {}


def _action(entry):
    return str(entry.get('action', '')).lower() if isinstance(entry, dict) and entry.get('prefab') else ''


def load_overrides(folder=SERVER_RM):
    """{'items': {prefab: entry}, 'statusEffects': {prefab: entry}} for every 'action: Modify' entry,
    plus 'addedEffects': the same for status effects the file creates with 'action: Add'."""
    out = {}
    for section, (name, key) in FILES.items():
        path = Path(folder) / name
        entries = _split(path.read_text(encoding='utf-8'), key)[1] if path.is_file() else {}
        out[section] = {e['prefab']: e for e in entries.values() if _action(e) == 'modify'}
        if section == 'statusEffects':
            out['addedEffects'] = {e['prefab']: e for e in entries.values() if _action(e) == 'add'}
    return out


def apply_to(folder, changes, dry_run=False):
    for section, (name, key) in FILES.items():
        wanted = changes.get(section) or {}
        if not wanted:
            continue
        path = Path(folder) / name
        old = path.read_text(encoding='utf-8') if path.is_file() else ''
        header, entries = _split(old, key)
        for prefab, change in wanted.items():
            # Reuse whatever entry already modifies or adds this prefab, whatever it is called.
            name_ = next((n for action in (str(change.get('action', 'Modify')).lower(), 'modify', 'add')
                          for n, e in entries.items() if _action(e) == action and e['prefab'] == prefab), prefab)
            entries[name_] = deep_merge(entries.get(name_) or {'action': 'Modify', 'prefab': prefab}, change)
        head = ''.join(header)
        if head and not head.endswith('\n'):
            head += '\n'
        new = head + yaml.safe_dump({key: entries}, sort_keys=False, allow_unicode=True, width=120)
        diff = ''.join(difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                            str(path), str(path), n=1))
        print(diff or f'{path}: no change')
        if diff and not dry_run:
            path.write_text(new, encoding='utf-8')


def newest_download():
    found = sorted(DOWNLOADS.glob('valbalance-changes*.json'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('changes', nargs='?', type=Path)
    parser.add_argument('--profile', help='also write into this Gale profile (e.g. s9)')
    parser.add_argument('--dry-run', action='store_true', help='show the diff, write nothing')
    args = parser.parse_args(argv)
    path = args.changes or newest_download()
    if not path or not path.is_file():
        print(f'No changes file (looked for valbalance-changes*.json in {DOWNLOADS})', file=sys.stderr)
        return 1
    print(f'Changes: {path}')
    changes = json.loads(path.read_text(encoding='utf-8'))
    targets = [SERVER_RM]
    if args.profile:
        targets.append(GALE / args.profile / 'BepInEx' / 'config' / 'RecipeManager')
    for folder in targets:
        if not folder.is_dir():
            print(f'{folder}: not found', file=sys.stderr)
            return 1
        apply_to(folder, changes, args.dry_run)
    if not args.dry_run:
        print('Rebuild the page (python -m valdb.armorview) so it starts from these values.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
