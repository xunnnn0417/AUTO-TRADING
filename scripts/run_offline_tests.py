"""Run every test file in a program of its own (no brokers, no windows).

All files in ONE program let what one test left behind (windows, threads,
memory) end the run hundreds of tests later, without a word and never at the
file to blame (2026-12-13, 12-24, 12-28). Here a file can only fail by itself,
and the end of the log names it.

    python scripts/run_offline_tests.py            # all, one program per processor (at most 4)
    python scripts/run_offline_tests.py --jobs 2 test_live_pnl test_close_both
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIMIT_SECONDS = 420
# On the trading PC the platforms go first.
PRIORITY = 0 if os.environ.get("CI") else getattr(subprocess, "IDLE_PRIORITY_CLASS", 0)
# conftest first: it holds the guard against real mouse, keys and windows.
ONE_FILE = ("import sys; sys.path[:0] = ['tests', '.']; import conftest, unittest; "
            "unittest.main(module=None, argv=['tests', '-v', sys.argv[1]])")


def run_one(name: str) -> tuple[str, int, int, str, float]:
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="lab-test-", ignore_cleanup_errors=True) as folder:
        env = dict(os.environ, APPDATA=folder, QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONFAULTHANDLER="1")
        try:
            done = subprocess.run([sys.executable, "-c", ONE_FILE, name], cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=LIMIT_SECONDS,
                                  creationflags=PRIORITY)
            code, text = done.returncode, done.stdout.decode("utf-8", "replace")
        except subprocess.TimeoutExpired as stopped:
            code, text = -1, (stopped.stdout or b"").decode("utf-8", "replace") + f"\nstopped after {LIMIT_SECONDS} s\n"
    count = re.search(r"^Ran (\d+) tests? in", text, re.M)
    if code == 0 and (count is None or count.group(1) == "0"):
        code = -2                                   # ended early or ran nothing, and said all is well
    return name, code, int(count.group(1)) if count else 0, text, time.monotonic() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    parser.add_argument("names", nargs="*", help="test files without .py (all when left out)")
    chosen = parser.parse_args()
    names = [Path(name).stem for name in chosen.names] or sorted(p.stem for p in (ROOT / "tests").glob("test_*.py"))
    total, bad, started = 0, [], time.monotonic()
    with ThreadPoolExecutor(max(1, chosen.jobs)) as pool:
        for done in as_completed([pool.submit(run_one, name) for name in names]):
            name, code, count, text, seconds = done.result()
            total += count
            print(f"{'ok  ' if code == 0 else 'FAIL'} {name}: {count} tests, {seconds:.0f} s", flush=True)
            if code:
                bad.append(name)
                print(f"----- {name} ended with code {code}\n{text}\n----- end of {name}", flush=True)
    print(f"\n{len(names)} files, {total} tests, {time.monotonic() - started:.0f} s")
    print(f"NOT PASSED: {', '.join(sorted(bad))}" if bad else "ALL PASSED")
    return 1 if bad or not total else 0


if __name__ == "__main__":
    sys.exit(main())
