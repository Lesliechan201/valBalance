"""Damage-over-time timing and stacking (simplified, by design).

Durations:
- Fire:   a burn equal to the hit's fire damage, dealt over 5 seconds.
- Spirit: same as fire, 5 seconds.
- Poison: all of the hit's poison damage, dealt over 15 seconds. The real game uses two
  square-root curves for tick and duration, different for players and monsters; this flat
  15 s is a deliberate simplification for easy math.

Stacking when a new hit lands while a DoT is still running:
- Fire and spirit ('add_remaining'): new total = new hit + what is left of the old one,
  on a fresh 5 s timer. 100 fire, then 1 s later another 100 fire -> 80 left + 100 = 180,
  ticking at 180/5 = 36/s.
- Poison ('stronger_replaces'): if the new hit's poison is stronger than the poison left
  (strictly greater), it replaces it on a fresh 15 s timer. Otherwise the new poison is
  ignored; it neither stacks nor resets the timer.

All ticking is linear (no discrete tick intervals).
"""
DURATIONS = {'fire': 5.0, 'spirit': 5.0, 'poison': 15.0}
STACKING = {'fire': 'add_remaining', 'spirit': 'add_remaining', 'poison': 'stronger_replaces'}
_EPS = 1e-9


def schedule(damage):
    """{type: {'total', 'seconds', 'per_second'}} for the DoT types present in one hit."""
    out = {}
    for kind, seconds in DURATIONS.items():
        total = damage.get(kind, 0.0)
        if total:
            out[kind] = {'total': total, 'seconds': seconds, 'per_second': total / seconds}
    return out


def dealt_by(damage, seconds):
    """DoT damage dealt within `seconds` of a single hit."""
    return timeline([(0.0, damage)], [seconds])[0]['total']


class DotState:
    """Running DoTs on one target. apply() a hit, advance() time."""

    def __init__(self):
        self.remaining = {k: 0.0 for k in DURATIONS}
        self.rate = {k: 0.0 for k in DURATIONS}
        self.dealt = {k: 0.0 for k in DURATIONS}

    def apply(self, damage):
        """Add one hit's DoT damage. Returns {type: 'stacked'|'replaced'|'ignored'}."""
        result = {}
        for kind, seconds in DURATIONS.items():
            amount = damage.get(kind, 0.0)
            if amount <= 0:
                continue
            if STACKING[kind] == 'add_remaining':
                total = self.remaining[kind] + amount
                result[kind] = 'stacked' if self.remaining[kind] > _EPS else 'started'
            elif amount > self.remaining[kind] + _EPS:
                total = amount
                result[kind] = 'replaced' if self.remaining[kind] > _EPS else 'started'
            else:
                result[kind] = 'ignored'
                continue
            self.remaining[kind] = total
            self.rate[kind] = total / seconds
        return result

    def advance(self, seconds):
        """Tick every DoT for `seconds`; returns damage dealt in that window."""
        window = 0.0
        for kind in DURATIONS:
            left = self.remaining[kind]
            if left <= _EPS:
                self.remaining[kind] = 0.0
                continue
            step = min(left, self.rate[kind] * seconds)
            self.remaining[kind] = 0.0 if left - step <= _EPS else left - step
            self.dealt[kind] += step
            window += step
        return window


def timeline(hits, times):
    """DoT damage on one target from several hits.

    hits:  [(time_s, damage_dict)] in any order
    times: the moments to report
    Returns one row per time: {'time', 'dealt': {type: amount}, 'total', 'remaining': {type: amount}}.
    Only DoT damage is counted; immediate damage is the caller's to add.
    """
    hits = sorted(hits, key=lambda h: h[0])
    state, now, i, rows = DotState(), 0.0, 0, []
    for t in sorted(times):
        while i < len(hits) and hits[i][0] <= t:
            state.advance(hits[i][0] - now)
            now = hits[i][0]
            state.apply(hits[i][1])
            i += 1
        state.advance(t - now)
        now = t
        rows.append({'time': t, 'dealt': dict(state.dealt), 'total': sum(state.dealt.values()),
                     'remaining': dict(state.remaining)})
    return rows
