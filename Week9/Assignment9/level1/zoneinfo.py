#!/usr/bin/env python3
"""Print live Linux zone watermarks and the two system-wide memory figures."""
from pathlib import Path
import re


def meminfo():
    values = {}
    for line in Path('/proc/meminfo').read_text().splitlines():
        name, value, *_ = line.replace(':', '').split()
        values[name] = value
    return values


def main():
    current = None
    rows = []
    for line in Path('/proc/zoneinfo').read_text().splitlines():
        found = re.match(r'Node\s+(\d+),\s+zone\s+(\S+)', line)
        if found:
            current = {'node': found.group(1), 'zone': found.group(2)}
            rows.append(current)
            continue
        if current is not None:
            found = re.match(r'\s*(pages free|min|low|high)\s+(\d+)\s*$', line)
            if found:
                current[found.group(1).replace('pages ', '')] = found.group(2)
    required = ('free', 'min', 'low', 'high')
    if not rows or any(any(key not in row for key in required) for row in rows):
        raise SystemExit('zoneinfo.py: unable to parse live zone watermarks')
    print('node zone free_pages min_pages low_pages high_pages')
    for row in rows:
        print('{node} {zone} {free} {min} {low} {high}'.format(**row))
    info = meminfo()
    print('MemFree_KiB=' + info['MemFree'])
    print('MemAvailable_KiB=' + info['MemAvailable'])


if __name__ == '__main__':
    main()
