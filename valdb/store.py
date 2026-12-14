"""In-memory cache of parsed data files.

Each entry remembers the size and modification time of the files it was built from. get()
returns the cached value until one of those files changes on disk; reload() drops everything.
"""
from pathlib import Path


class Store:
    def __init__(self):
        self._cache = {}

    @staticmethod
    def _stamp(paths):
        out = []
        for path in paths:
            try:
                stat = Path(path).stat()
                out.append((str(path), stat.st_size, stat.st_mtime_ns))
            except FileNotFoundError:
                out.append((str(path), None, None))
        return tuple(out)

    def get(self, key, paths, build):
        """Cached build() result for key; rebuilt when any file in paths changes."""
        stamp = self._stamp(paths)
        hit = self._cache.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
        value = build()
        self._cache[key] = (stamp, value)
        return value

    def reload(self):
        count = len(self._cache)
        self._cache.clear()
        return count

    def keys(self):
        return list(self._cache)
