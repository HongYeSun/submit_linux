#!/usr/bin/env python3
"""Drive checkpointed Level 1 runs and retain observer and procfs evidence."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import signal
from statistics import median
import subprocess
import tempfile

PAGE = os.sysconf("SC_PAGE_SIZE")
FILE_BYTES = 64 * 1024**2
ANON_PAGES = FILE_BYTES // PAGE
FILE_FAULT_GROUPS = FILE_BYTES // 65536
METRICS = ("minflt_total", "majflt_total", "Rss_KiB", "VmPTE_KiB")
# Predictions in the order (before checkpoint, after checkpoint, pages, minor).
PHASES = {
    "demand": (
        ("Demand write", "mapped", "page-written", ANON_PAGES, ANON_PAGES),
        ("Write every byte after page touch", "page-written", "all-written", ANON_PAGES, 0),
    ),
    "read-write": (
        ("First read", "mapped", "read", ANON_PAGES, ANON_PAGES),
        ("Write after read", "read", "written", ANON_PAGES, ANON_PAGES),
    ),
    "cow": (("Child COW writes", "child-before", "child-after", 16 * 1024**2 // PAGE,
             16 * 1024**2 // PAGE),),
    "file-default": (
        ("Default cold file", "cold-before", "cold-after", ANON_PAGES, FILE_FAULT_GROUPS),
        ("Default warm remapping", "warm-before", "warm-after", ANON_PAGES, FILE_FAULT_GROUPS),
    ),
    "file-random": (
        ("RANDOM cold file", "cold-before", "cold-after", ANON_PAGES, 0),
        ("RANDOM warm remapping", "warm-before", "warm-after", ANON_PAGES, FILE_FAULT_GROUPS),
    ),
    "dense": (("Dense mapping", "baseline", "touched", 256, 256),),
    "sparse": (("Sparse mapping", "baseline", "touched", 256, 256),),
}


def record(log, event, **fields):
    timestamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    print(json.dumps(dict(event=event, utc=timestamp, **fields)), file=log, flush=True)


def values(output):
    return {key: int(value) for key, value in re.findall(r"\b(\w+)=([0-9]+)\b", output)}


def region_smaps(proc, region):
    start, end = (int(address, 16) for address in region.split("-"))
    selected = []
    overlaps = False
    keys = {"Size", "KernelPageSize", "MMUPageSize", "Rss", "Pss", "Private_Dirty",
            "AnonHugePages", "FilePmdMapped", "VmFlags"}
    with (proc / "smaps").open() as source:
        for line in source:
            bounds = re.match(r"^([\da-f]+)-([\da-f]+) ", line)
            if bounds:
                overlaps = int(bounds[1], 16) < end and int(bounds[2], 16) > start
                if overlaps:
                    selected.append(line.rstrip())
            elif overlaps and line.partition(":")[0] in keys:
                selected.append(line.rstrip())
    return selected


def sample(log, case, repeat, checkpoint, pid, region=None, pfn=False):
    proc = Path(f"/proc/{pid}")
    command = ["./faultwatch"]
    if region:
        command += ["--range", region]
    if pfn:
        command += ["--pfn"]
    command += [str(pid)]
    output = subprocess.check_output(command, text=True)
    stat = (proc / "stat").read_text()
    # Remove PID/comm with a right split for independent field selection.
    reference_stat = stat.rsplit(")", 1)[1].strip().split()
    status = (proc / "status").read_text()
    rollup = (proc / "smaps_rollup").read_text()
    status_keys = ("VmRSS", "RssAnon", "RssFile", "RssShmem", "VmPTE")
    rollup_keys = ("Rss", "Pss", "Private_Dirty", "Shared_Clean", "AnonHugePages")
    status_lines = [line for line in status.splitlines() if line.partition(":")[0] in status_keys]
    rollup_lines = [line for line in rollup.splitlines() if line.partition(":")[0] in rollup_keys]
    reference = {"minflt_total": int(reference_stat[7]), "majflt_total": int(reference_stat[9])}
    for line in status_lines + rollup_lines:
        key, _, raw = line.partition(":")
        reference[key + "_KiB"] = int(raw.split()[0])
    observed = values(output)
    # Pss is rounded per VMA in smaps while smaps_rollup rounds the aggregate.
    differences = {key: (observed.get(key), value) for key, value in reference.items()
                   if observed.get(key) != value}
    record(log, "snapshot", case=case, repeat=repeat, checkpoint=checkpoint, pid=pid,
           command=command, output=output, proc_stat=stat.rstrip(), proc_status=status_lines,
           proc_smaps_rollup=rollup_lines, reference_differences=differences,
           region_smaps=region_smaps(proc, region) if region else [],
           baseline_maps=(proc / "maps").read_text().splitlines()
           if case in {"dense", "sparse"} and checkpoint == "baseline" else [])
    if differences.keys() - {"Pss_KiB"}:
        raise RuntimeError(f"reference mismatch at {case}/{checkpoint}: {differences}")
    if region and sum(observed[key] for key in ("present", "swapped", "neither")) != (
        int(region.split("-")[1], 16) - int(region.split("-")[0], 16)
    ) // PAGE:
        raise RuntimeError(f"incomplete pagemap at {case}/{checkpoint}")
    return observed


def run_case(log, case, repeat, file_path, global_drop):
    if case.startswith("file-"):
        command = ["./memory_workload", "file", case.split("-")[1], str(file_path)]
        if global_drop:
            os.sync()
            Path("/proc/sys/vm/drop_caches").write_text("3\n")
            command += ["--external-cold"]
    else:
        command = ["./memory_workload", case]
    record(log, "start", case=case, repeat=repeat, command=command)

    snapshots = {}
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, start_new_session=True) as process:
        try:
            for line in process.stdout:
                match = re.fullmatch(
                    r"checkpoint (\S+) PID=(\d+)(?: START=(\S+) END=(\S+) BYTES=(\d+))?"
                    r"(?: cached_pages=(\d+))?\n", line)
                if not match:
                    raise ValueError(f"unexpected checkpoint output: {line!r}")
                checkpoint, pid, start, end, _, cache = match.groups()
                pid = int(pid)
                region = f"{start}-{end}" if start else None
                record(log, "checkpoint", case=case, repeat=repeat, output=line.rstrip())
                if cache is not None and int(cache) != (0 if checkpoint == "cold-before" else ANON_PAGES):
                    raise RuntimeError(f"{case}/{checkpoint}: unexpected cached page count {cache}")
                snapshots[checkpoint] = sample(log, case, repeat, checkpoint, pid, region)
                if case == "cow" and checkpoint.startswith("child-"):
                    sample(log, case, repeat, checkpoint.replace("child-", "parent-"), process.pid, region)
                if case == "read-write" and checkpoint == "read" and repeat == 1:
                    sample(log, case, repeat, "PFN permission", pid, f"{start}-{int(start, 16) + 4 * PAGE:#x}",
                           pfn=True)
                process.stdin.write("\n")
                process.stdin.flush()
            status = process.wait()
            if status:
                raise subprocess.CalledProcessError(status, command)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise

    for phase, before, after, pages, predicted in PHASES[case]:
        delta = [snapshots[after][key] - snapshots[before][key] for key in METRICS]
        row = dict(phase=phase, pages=pages, predicted_minor=predicted,
                   delta_minor=delta[0], delta_major=delta[1], delta_rss_KiB=delta[2],
                   delta_VmPTE_KiB=delta[3])
        record(log, "phase_delta", case=case, repeat=repeat, **row)
        yield row


def environment(directory):
    commands = [
        ["uname", "-srmo"],
        ["cat", "/etc/os-release"],
        ["getconf", "PAGESIZE"],
        ["nproc"],
        ["free", "-k"],
        ["cat", "/sys/kernel/mm/transparent_hugepage/enabled"],
        ["findmnt", "-T", str(directory), "-n", "-o", "SOURCE,FSTYPE"],
        ["cc", "--version"],
        ["python3", "--version"],
        ["/usr/bin/time", "--version"],
        ["bpftrace", "--version"],
        ["bpftool", "version"],
        ["clang", "--version"],
        ["perf", "--version"],
        ["pkg-config", "--modversion", "libbpf"],
    ]
    for command in commands:
        try:
            result = subprocess.run(command, capture_output=True, text=True)
            yield dict(command=command, output=result.stdout + result.stderr, status=result.returncode)
        except FileNotFoundError:
            yield dict(command=command, output="unavailable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, default=Path("logs/fault-accounting.jsonl"))
    parser.add_argument("--data-dir", type=Path, default=Path("/var/tmp"))
    parser.add_argument("--drop-caches", action="store_true",
                        help="use the global cache drop procedure as root on a dedicated VM only")
    args = parser.parse_args()
    if args.drop_caches and os.geteuid() != 0:
        parser.error("--drop-caches requires root on a dedicated VM")
    if int(os.sysconf("SC_PHYS_PAGES")) * PAGE <= 4 * max(FILE_BYTES * 2, 256 * PAGE * (PAGE // 8)):
        parser.error("insufficient RAM for the workload sizes")
    filesystem = subprocess.check_output(
        ["findmnt", "-T", str(args.data_dir), "-n", "-o", "FSTYPE"], text=True).strip()
    if filesystem in {"tmpfs", "ramfs", "9p", "drvfs"}:
        parser.error("use a disk-backed Linux filesystem for --data-dir")
    args.log.parent.mkdir(parents=True, exist_ok=True)
    rows = defaultdict(list)
    with args.log.open("w", encoding="utf-8", newline="\n") as log:
        record(log, "environment", commands=list(environment(args.data_dir)),
               cache_control="sync + drop_caches=3" if args.drop_caches else "fsync + POSIX_FADV_DONTNEED",
               anonymous_thp="MADV_NOHUGEPAGE")
        record(log, "predictions", phases=PHASES,
               method="base pages for anonymous first touch and COW; 64 KiB fault-around for cached file pages;"
                      " near zero minor on RANDOM cold where readahead is suppressed")
        with tempfile.TemporaryDirectory(prefix="week8-", dir=args.data_dir) as directory:
            file_path = Path(directory) / "input.bin"
            with file_path.open("wb") as destination:
                for index in range(64):
                    block = bytes([index + 1]) * 1024**2
                    destination.write(block)
                destination.flush()
                os.fsync(destination.fileno())
            info = file_path.stat()
            record(log, "file_prepared", path=str(file_path), bytes=info.st_size, blocks_512=info.st_blocks)
            for case in PHASES:
                for repeat in range(1, 4):
                    for row in run_case(log, case, repeat, file_path, args.drop_caches):
                        rows[row["phase"]].append(row)

        for phase, runs in rows.items():
            summary = {key: int(median(run[key] for run in runs)) for key in runs[0] if key != "phase"}
            record(log, "median", phase=phase, **summary)
            print(phase, *summary.values(), sep=" | ")


if __name__ == "__main__":
    main()
