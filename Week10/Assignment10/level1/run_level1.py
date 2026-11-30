#!/usr/bin/env python3
"""Run only safe Level 1 smoke checks; cgroup OOM is left to the supplied launcher."""
import json, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "level1" / "runs" / "functional"
def run(name, command, expected=(0,), capture=True):
    target = OUT / f"{name}.log"
    if capture:
        with target.open("x") as f:
            p = subprocess.run(command, cwd=ROOT, stdout=f, stderr=subprocess.STDOUT, text=True)
    else:
        p = subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, text=True)
    result = {"name": name, "command": command, "returncode": p.returncode, "expected_returncodes": list(expected), "passed": p.returncode in expected}
    if capture:
        result["log"] = str(target.relative_to(ROOT))
    return result
def main():
    OUT.mkdir(parents=True, exist_ok=False)
    start = time.monotonic()
    results = [
        run("reserve_touch", ["./level1/memhog", "reserve", "24MiB", "--touch", "0.5", "--step", "4MiB"]),
        run("reserve_untouched", ["./level1/memhog", "reserve", "256MiB", "--touch", "0"]),
        run("adj_plus500", ["./level1/memhog", "anon", "8MiB", "--hold", "1", "--adj", "500"]),
        run("adj_minus1000", ["./level1/memhog", "anon", "1MiB", "--hold", "0", "--adj", "-1000"], expected=(0, 1)),
        run("adj_inheritance", [sys.executable, "level1/check_adj.py"], capture=False),
        run("probe", ["timeout", "3", "./level1/memhog", "probe", "--interval", "100", "--size", "64"], expected=(0, 124)),
        run("oomparse_empty", [sys.executable, "level1/oomparse.py", "/dev/null", "--page-size", "4096", "--total-pages", "1", "--run", "parser-smoke", "--output", "level1/runs/functional/oomparse-smoke.jsonl"]),
    ]
    (OUT / "manifest.json").write_text(json.dumps({"clock": "CLOCK_MONOTONIC", "monotonic_start": start, "monotonic_end": time.monotonic(), "results": results}, indent=2) + "\n")
    if any(not x["passed"] for x in results): sys.exit(1)
if __name__ == "__main__": main()
