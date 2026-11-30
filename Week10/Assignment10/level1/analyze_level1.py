#!/usr/bin/env python3
"""Summarize Level 1 raw evidence without discarding missing or failed runs."""
import argparse
import csv
import json
from pathlib import Path


def number(value):
    try:
        return int(str(value).split()[0])
    except (IndexError, TypeError, ValueError):
        return None


def events(text):
    return {line.split()[0]: number(line.split()[1]) for line in text.splitlines() if len(line.split()) == 2}


def collect_case(path):
    result = {"run_id": path.name, "path": str(path)}
    manifest = path / "manifest.json"
    if manifest.exists():
        result["launcher"] = json.loads(manifest.read_text())
        result["events_final"] = events(result["launcher"].get("events_final", ""))
    collector = path / "memmon.csv"
    if collector.exists():
        rows = list(csv.DictReader(collector.open()))
        result["collector_samples"] = len(rows)
        if rows:
            first, last = rows[0], rows[-1]
            result["memavailable_kib"] = {
                "first": number(json.loads(first["meminfo_json"]).get("MemAvailable")),
                "last": number(json.loads(last["meminfo_json"]).get("MemAvailable")),
            }
            result["first_cgroups"] = json.loads(first["cgroups_json"])
            result["last_cgroups"] = json.loads(last["cgroups_json"])
    parser = path / "oomparse.jsonl"
    if parser.exists():
        result["oom_reports"] = [json.loads(line) for line in parser.read_text().splitlines() if line]
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, default=Path("level1/runs"))
    ap.add_argument("--output", type=Path, default=Path("level1/runs/analysis.json"))
    args = ap.parse_args()
    case_dirs = [args.runs / name for name in ("B-cgroup", "C-group-kill") if (args.runs / name).is_dir()]
    data = {"cases": [collect_case(path) for path in case_dirs], "missing_cases": [name for name in ("B-cgroup", "C-group-kill") if not (args.runs / name).is_dir()]}
    args.output.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"cases": len(data["cases"]), "missing_cases": data["missing_cases"], "output": str(args.output)}))


if __name__ == "__main__":
    main()
