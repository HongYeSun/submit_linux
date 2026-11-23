#!/usr/bin/env python3
"""Run the three bounded Assignment 9 Level 1 cases on WSL2/Linux only."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / 'logs'
SAMPLE = ROOT / 'student_support' / 'sample.py'
MEMHOG = ROOT / 'memhog'


def command_text(argv):
    return shlex.join([str(x) for x in argv])


def mono():
    return time.clock_gettime(time.CLOCK_MONOTONIC)


def meminfo():
    result = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        key, value, *_ = line.replace(':', '').split()
        result[key] = int(value)
    return result


def require_environment(data_path):
    if sys.platform != 'linux' or 'microsoft' not in os.uname().release.lower():
        raise SystemExit('run_level1.py: this assignment run must be executed inside WSL2 Linux')
    if not SAMPLE.is_file() or not MEMHOG.is_file() or not os.access(MEMHOG, os.X_OK):
        raise SystemExit('run_level1.py: run make first; required helper or memhog is missing')
    if shutil.which('timeout') is None:
        raise SystemExit('run_level1.py: GNU timeout is required')
    data_path.parent.mkdir(parents=True, exist_ok=True)
    fstype = subprocess.check_output(['findmnt', '-T', str(data_path.parent), '-no', 'FSTYPE'], text=True).strip()
    if fstype != 'ext4':
        raise SystemExit(f'run_level1.py: data path must be on ext4, found {fstype!r}')
    if Path('/proc/swaps').read_text().strip().splitlines()[1:]:
        raise SystemExit('run_level1.py: active swap found; Level 1 requires no active swap')
    for needed in ('/proc/pressure/memory', '/proc/pressure/cpu', '/proc/zoneinfo', '/proc/vmstat'):
        if not os.access(needed, os.R_OK):
            raise SystemExit(f'run_level1.py: required procfs input is unreadable: {needed}')


def create_file(path, size):
    if path.exists() and path.stat().st_size == size:
        return 'reused_existing_full_file'
    existing = path.stat().st_size if path.exists() else 0
    if existing > size:
        raise RuntimeError(f'existing data file is larger than this run requires: {path}')
    block = bytes((i * 17 + 3) % 251 + 1 for i in range(1024 * 1024))
    written = existing
    with path.open('ab', buffering=0) as handle:
        while written < size:
            chunk = block if size - written >= len(block) else block[:size - written]
            handle.write(chunk)
            written += len(chunk)
        handle.flush()
        os.fsync(handle.fileno())
    return 'resumed_and_completed_full_nonzero_file' if existing else 'created_full_nonzero_file'


def start_logged(command, log_path):
    log = log_path.open('w', encoding='utf-8')
    process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, text=True)
    return process, log


def stop(process, handles):
    if process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    for handle in handles:
        handle.close()
    return process.returncode


def run_case(case, repeat, duration, file_path, warm_bytes, anon_bytes):
    stem = f'L1_{case}_{repeat:02d}'
    collector_csv = LOGS / f'{stem}.csv'
    probe_log = LOGS / f'{stem}.probe.log'
    workload_log = LOGS / f'{stem}.workload.log'
    collector = [sys.executable, str(SAMPLE), str(collector_csv), '--seconds', str(duration + 15), '--interval', '1']
    probe = ['timeout', '--signal=INT', str(duration + 12) + 's', str(MEMHOG), 'probe', '--interval', '100', '--size', '64']
    cp = subprocess.Popen(collector, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
    pp, po = start_logged(probe, probe_log)
    time.sleep(5)
    started = mono()
    commands = []
    with workload_log.open('w', encoding='utf-8') as work:
        if case == 'A':
            commands = [['sleep', str(duration - 10)]]
        elif case == 'B':
            loops = max(1, int(((duration - 10) * 400 * 1024 * 1024 + file_path.stat().st_size - 1) // file_path.stat().st_size))
            commands = [[str(MEMHOG), 'file', str(file_path), '--rate', '400', '--loops', str(loops)]]
        elif case == 'C':
            commands = [
                [str(MEMHOG), 'file', str(file_path), '--rate', '400', '--loops', '1', '--bytes', str(warm_bytes)],
                [str(MEMHOG), 'anon', str(anon_bytes), '--rate', '0', '--hold', str(max(20, duration - 35))],
            ]
        else:
            raise ValueError(case)
        statuses = []
        for command in commands:
            work.write(f'$ {command_text(command)}\n')
            work.write(f'clock_monotonic_s={mono():.6f} phase=command_start\n')
            work.flush()
            done = subprocess.run(command, stdout=work, stderr=subprocess.STDOUT, text=True, check=False)
            statuses.append(done.returncode)
            work.write(f'clock_monotonic_s={mono():.6f} phase=command_end status={done.returncode}\n')
            work.flush()
    ended = mono()
    time.sleep(max(0, duration - 5 - (ended - started)))
    collector_status = stop(cp, ())
    probe_status = stop(pp, (po,))
    record = {
        'case': case, 'repeat': repeat, 'collector_csv': collector_csv.name,
        'collector_command': command_text(collector), 'probe_command': command_text(probe),
        'workload_commands': [command_text(c) for c in commands], 'workload_start_monotonic_s': started,
        'workload_end_monotonic_s': ended, 'workload_elapsed_s': ended - started,
        'workload_statuses': statuses, 'collector_status': collector_status, 'probe_status': probe_status,
    }
    if any(status != 0 for status in statuses) or collector_status not in (0, 130, -2) or probe_status not in (0, 124, 130, -2):
        raise RuntimeError(f'{stem}: unexpected status {record}')
    return record


def write_manifest(records):
    (LOGS / 'run-manifest.json').write_text(json.dumps({'runs': records}, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--duration', type=int, default=75, help='fixed per-case observation duration (seconds)')
    parser.add_argument('--data-file', type=Path, default=Path.home() / 'assignment9-level1-data.bin')
    parser.add_argument('--repeats', type=int, default=3)
    args = parser.parse_args()
    if not 60 <= args.duration <= 180 or args.repeats != 3:
        parser.error('require 60 <= --duration <= 180 and exactly three repeats')
    if LOGS.exists() and any(LOGS.iterdir()):
        raise SystemExit('run_level1.py: logs/ already has files; move them aside before a new controlled run')
    LOGS.mkdir(exist_ok=True)
    require_environment(args.data_file)
    p = meminfo()['MemAvailable'] * 1024
    data_bytes = (p * 3 // 2) // (1024 * 1024) * (1024 * 1024)
    warm_bytes = p // (1024 * 1024) * (1024 * 1024)
    page = os.sysconf('SC_PAGESIZE')
    anon_bytes = (p * 9 // 10) // page * page
    creation = create_file(args.data_file, data_bytes)
    records = []
    for case in ('A', 'B', 'C'):
        for repeat in range(1, 4):
            records.append(run_case(case, repeat, args.duration, args.data_file, warm_bytes, anon_bytes))
            write_manifest(records)
    print('Saved raw Level 1 logs under ' + str(LOGS))


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print('run_level1.py: ' + str(exc), file=sys.stderr)
        sys.exit(1)
