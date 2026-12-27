"""Run simulated flights side by side: python -m sim.run [flight ...]   (needs administrator rights)"""
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .scenarios import AI_FLIGHTS, SCENARIOS

ROOT = Path(__file__).resolve().parent.parent
AT_ONCE = 5 * (os.cpu_count() or 1)          # each flight needs about a tenth of a processor core


def fly(name):
    done = subprocess.run(["unshare", "--net", "--mount", sys.executable, "-m", "sim.flight", name, str(ROOT / "results")],
                          cwd=ROOT, capture_output=True, text=True, timeout=700)
    lines = done.stdout.strip().splitlines()
    if done.returncode or not lines:
        print(f"ERROR  {name}\n{done.stderr[-1500:]}", flush=True)
        return None
    result = json.loads(lines[-1])
    failed = [c for c, ok in result["checks"].items() if not ok]
    expected = name.startswith("no_gate")
    print(f"{'limits broken' if expected and failed else 'PASS' if not failed else 'FAIL':14}{name:26}{result['measured']}"
          + (f"\n{'':14}not met: {'; '.join(failed)}" if failed else ""), flush=True)
    return result


def main():
    names = sys.argv[1:] or [n for n in SCENARIOS if n not in AI_FLIGHTS]
    if names == ["ai"]:
        names = list(AI_FLIGHTS)
    started = time.time()
    # The AI model needs most of the processor, so only two of those fly at once.
    with ThreadPoolExecutor(2 if set(names) & set(AI_FLIGHTS) else AT_ONCE) as pool:
        results = list(pool.map(fly, names))
    print(f"{len(results)} flights in {time.time() - started:.0f} s")
    bad = [r for r in results if r is None or (not r["name"].startswith("no_gate") and not all(r["checks"].values()))]
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
