"""Compare two RecipeManager dump folders (valdb.scrape output).

    python -m valdb.dumpdiff data/recipemanager/vanilla data/recipemanager/s9 [--out diff.yaml]

For items, recipes and status effects: entries only in the second folder (added, e.g. new mod
status effects), only in the first (removed), and changed entries with every differing field
as dotted.path: [before, after]. Lists (resistances, ingredients) compare as whole values.
"""
import argparse
import sys
from pathlib import Path

import yaml

FILES = {'items': 'ObjectDBItems.yaml', 'recipes': 'ObjectDBRecipes.yaml', 'status_effects': 'ObjectDBStatusEffects.yaml'}
Loader = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


def load(path):
    """The dump's single top-level mapping (itemAdditions, recipeModifications, statusEffects)."""
    with open(path, encoding='utf-8') as stream:
        data = yaml.load(stream, Loader=Loader) or {}
    return next(iter(data.values())) if data else {}


def _flatten(value, prefix=''):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            out.update(_flatten(item, f'{prefix}.{key}' if prefix else str(key)))
        return out
    return {prefix: value}


def diff(before, after):
    changed = {}
    for key in before.keys() & after.keys():
        a, b = _flatten(before[key]), _flatten(after[key])
        fields = {path: [a.get(path), b.get(path)] for path in sorted(a.keys() | b.keys()) if a.get(path) != b.get(path)}
        if fields:
            changed[key] = fields
    return {'added': sorted(after.keys() - before.keys()), 'removed': sorted(before.keys() - after.keys()),
            'changed': dict(sorted(changed.items()))}


def diff_dirs(before, after):
    return {kind: diff(load(Path(before) / name), load(Path(after) / name)) for kind, name in FILES.items()
            if (Path(before) / name).is_file() and (Path(after) / name).is_file()}


def summary(result):
    return '\n'.join(f"{kind}: {len(d['added'])} added, {len(d['removed'])} removed, {len(d['changed'])} changed"
                     for kind, d in result.items())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('before', type=Path)
    parser.add_argument('after', type=Path)
    parser.add_argument('--out', type=Path, help='Write the full diff as YAML')
    args = parser.parse_args(argv)
    result = diff_dirs(args.before, args.after)
    if args.out:
        args.out.write_text(yaml.safe_dump(result, sort_keys=False, width=120), encoding='utf-8')
    print(summary(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
