#!/usr/bin/env python3
"""Level 1 timestamped memory collector; records unavailable fields explicitly."""
import argparse, csv, json, os, time
from pathlib import Path

MEM = ("MemTotal", "MemAvailable", "CommitLimit", "Committed_AS", "SwapTotal", "SwapFree", "Slab", "SReclaimable", "SUnreclaim")

def read(path):
    try: return Path(path).read_text()
    except OSError as e: return None, str(e)

def kv(path):
    value = read(path)
    if isinstance(value, tuple): return {"_missing": value[1]}
    out = {}
    for line in value.splitlines():
        parts = line.replace(":", "").split()
        if len(parts) >= 2: out[parts[0]] = " ".join(parts[1:])
    return out

def psi():
    text = read("/proc/pressure/memory")
    if isinstance(text, tuple): return {"_missing": text[1]}
    output = {}
    for line in text.splitlines():
        cols = line.split()
        output[cols[0]] = dict(x.split("=", 1) for x in cols[1:])
    return output

def proc(pid):
    stat, status = read(f"/proc/{pid}/stat"), kv(f"/proc/{pid}/status")
    if isinstance(stat, tuple): return {"_missing": stat[1]}
    close = stat.rfind(")")
    fields = stat[close + 2:].split()
    score, adj = read(f"/proc/{pid}/oom_score"), read(f"/proc/{pid}/oom_score_adj")
    def text_or_missing(value):
        return {"_missing": value[1]} if isinstance(value, tuple) else value.strip()
    return {"pid": pid, "name": stat[stat.find("(") + 1:close], "rss_pages": fields[21] if len(fields) > 21 else "NA", "rss_kib": status.get("VmRSS", "NA"), "oom_score": text_or_missing(score), "oom_score_adj": text_or_missing(adj)}

def cgroup(path):
    p = Path(path)
    values = {name: read(p / name) for name in ("memory.current", "memory.max", "memory.high", "memory.swap.max", "memory.stat", "memory.events", "memory.pressure")}
    return {k: ({"_missing": v[1]} if isinstance(v, tuple) else v) for k, v in values.items()}

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("output", type=Path); ap.add_argument("--interval", type=float, default=1); ap.add_argument("--seconds", type=float, default=30); ap.add_argument("--cgroup", action="append", default=[]); ap.add_argument("--pid", action="append", default=[]); a = ap.parse_args()
    if not 0 < a.interval <= a.seconds <= 600: ap.error("require 0 < interval <= seconds <= 600")
    a.output.parent.mkdir(parents=True, exist_ok=True)
    if a.output.exists(): ap.error("output must be new")
    start, deadline = time.monotonic(), time.monotonic() + a.seconds
    manifest = {"clock": "CLOCK_MONOTONIC", "interval_s": a.interval, "meminfo_units": "KiB", "targets": {"cgroups": a.cgroup, "pids": a.pid}}
    with a.output.open("x", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=("cycle_start_s", "cycle_end_s", "elapsed_s", "meminfo_json", "psi_json", "vmstat_json", "cgroups_json", "processes_json")); writer.writeheader()
        while True:
            cycle = time.monotonic(); mem = kv("/proc/meminfo"); row = {k: mem.get(k, "NA") for k in MEM}; row["_units"] = "KiB"
            writer.writerow({"cycle_start_s": f"{cycle:.6f}", "cycle_end_s": f"{time.monotonic():.6f}", "elapsed_s": f"{cycle-start:.6f}", "meminfo_json": json.dumps(row, sort_keys=True), "psi_json": json.dumps(psi(), sort_keys=True), "vmstat_json": json.dumps(kv("/proc/vmstat"), sort_keys=True), "cgroups_json": json.dumps({p: cgroup(p) for p in a.cgroup}, sort_keys=True), "processes_json": json.dumps({p: proc(p) for p in a.pid}, sort_keys=True)}); f.flush()
            if cycle >= deadline: break
            time.sleep(max(0, min(cycle + a.interval, deadline) - time.monotonic()))
    (a.output.with_suffix(".manifest.json")).write_text(json.dumps(manifest, indent=2) + "\n")
if __name__ == "__main__": main()
