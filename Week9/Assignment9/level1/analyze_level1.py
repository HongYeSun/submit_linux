#!/usr/bin/env python3
"""Derive Level 1 rates from the supplied sampler CSVs; raw inputs stay unchanged."""
import csv
import json
import re
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / 'logs'
FIELDS = ('vm_pgscan_kswapd', 'vm_pgscan_direct')


def number(value):
    return None if value in ('', 'NA', None) else float(value)


def probe_final(path):
    text = path.read_text(encoding='utf-8')
    found = re.findall(r'phase=probe_final .*?p50_us=(\d+) p99_us=(\d+) max_us=(\d+)', text)
    if not found:
        return None, None
    return int(found[-1][0]), int(found[-1][1])


def one(record):
    with (LOGS / record['collector_csv']).open(newline='', encoding='utf-8') as handle:
        rows = list(csv.DictReader(handle))
    start, end = record['workload_start_monotonic_s'], record['workload_end_monotonic_s']
    selected = [r for r in rows if start <= number(r['monotonic_s']) <= end]
    if len(selected) < 2:
        selected = rows
    first, last = selected[0], selected[-1]
    elapsed = number(last['monotonic_s']) - number(first['monotonic_s'])
    result = {'case': record['case'], 'repeat': record['repeat'], 'elapsed_s': elapsed,
              'mem_available_start_KiB': number(first['MemAvailable_KiB']),
              'mem_available_end_KiB': number(last['MemAvailable_KiB']),
              'probe_p50_us': probe_final(LOGS / f"L1_{record['case']}_{record['repeat']:02d}.probe.log")[0],
              'probe_p99_us': probe_final(LOGS / f"L1_{record['case']}_{record['repeat']:02d}.probe.log")[1]}
    for field in FIELDS:
        begin, finish = number(first.get(field)), number(last.get(field))
        result[field.removeprefix('vm_') + '_per_s'] = None if begin is None or finish is None else (finish - begin) / elapsed
    allocstall_names = [name for name in first if name.startswith('vm_allocstall')]
    result['allocstall_per_s'] = (
        sum((number(last[name]) or 0) - (number(first[name]) or 0) for name in allocstall_names) / elapsed
    )
    return result


def fmt(value, digits=1):
    return 'N/A' if value is None else f'{value:.{digits}f}'


def main():
    records = json.loads((LOGS / 'run-manifest.json').read_text(encoding='utf-8'))['runs']
    runs = [one(record) for record in records]
    lines = ['# Level 1 derived measurements', '', 'All rates are `(last cumulative counter - first cumulative counter) / sampled elapsed seconds` over the workload overlap window.', '',
             '| Case/run | elapsed s | MemAvailable start -> end KiB | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for run in runs:
        lines.append(f"| {run['case']}{run['repeat']} | {fmt(run['elapsed_s'], 3)} | {fmt(run['mem_available_start_KiB'], 0)} -> {fmt(run['mem_available_end_KiB'], 0)} | {fmt(run['pgscan_kswapd_per_s'])} | {fmt(run['pgscan_direct_per_s'])} | {fmt(run['allocstall_per_s'])} | {run['probe_p50_us']}/{run['probe_p99_us']} |")
    lines.extend(['', '## Per-case medians', '', '| Case | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |', '|---|---:|---:|---:|---:|'])
    for case in 'ABC':
        group = [r for r in runs if r['case'] == case]
        median = lambda key: statistics.median([r[key] for r in group if r[key] is not None]) if any(r[key] is not None for r in group) else None
        lines.append(f'| {case} | {fmt(median("pgscan_kswapd_per_s"))} | {fmt(median("pgscan_direct_per_s"))} | {fmt(median("allocstall_per_s"))} | {fmt(median("probe_p50_us"), 0)}/{fmt(median("probe_p99_us"), 0)} |')
    (LOGS / 'level1-derived.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
