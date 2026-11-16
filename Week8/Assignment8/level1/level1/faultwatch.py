#!/usr/bin/env python3
"""Observe Linux process fault counters, resident memory and pagemap state."""

import argparse
import ctypes
import errno
import math
import mmap
import os
from pathlib import Path
import re
import signal
import struct
import sys
import time

PAGE_SIZE = os.sysconf("SC_PAGE_SIZE")
STATUS_FIELDS = ("VmRSS", "RssAnon", "RssFile", "RssShmem", "VmPTE")
SMAPS_FIELDS = ("Rss", "Pss", "Private_Dirty", "Shared_Clean", "AnonHugePages")
ENTRY = struct.Struct("=Q")
PRESENT = 1 << 63
SWAPPED = 1 << 62
EXCLUSIVE = 1 << 56
PFN_MASK = (1 << 55) - 1
TERMINATION_TIMEOUT = 1.0


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("expected finite nonnegative seconds")
    return number


def options(argv):
    parser = argparse.ArgumentParser(
        usage="%(prog)s [--range START-END] [--pfn] [--interval SEC] PID\n"
              "       %(prog)s [--delay SEC] [--interval SEC] -- COMMAND [ARGS...]")
    parser.add_argument("pid", nargs="?", type=int)
    parser.add_argument("--range", dest="region", metavar="START-END")
    parser.add_argument("--pfn", action="store_true")
    parser.add_argument("--interval", type=seconds, metavar="SEC")
    parser.add_argument("--delay", type=seconds, metavar="SEC")
    command = []
    if "--" in argv:
        separator = argv.index("--")
        command = argv[separator + 1:]
        argv = argv[:separator]
        if not command:
            parser.error("missing command after --")
    args = parser.parse_args(argv)
    if args.interval == 0:
        parser.error("--interval must be positive")
    if command:
        if args.pid is not None or args.region is not None or args.pfn:
            parser.error("PID, --range and --pfn are available only in PID mode")
    elif args.pid is None or not 0 < args.pid <= 2**31 - 1 or args.delay is not None:
        parser.error("PID mode requires a positive PID and does not accept --delay")
    if args.pfn and args.region is None:
        parser.error("--pfn requires --range")
    if args.region is not None:
        match = re.fullmatch(r"(0[xX])?([0-9a-fA-F]+)-(0[xX])?([0-9a-fA-F]+)", args.region)
        if not match:
            parser.error("--range requires hexadecimal START-END")
        start, end = int(match[2], 16), int(match[4], 16)
        if not 0 <= start < end <= 2**64 or start % PAGE_SIZE or end % PAGE_SIZE:
            parser.error("--range must be ascending and aligned to the base page size")
        args.region = start, end
    return args, command


def proc_file(directory, name):
    descriptor = os.open(name, os.O_RDONLY, dir_fd=directory)
    return os.fdopen(descriptor, "r", encoding="utf-8", errors="replace")


def memory_fields(directory, name, fields):
    values = {}
    with proc_file(directory, name) as source:
        for line in source:
            key, _, rest = line.partition(":")
            if key in fields:
                value, unit = rest.split()
                if unit != "kB":
                    raise ValueError(f"{key}: unexpected unit {unit}")
                values[key] = values.get(key, 0) + int(value)
    return values


def pfn_visible():
    # An allocated private page lets us detect PFN masking even if the
    # observed range has no present pages or only zero-valued PFN fields.
    with mmap.mmap(-1, PAGE_SIZE, flags=mmap.MAP_PRIVATE | mmap.MAP_ANONYMOUS) as probe:
        probe[0] = 1
        address = ctypes.addressof(ctypes.c_char.from_buffer(probe))
        with open("/proc/self/pagemap", "rb", buffering=0) as source:
            raw = os.pread(source.fileno(), ENTRY.size, address // PAGE_SIZE * ENTRY.size)
        if len(raw) != ENTRY.size:
            raise OSError("short read on /proc/self/pagemap PFN probe")
        value, = ENTRY.unpack(raw)
        return bool(value & PRESENT and value & PFN_MASK)


def report_range(directory, region, show_pfn):
    start, end = region
    address = start
    counts = dict(present=0, swapped=0, neither=0, exclusive=0)
    frames = set()
    descriptor = os.open("pagemap", os.O_RDONLY, dir_fd=directory)
    with os.fdopen(descriptor, "rb", buffering=0) as source:
        available = False
        if show_pfn:
            try:
                available = pfn_visible()
            except OSError as error:
                print(f"PFN analysis N/A: {error}")
            else:
                if not available:
                    print("PFN analysis N/A: PFNs masked (CAP_SYS_ADMIN in the initial user namespace required)")
        while address < end:
            pages = min((end - address) // PAGE_SIZE, 4096)
            size = pages * ENTRY.size
            raw = os.pread(source.fileno(), size, address // PAGE_SIZE * ENTRY.size)
            if len(raw) != size:
                raise OSError(f"short pagemap read at {address:#x}: {len(raw)} of {size} bytes")
            for (entry,) in ENTRY.iter_unpack(raw):
                if entry & PRESENT:
                    counts["present"] += 1
                    counts["exclusive"] += bool(entry & EXCLUSIVE)
                    if available:
                        frame = entry & PFN_MASK
                        frames.add(frame)
                        print(f"address={address:#x} PFN={frame:#x}")
                elif entry & SWAPPED:
                    counts["swapped"] += 1
                else:
                    counts["neither"] += 1
                address += PAGE_SIZE
    print(f"range [{start:#x},{end:#x}) " + " ".join(f"{k}={v}" for k, v in counts.items()))
    if available:
        print(f"distinct_PFNs={len(frames)}")


def snapshot(directory, pid, started, previous, args):
    now = time.monotonic()
    with proc_file(directory, "stat") as source:
        raw = source.read()
    # The suffix begins at stat field 3 (state). comm can itself contain ')'.
    if ")" not in raw:
        raise ValueError("missing comm terminator in stat")
    fields = raw[raw.rindex(")") + 1:].split()
    if len(fields) <= 9:
        raise ValueError("short stat record")
    minor, major = int(fields[7]), int(fields[9])
    header = f"PID {pid} elapsed_seconds={now - started:.6f}"
    if previous is None:
        print(header + " baseline")
        deltas = "minflt_delta=N/A majflt_delta=N/A"
    else:
        print(header + f" sample_seconds={now - previous[0]:.6f}")
        deltas = f"minflt_delta={minor - previous[1]} majflt_delta={major - previous[2]}"
    print(f"minflt_total={minor} majflt_total={major} {deltas}")
    for name, keys in (("status", STATUS_FIELDS), ("smaps", SMAPS_FIELDS)):
        try:
            values = memory_fields(directory, name, keys)
        except (OSError, ValueError) as error:
            print(f"{name} N/A: {error}")
            values = {}
        print(f"process {name} " + " ".join(f"{k}_KiB={values.get(k, 'N/A')}" for k in keys))
        missing = [key for key in keys if key not in values]
        if missing:
            print(f"{name} unavailable fields: {', '.join(missing)}")
    if args.region is not None:
        try:
            report_range(directory, args.region, args.pfn)
        except (OSError, OverflowError) as error:
            print(f"pagemap range N/A: {error}")
    return now, minor, major, fields[0]


def observe_pid(pid, args):
    directory = os.open(f"/proc/{pid}", os.O_RDONLY | os.O_DIRECTORY)
    try:
        started = time.monotonic()
        previous = None
        while True:
            previous = snapshot(directory, pid, started, previous, args)
            if args.interval is None or previous[3] in ("Z", "X"):
                return 0
            time.sleep(args.interval)
    finally:
        os.close(directory)


def signal_group(pid, sig):
    try:
        os.killpg(pid, sig)
        return True
    except ProcessLookupError:
        return False


def group_exists(pid):
    return signal_group(pid, 0)


def stop_child(pid):
    # posix_spawnp starts the command in its own process group.
    print(f"interrupt: SIGTERM to process group {pid}, timeout={TERMINATION_TIMEOUT:g}s")
    signal_group(pid, signal.SIGTERM)
    deadline = time.monotonic() + TERMINATION_TIMEOUT
    result = None
    while time.monotonic() < deadline:
        if result is None:
            waited = os.wait4(pid, os.WNOHANG)
            if waited[0]:
                result = waited
        if result is not None and not group_exists(pid):
            return result
        time.sleep(0.02)
    if signal_group(pid, signal.SIGKILL):
        print(f"interrupt: SIGKILL to process group {pid}")
    return result or os.wait4(pid, 0)


def exit_report(pid, result):
    _, status, usage = result
    code = os.waitstatus_to_exitcode(status)
    print(f"exit PID={pid} status={code} wait4_minflt={usage.ru_minflt} wait4_majflt={usage.ru_majflt}")
    return code if code >= 0 else 128 - code


def observe_command(command, args):
    interrupted = False

    def request_stop(_signal, _frame):
        nonlocal interrupted
        interrupted = True

    signal.signal(signal.SIGINT, request_stop)
    started = time.monotonic()
    try:
        pid = os.posix_spawnp(command[0], command, os.environ, setpgroup=0,
                              setsigdef=(signal.SIGINT, signal.SIGPIPE))
    except OSError as error:
        print(f"exec {command[0]}: {error}", file=sys.stderr, flush=True)
        return 127 if error.errno == errno.ENOENT else 126

    directory = None
    try:
        next_sample = started + (1 if args.delay is None else args.delay)
        previous = None
        while not interrupted:
            result = os.wait4(pid, os.WNOHANG)
            if result[0]:
                return exit_report(pid, result)
            now = time.monotonic()
            if now >= next_sample:
                try:
                    if directory is None:
                        directory = os.open(f"/proc/{pid}", os.O_RDONLY | os.O_DIRECTORY)
                    previous = snapshot(directory, pid, started, previous, args)
                except (OSError, ValueError) as error:
                    print(f"PID {pid} snapshot unavailable: {error}", file=sys.stderr)
                if args.interval is None or (previous is not None and previous[3] == "Z"):
                    next_sample = math.inf
                else:
                    next_sample = now + args.interval
            time.sleep(min(0.02, max(0, next_sample - time.monotonic())))
        exit_report(pid, stop_child(pid))
        return 130
    finally:
        if directory is not None:
            os.close(directory)


def main():
    sys.stdout.reconfigure(line_buffering=True)
    args, command = options(sys.argv[1:])
    try:
        return observe_command(command, args) if command else observe_pid(args.pid, args)
    except KeyboardInterrupt:
        return 130
    except (OSError, ValueError) as error:
        print(f"faultwatch: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
