#!/usr/bin/env python3
"""Record non-root oom_score_adj permission and fork/exec inheritance evidence."""
import json, os, subprocess
from pathlib import Path

out = Path(__file__).with_name("runs") / "functional" / "adj-inheritance.json"
def read(): return Path("/proc/self/oom_score_adj").read_text().strip()
before = read()
Path("/proc/self/oom_score_adj").write_text("500\n")
after_raise = read()
child = subprocess.run(["/bin/cat", "/proc/self/oom_score_adj"], capture_output=True, text=True)
out.write_text(json.dumps({"uid": os.getuid(), "before": before, "after_raise": after_raise, "fork_exec_child": child.stdout.strip(), "child_returncode": child.returncode}, indent=2) + "\n")
