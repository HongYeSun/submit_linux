#!/usr/bin/env python3
"""Cross-check wait4 totals and exercise faultwatch's lifecycle and diagnostics."""

import os
import signal
import subprocess
import time


def check(args, status=0, input_text=None):
    print("$", subprocess.list2cmdline(args), flush=True)
    result = subprocess.run(args, input=input_text, capture_output=True, text=True, timeout=5)
    print(result.stdout + result.stderr, end="")
    print(f"status={result.returncode}", flush=True)
    assert result.returncode == status
    return result.stdout + result.stderr


def check_pid_mode():
    command = ["python3", "-c", """import ctypes, time
assert ctypes.CDLL(None).prctl(15, b'paren ) name', 0, 0, 0) == 0
print('ready', flush=True)
time.sleep(5)
"""]
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as target:
        try:
            assert target.stdout.readline() == "ready\n"
            args = ["./faultwatch", "--interval", ".05", str(target.pid)]
            print("$", subprocess.list2cmdline(args), flush=True)
            with subprocess.Popen(args, stdout=subprocess.PIPE, text=True) as observer:
                baseline = observer.stdout.readline()
                time.sleep(.15)
                observer.send_signal(signal.SIGINT)
                output = observer.communicate(timeout=3)[0]
                print(baseline + output, end="")
                assert "baseline" in baseline and "sample_seconds=" in output
                assert observer.returncode == 130 and target.poll() is None
            print("PID mode SIGINT: observer exited 130; target remained alive")

            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) as observer:
                baseline = observer.stdout.readline()
                target.terminate()
                target.wait()
                output, error = observer.communicate(timeout=3)
                print(baseline + output + error, end="")
                assert "baseline" in baseline and observer.returncode == 1 and error
        finally:
            if target.poll() is None:
                target.kill()


def main():
    check(["uname", "-srmo"])
    assert "wait4_minflt=" in check(["./faultwatch", "--", "/usr/bin/true"])
    output = check(["./faultwatch", "--delay", ".05", "--interval", ".08", "--", "/usr/bin/sleep", ".3"])
    assert "baseline" in output and "sample_seconds=" in output and "wait4_minflt=" in output

    dense = ["./memory_workload", "dense"]
    check(dense, input_text="\n\n")  # Warm the program image before the comparison.
    check(["./faultwatch", "--", *dense], input_text="\n\n")
    check(["/usr/bin/time", "-f", "GNU time minor=%R major=%F", *dense], input_text="\n\n")

    pid = str(os.getpid())
    check(["./faultwatch", "--range", "1000-1001", pid], 2)
    check(["./faultwatch", "--range", "1000-2000", "--", "/usr/bin/true"], 2)
    check(["./faultwatch", "--interval", "0", pid], 2)
    check(["./faultwatch", "2147483647"], 1)
    check(["./faultwatch", "--", "./absent-command"], 127)
    check_pid_mode()

    command = ["./faultwatch", "--", "/bin/sh", "-c",
               'trap "" TERM; echo child-ready; sleep 4 & wait']
    print("$", subprocess.list2cmdline(command), flush=True)
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as observer:
        ready = observer.stdout.readline()
        observer.send_signal(signal.SIGINT)
        output = observer.communicate(timeout=5)[0]
        print(ready + output, end="")
        assert ready == "child-ready\n"
        assert "timeout=1s" in output and "SIGKILL" in output
        assert "wait4_minflt=" in output and "status=-9" in output and observer.returncode == 130


if __name__ == "__main__":
    main()
