#!/bin/sh
# Run only after `sudo -v` succeeds in the course WSL2/VM environment.
set -eu
cd "$(dirname "$0")/.."
parent_name=lab10-course-w10l1
parent=/sys/fs/cgroup/$parent_name
uid=$(id -u)
limit_bytes=$((32 * 1024 * 1024))
outside_pid=""

cleanup() {
    if test -n "$outside_pid"; then
        kill "$outside_pid" 2>/dev/null || true
        wait "$outside_pid" 2>/dev/null || true
    fi
    sudo python3 student_support/course_parent.py remove "$parent_name" 2>/dev/null || true
}
trap cleanup EXIT INT TERM
sudo -v
sudo python3 student_support/course_parent.py create "$parent_name"

run_case() {
    case_name=$1
    shift
    out="level1/runs/$case_name"
    test ! -e "$out"
    sudo python3 student_support/labrun.py --parent "$parent" --uid "$uid" --out "$out" --max-mib 32 --seconds 15 "$@" &
    launcher=$!
    cg=""
    for _ in $(seq 1 100); do
        set -- "$parent"/lab10-*
        if test -d "$1"; then cg=$1; break; fi
        sleep 0.05
    done
    test -n "$cg"
    pid=$(cat "$cg/cgroup.procs" | head -n1 || true)
    if test -n "$pid"; then
        sudo python3 level1/memmon.py "$out/memmon.csv" --seconds 15 --interval 0.5 --cgroup "$cg" --pid "$pid"
    else
        sudo python3 level1/memmon.py "$out/memmon.csv" --seconds 15 --interval 0.5 --cgroup "$cg"
    fi
    if wait "$launcher"; then
        launcher_status=0
    else
        launcher_status=$?  # A bounded cgroup OOM normally returns nonzero.
    fi
    printf 'launcher_returncode=%s\n' "$launcher_status" | sudo tee "$out/launcher-status.txt" >/dev/null
    page_size=$(getconf PAGESIZE)
    total_pages=$((limit_bytes / page_size))
    sudo python3 level1/oomparse.py "$out/kernel.log" --page-size "$page_size" \
        --total-pages "$total_pages" --scope "memcg memory.max=$limit_bytes memory.swap.max=0" \
        --run "$case_name" --output "$out/oomparse.jsonl"
}

# The outside workload is deliberately small in shared WSL2. It establishes
# cgroup scope without consuming a large fraction of host headroom.
(./level1/memhog anon 16MiB --rate 4 --hold 15 > level1/runs/B-outside-workload.log 2>&1) &
outside_pid=$!
run_case B-cgroup -- ./level1/memhog anon 48MiB --rate 8 --hold 3
wait "$outside_pid" || true
outside_pid=""
run_case C-group-kill --group-kill -- python3 student_support/group_load.py ./level1/memhog --size 16MiB --count 3 --hold 10
