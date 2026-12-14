"""Interactive shell: load the data once, then answer queries from memory.

    python -m valdb.shell

Commands:
  ttd <set> <biome> [+N | stars=N] [preset=weak] [Creature=+N | Creature=N ...] [health=N]
      <set> is a template name from players/sets (e.g. mountain-silver), a players/*.yaml name,
      or a path. +N adds stars to every creature floor; stars=N puts every creature at N.
      difficulty=N sets damage players take (default 1.5). Output is CSV.
  sets          list armor-set templates
  reload        drop every cached file and load again on the next query
  loaded        list what is in memory
  quit          exit
Files are re-read automatically when they change on disk (size or modified time).
"""
import shlex
import sys
import time
from pathlib import Path

from . import presets, ttd
from .store import Store

ROOT = Path(__file__).resolve().parent.parent
SETS = ROOT / 'players' / 'sets'


def resolve_set(name):
    for candidate in (Path(name), SETS / f'{name}.yaml', ROOT / 'players' / f'{name}.yaml'):
        if candidate.is_file():
            return candidate
    raise ValueError(f'No set {name!r}; try: sets')


def run_ttd(store, words, stream):
    if len(words) < 2:
        raise ValueError('usage: ttd <set> <biome> [+N] [preset=weak] [Creature=+N] [health=N]')
    path, biome = resolve_set(words[0]), words[1]
    plus, preset, health, overrides, exact, difficulty = 0, None, None, [], None, ttd.DIFFICULTY
    for word in words[2:]:
        if word.startswith('difficulty='):
            difficulty = float(word.split('=', 1)[1])
            continue
        if word.startswith('+') and word[1:].isdigit():
            plus = int(word[1:])
        elif word.startswith('stars='):
            exact = int(word.split('=', 1)[1])
        elif word.startswith('preset='):
            preset = word.split('=', 1)[1]
        elif word.startswith('health='):
            health = float(word.split('=', 1)[1])
        elif '=' in word:
            overrides.append(word)
        else:
            raise ValueError(f'Unrecognised argument {word!r}')
    result, profile = ttd.compute(store, path, biome, (), plus, overrides, health, preset, exact_stars=exact,
                                  difficulty=difficulty)
    ttd.write_csv(result, profile, stream)


def handle(store, line, stream=sys.stdout):
    """Run one command line. Returns False to quit."""
    words = shlex.split(line.lstrip('﻿'))  # PowerShell pipes start with a BOM
    if not words:
        return True
    command, rest = words[0].lower(), words[1:]
    if command in ('quit', 'exit', 'q'):
        return False
    if command == 'reload':
        print(f'dropped {store.reload()} cached entries', file=stream)
    elif command == 'loaded':
        for key in store.keys():
            print(key, file=stream)
    elif command == 'sets':
        for path in sorted(SETS.glob('*.yaml')):
            print(path.stem, file=stream)
    elif command == 'ttd':
        run_ttd(store, rest, stream)
    elif command == 'presets':
        print(','.join(presets.PRESETS), file=stream)
    else:
        print(__doc__, file=stream)
    return True


def main():
    store = Store()
    start = time.perf_counter()
    ttd.data(store)  # warm the cache once
    print(f'loaded in {time.perf_counter() - start:.1f}s; type help or quit', flush=True)
    while True:
        try:
            line = input('> ')
        except EOFError:
            break
        start = time.perf_counter()
        try:
            if not handle(store, line):
                break
        except (OSError, ValueError, KeyError) as error:
            print(error)
        print(f'({time.perf_counter() - start:.3f}s)', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
