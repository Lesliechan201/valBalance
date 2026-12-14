"""Parse LogOutput.log for attack timing data between chest-open breaks."""
import re
import sys
from collections import defaultdict
from pathlib import Path

LOG_PATH = r"C:\Users\LC\AppData\Roaming\r2modmanPlus-local\Valheim\profiles\BuildTool\BepInEx\LogOutput.log"

ATTACK_RE = re.compile(
    r"AttackTimeLogs.*Chain Level = (\d+).*animation = (\S+).*animSpeed = ([\d.]+).*now:(\d+), delta:(\d+)"
)
CHEST_RE = re.compile(r"wants to open piece_chest")


def parse_sessions(path):
    """Split log into sessions delimited by chest opens. Return list of hit lists."""
    sessions = []
    current = []
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            if CHEST_RE.search(line):
                if current:
                    sessions.append(current)
                current = []
                continue
            m = ATTACK_RE.search(line)
            if m:
                current.append({
                    "chain": int(m.group(1)),
                    "anim": m.group(2),
                    "speed": float(m.group(3)),
                    "now": int(m.group(4)),
                    "delta": int(m.group(5)),
                })
    if current:
        sessions.append(current)
    return sessions


def is_outlier(val, median, threshold=0.4):
    """Flag if val deviates more than threshold fraction from median."""
    if median == 0:
        return False
    return abs(val - median) / median > threshold


def stats_for_group(deltas):
    """Return (avg, min, max, count) after removing outliers."""
    if not deltas:
        return None
    deltas.sort()
    median = deltas[len(deltas) // 2]
    clean = [d for d in deltas if not is_outlier(d, median)]
    if not clean:
        clean = deltas
    avg = sum(clean) / len(clean)
    return {"avg": round(avg), "min": min(clean), "max": max(clean), "n": len(clean), "dropped": len(deltas) - len(clean)}


def print_session(hits, idx):
    """Print stats for one session."""
    if not hits:
        return
    # Group by (anim, chain_level)
    groups = defaultdict(list)
    for h in hits:
        # Skip first hit if delta is huge (idle gap)
        if h["delta"] > 5000:
            continue
        groups[(h["anim"], h["chain"], h["speed"])].append(h["delta"])

    print(f"\n{'='*60}")
    print(f"  Session {idx}  ({len(hits)} raw hits)")
    print(f"{'='*60}")

    # Sort by anim name, then chain level
    for (anim, chain, speed), deltas in sorted(groups.items()):
        s = stats_for_group(deltas)
        if not s:
            continue
        drop_note = f" (dropped {s['dropped']})" if s["dropped"] else ""
        print(f"  {anim}  cl={chain}  animSpd={speed}  |  avg={s['avg']}ms  min={s['min']}  max={s['max']}  n={s['n']}{drop_note}")


def main():
    # Optional: pass "all" to see all sessions, default is last session only
    show_all = len(sys.argv) > 1 and sys.argv[1] == "all"
    n_sessions = None
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        n_sessions = int(sys.argv[1])

    sessions = parse_sessions(LOG_PATH)

    if not sessions:
        print("No attack data found in log.")
        return

    if show_all:
        for i, s in enumerate(sessions, 1):
            print_session(s, i)
    elif n_sessions:
        for i, s in enumerate(sessions[-n_sessions:], len(sessions) - n_sessions + 1):
            print_session(s, i)
    else:
        print_session(sessions[-1], len(sessions))

    print(f"\n  Total sessions: {len(sessions)}")


if __name__ == "__main__":
    main()
