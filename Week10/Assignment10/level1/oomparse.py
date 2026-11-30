#!/usr/bin/env python3
"""Parse course-style global and memory-cgroup Linux OOM reports into JSONL."""
import argparse
import json
import re
from pathlib import Path

MEMINFO_KEYS = ("anon-rss", "file-rss", "shmem-rss", "slab_reclaimable", "slab_unreclaimable", "free")


def integer(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return None


def field(line, key):
    match = re.search(r"\b" + re.escape(key) + r"[=:](-?\d+)", line)
    return integer(match.group(1)) if match else None


def new_report(run, page_size, total_pages, scope, line_no, line):
    invoked = re.match(r".*?\]?(?:\s*)(.+?) invoked oom-killer:", line)
    return {
        "run": run, "start_line": line_no, "end_line": line_no,
        "page_size": page_size, "total_pages": total_pages, "scope": scope,
        "requester": invoked.group(1).strip() if invoked else None,
        "request": {"raw": line.strip()}, "constraint": None, "meminfo": {},
        "zones": [], "task_table": [], "victim": None, "victims": [], "line_refs": [], "_in_meminfo": False,
    }


def parse_request(report, line):
    for key in ("order", "oom_score_adj"):
        found = field(line, key)
        if found is not None:
            report["request"][key] = found
    gfp = re.search(r"\bgfp_mask=([^,\s]+)", line)
    if gfp:
        report["request"]["gfp_mask"] = gfp.group(1)


def parse_meminfo(report, line):
    for key in MEMINFO_KEYS:
        found = field(line, key)
        if found is not None:
            report["meminfo"][key] = found


def parse_zone(report, line, line_no):
    if "free:" not in line or "min:" not in line:
        return
    values = {key: field(line, key) for key in ("free", "min", "low", "high")}
    if values["free"] is None or values["min"] is None:
        return
    node = re.search(r"Node\s+(\d+)", line)
    zone = re.search(r"(?:zone\s+|Node\s+\d+\s+)([A-Za-z0-9_]+)\s+free:", line)
    report["zones"].append({"line": line_no, "node": integer(node.group(1)) if node else None,
                            "zone": zone.group(1) if zone else None,
                            "units": "kernel-report pages or KiB; retain raw line", "raw": line.strip(), **values})


def parse_task(report, line, line_no):
    match = re.match(r"\s*\[\s*(\d+)\]\s+(.*)$", line)
    if not match:
        return
    parts = match.group(2).split()
    # Older tables have eight fields; current WSL also includes rss_anon/file/shmem.
    if len(parts) < 8:
        return
    if len(parts) >= 11:
        task = {"line": line_no, "pid": integer(match.group(1)), "uid": integer(parts[0]),
                "tgid": integer(parts[1]), "total_vm_pages": integer(parts[2]),
                "rss_pages": integer(parts[3]), "rss_anon_pages": integer(parts[4]),
                "rss_file_pages": integer(parts[5]), "rss_shmem_pages": integer(parts[6]),
                "page_table_bytes": integer(parts[7]), "swapents": integer(parts[8]),
                "oom_score_adj": integer(parts[9]), "name": " ".join(parts[10:]), "raw": line.strip()}
    else:
        task = {"line": line_no, "pid": integer(match.group(1)), "uid": integer(parts[0]),
                "tgid": integer(parts[1]), "total_vm_pages": integer(parts[2]),
                "rss_pages": integer(parts[3]), "page_table_bytes": integer(parts[4]),
                "swapents": integer(parts[5]), "oom_score_adj": integer(parts[6]),
                "name": " ".join(parts[7:]), "raw": line.strip()}
    report["task_table"].append(task)


def parse_victim(report, line, line_no):
    if "Killed process" not in line:
        return
    victim = {"line": line_no, "raw": line.strip()}
    match = re.search(r"Killed process\s+(\d+)\s+\(([^)]+)\)", line)
    if match:
        victim["pid"] = integer(match.group(1))
        victim["name"] = match.group(2)
    for source, destination in (("total-vm", "total_vm_kib"), ("anon-rss", "anon_rss_kib"),
                                ("file-rss", "file_rss_kib"), ("shmem-rss", "shmem_rss_kib"),
                                ("pgtables", "page_table_kib"), ("swapents", "swapents"),
                                ("oom_score_adj", "oom_score_adj")):
        found = field(line, source)
        if found is not None:
            victim[destination] = found
    report["victims"].append(victim)
    if report["victim"] is None:
        report["victim"] = victim


def finalize(report):
    report.pop("_in_meminfo", None)
    for task in report["task_table"]:
        protected = task["oom_score_adj"] == -1000
        task["eligible"] = not protected
        needed = (task["rss_pages"], task["swapents"], task["page_table_bytes"], task["oom_score_adj"])
        if protected or any(value is None for value in needed):
            task["badness_pages"] = None
            continue
        page_table_pages = (task["page_table_bytes"] + report["page_size"] - 1) // report["page_size"]
        adjustment_pages = task["oom_score_adj"] * report["total_pages"] / 1000.0
        task["page_table_pages"] = page_table_pages
        task["adjustment_pages"] = adjustment_pages
        task["badness_pages"] = task["rss_pages"] + task["swapents"] + page_table_pages + adjustment_pages
    report["badness_formula"] = "rss_pages + swapents + ceil(page_table_bytes/page_size) + oom_score_adj*total_pages/1000; adj=-1000 excluded"
    report["incomplete_reasons"] = []
    if not report["requester"]: report["incomplete_reasons"].append("requester unavailable")
    if not report["constraint"]: report["incomplete_reasons"].append("OOM constraint/cgroup unavailable")
    if not report["victims"]: report["incomplete_reasons"].append("victim unavailable")
    if not report["task_table"]: report["incomplete_reasons"].append("task table unavailable")
    report["complete"] = not report["incomplete_reasons"]
    report["ambiguous"] = not report["complete"]
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("log_file", type=Path)
    parser.add_argument("--page-size", type=int, required=True)
    parser.add_argument("--total-pages", type=int, required=True)
    parser.add_argument("--scope", default="unknown")
    parser.add_argument("--run", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.page_size <= 0 or args.total_pages <= 0:
        parser.error("page-size and total-pages must be positive")

    reports, current = [], None
    for line_no, line in enumerate(args.log_file.read_text(errors="replace").splitlines(), 1):
        payload = re.sub(r"^\[\s*\d+(?:\.\d+)?\]\s*", "", line)
        invoked = "invoked oom-killer" in payload
        memcg_start = current is None and "Memory cgroup out of memory" in payload
        if invoked or memcg_start:
            if current:
                current["end_line"] = line_no - 1
                reports.append(finalize(current))
            current = new_report(args.run, args.page_size, args.total_pages, args.scope, line_no, payload)
        if current is None:
            continue
        current["end_line"] = line_no
        current["line_refs"].append(line_no)
        parse_request(current, payload)
        if "Mem-Info:" in payload:
            current["_in_meminfo"] = True
        if re.match(r"\s*\[\s*pid\s*\]", payload) or "Tasks state" in payload:
            current["_in_meminfo"] = False
        if current["_in_meminfo"]:
            parse_meminfo(current, payload)
        parse_zone(current, payload, line_no)
        parse_task(current, payload, line_no)
        if "oom-kill:" in payload or "Memory cgroup out of memory" in payload:
            current["constraint"] = {"line": line_no, "raw": line.strip()}
        parse_victim(current, payload, line_no)
    if current:
        reports.append(finalize(current))

    with args.output.open("x") as output:
        for report in reports:
            output.write(json.dumps(report, sort_keys=True) + "\n")
    print(json.dumps({"reports": len(reports), "output": str(args.output)}))


if __name__ == "__main__":
    main()
