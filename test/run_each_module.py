#!/usr/bin/env python3
"""Run each test module in its own process, and say at the end which ones fail and how.

Used where the whole battery is only informative (the continuous integration on macOS and Windows): one test that ends
the process, or that never ends, does not hide the results of the other modules.
"""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import glob
import os
import re
import subprocess
import sys

#: Seconds that a module may take
TIMEOUT = 900


def run(module: str) -> tuple[str, str, list[str]]:
    """The result of a module ("ok", "failed", "ended" or "timeout"), a short count and its output."""
    try:
        done = subprocess.run([sys.executable, "-m", "unittest", module], capture_output=True, timeout=TIMEOUT, check=False)
    except subprocess.TimeoutExpired as ex:
        return "timeout", f"over {TIMEOUT} s", (ex.stderr or b"").decode("utf-8", "replace").splitlines()
    lines = (done.stdout + done.stderr).decode("utf-8", "replace").splitlines()
    ran = next((line for line in reversed(lines) if re.match(r"Ran \d+ tests?", line)), None)
    if ran is None:
        return "ended", f"no result, status {done.returncode}", lines
    count = ran.split(" in ")[0].removeprefix("Ran ")
    detail = next((line for line in reversed(lines) if line.startswith(("OK", "FAILED"))), "")
    return ("ok" if done.returncode == 0 else "failed"), f"{count}: {detail}", lines


def main() -> int:
    """Run the modules of the given names (all by default). Return 1 if any of them did not pass."""
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    modules = sys.argv[1:] or sorted(os.path.splitext(name)[0] for name in glob.glob("test_*.py") if name != "test_all.py")
    bad = []
    for module in modules:
        result, detail, lines = run(module)
        print(f"{result:8s} {module} ({detail})", flush=True)
        if result != "ok":
            names = [line for line in lines if line.startswith(("FAIL:", "ERROR:"))]
            bad.append((module, result, detail, names, lines))
    for module, result, _, names, lines in bad:
        print(f"\n===== {module}: {result}")
        print("\n".join(names[:20] or lines[-15:]))
        errors = [line for line in lines if re.match(r"[A-Za-z_.]*(Error|Exception|Warning)\b", line)]
        print("\n".join(list(dict.fromkeys(errors))[:10]))
    summary = [f"{len(modules) - len(bad)} of {len(modules)} test modules pass."]
    summary += [f"- `{module}`: {result} ({detail})" for module, result, detail, _, _ in bad]
    print("\n" + "\n".join(summary))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as output:
            output.write("\n".join(summary) + "\n")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
