# Assignment 10 Level 1

## Scope and current status

This README is the Level 1 result report and reproduction guide. The submitted work is limited to `memhog` extensions, `memmon`, and scoped `oomparse`; it does not implement Level 2 board/earlyoom or Level 3 diagnosis/tracing work.

The safe unprivileged functional checks, one `memmon` collection run, and B/C bounded cgroup OOM cases completed. A/D global/exempt analysis remains incomplete because no disposable VM or matched supplied traces are available in this workspace.

## Student implementation and submission files

| File | Role |
|---|---|
| `memhog.c` | Preserves `anon`, `file`, and `probe`; adds `reserve`, `--touch`, `--step`, and checked `--adj` read-back. |
| `memmon.py` | Writes timestamped system, PSI, vmstat, target-cgroup, and selected-process data to CSV with a unit/target manifest. |
| `oomparse.py` | Emits JSONL only for recognized global or memory-cgroup OOM reports, retains line references, and flags incomplete reports. |
| `run_level1.py`, `check_adj.py`, `run_cgroup_cases.sh`, `analyze_level1.py` | Reproducible functional, `oom_score_adj`, cgroup runs, and raw-log summaries. |
| `runs/` | Raw preflight/build logs, command manifest, workload output, collector CSV, and cgroup preflight result. |

Submit the files above and `../Makefile`. Do not submit the generated `level1/memhog` executable. `student_support/` is instructor-supplied code; retain its source/hash separately and do not present it as student implementation.

## Environment and build

`runs/preflight.json` records the raw environment. The tested environment was Ubuntu 26.04.1 on WSL2, kernel `6.18.58.1-microsoft-standard-WSL2`, x86-64, 2 CPUs, and 4096-byte pages. Swap was absent. `overcommit_memory=0`, `overcommit_ratio=50`, `panic_on_oom=0`, and `oom_kill_allocating_task=0`.

Run in WSL2 or the course Linux VM:

```sh
make clean
make level1 > level1/runs/build.log 2>&1
python3 level1/run_level1.py
```

The compiler completed without warnings in `runs/build.log`. `runs/functional/manifest.json` records every functional command and exit code on a `CLOCK_MONOTONIC` timeline.

## Functional results

| Check | Command parameters | Observed result |
|---|---|---|
| Reserve then touch | `reserve 24MiB --touch 0.5 --step 4MiB` | `Committed_AS` changed from 793,392 to 817,968 KiB. The three touch steps reached 12 MiB. The sampled `MemAvailable` stayed 7,553,904 KiB, so this short light run does not establish a global headroom trend. |
| Untouched reservation | `reserve 256MiB --touch 0` | Reservation succeeded; `Committed_AS` changed from 793,392 to 1,055,536 KiB. No pages were deliberately touched. This shows reservation/commit accounting is distinct from resident use, not that a later touch is safe. |
| Positive adjustment | `anon 8MiB --hold 1 --adj 500` | Read-back was exactly `500`. |
| Protected adjustment attempt | `anon 1MiB --hold 0 --adj -1000` | Failed with `Permission denied` as non-root. This is the observed credential-specific result, not a universal rule about restoring an allowed floor. |
| Fork/exec inheritance | `check_adj.py` | Parent changed from `0` to `500`; an exec'd `/bin/cat` child read `500`. |
| Probe | `probe --interval 100 --size 64`, stopped after 3 s | 31 fresh-map/write samples; p50 85 us, p99/max 129 us. |
| Parser no-fabrication check | `oomparse.py /dev/null ...` | Zero reports emitted. This validates that empty input does not become a synthetic OOM record; it is not OOM parsing evidence. |

## memmon collection run

The exact command sequence was:

```sh
(./level1/memhog anon 32MiB --hold 3 > level1/runs/memmon/workload.log 2>&1) &
pid=$!
python3 level1/memmon.py level1/runs/memmon/memmon.csv \
  --seconds 4 --interval 0.5 --pid "$pid"
wait "$pid"
```

`runs/memmon/memmon.csv` contains nine samples. While present, the workload RSS was 34,840 KiB; `MemAvailable` changed from 7,534,884 to 7,535,344 KiB and memory PSI `some/full` remained zero. This was a small correctness/collection run, not pressure or OOM evidence.

## B and C cgroup OOM results

The following command created only the temporary `lab10-course-w10l1` parent, used the supplied bounded launcher, collected with `memmon` outside the target group, parsed each kernel log, and removed the empty parent on exit:

```sh
make level1
sh level1/run_cgroup_cases.sh
python3 level1/analyze_level1.py
make clean
```

| Case | Fixed scope and workload | Kernel requester and victim | cgroup evidence | Interpretation |
|---|---|---|---|---|
| B cgroup | `memory.max=33,554,432` bytes; `memory.swap.max=0`; `memhog anon 48MiB --rate 8 --hold 3` | requester `memhog`, order 0, `gfp_mask=0xcc0(GFP_KERNEL)`, adj 0; victim `memhog` (kernel PID 788; anon/file/shmem 32,512/1,920/0 KiB) | final events: `max=43`, `oom=1`, `oom_kill=1`, `oom_group_kill=0`; peak sampled `memory.current=30,728,192` bytes | The kernel reported `CONSTRAINT_MEMCG` for the target group. The 16 MiB outside workload started before B and ended normally after it, so it was not a candidate in this cgroup-scoped OOM. |
| C group kill | same 32 MiB/swap-zero limit; three 16 MiB children, `memory.oom.group=1` | requester `memhog` (kernel PID 830); unique killed members: Python parent 825 and memhog 830, 831, 832 | final events: `max=101`, `oom=3`, `oom_kill=5`, `oom_group_kill=1`; peak sampled `memory.current=6,447,104` bytes | The kernel log explicitly states that tasks in the cgroup would be killed because `memory.oom.group` was set. The group event and all four unique member PIDs establish group termination. |

Kernel PID values need not equal the launcher PID in WSL. The cgroup constraint, command, start ticks, and target-group path are the identity evidence; do not join the two PID namespaces by number alone.

The parser uses the effective 32 MiB memcg scope (`total_pages=8,192`) and swap limit zero for these badness calculations. B's only eligible task, PID 788, is 8,636 pages (`rss=8,608 + page tables=28 + swapents=0 + adj=0`). C's eligible task scores are PID 825=3,889, 830=4,226, 831=1,615, and 832=1,662 pages. Group kill is not a claim that PID 830 alone had to be chosen by the largest score: after the initial OOM decision, `memory.oom.group=1` terminates all members.

`memmon.csv` has 31 samples for each case. After the launcher removes the child cgroup, later rows deliberately record missing-field reasons rather than zero values. Use the launcher's final `memory.events` in `manifest.json` for the terminal event count. Global `MemAvailable` changed only from 7,600,212 to 7,588,416 KiB in B and from 7,599,048 to 7,613,228 KiB in C, consistent with a local limit rather than a global-memory claim.

## Evidence still required before final submission

1. A/D from a disposable-VM run or supplied matched traces, one annotated A OOM report, and at least two scoped page-size-based raw-badness calculations. In D, explicitly exclude adj `-1000` candidates.
2. A log-retention comparison and the permitted overcommit 0/1/2 evidence route.
3. Final explanations of reservation versus touch, requester versus victim, candidate scope, adj protection, oom reaper/normal exit, `memory.high` versus `memory.max`, and `memory.oom.group`.

## Supplied support provenance

The following supplied files were used unchanged. SHA-256 values identify the course-package version used for the run.

| File | SHA-256 |
|---|---|
| `student_support/labrun.py` | `1DD8AE2865FE9C1F4F4333D97EF4FE9E9EA3003D3C8695F2BDAE2C49097BFB8F` |
| `student_support/course_parent.py` | `C8AADE43B27A0F514217680FBA46D7A502B187AAAB5B8BC4CB11D954C11BB72B` |
| `student_support/group_load.py` | `6C11598972F7E9AA0C97123DC4BAAFCE2DE3D97098FBF36F584B12556E0A7AD4` |
| `student_support/observe.py` | `D0500D5FD0DBFA262EB3DD6FBBEE0CDA3BE5BB3A6FE89B9B60B3F42B7A57D923` |
| `student_support/preflight.py` | `37F57D288A382BDBB0CB6E8DA1BF0A515D73E209687973A34264EB5AFAC956BA` |

## AI use

Codex was used to read the assignment specification, implement and test the student files, and summarize raw logs. One generated suggestion that `oom_score_adj=-1000` should be treated as an ordinary non-root setting was rejected after the actual test returned `Permission denied`; the report keeps the measured, credential-specific outcome instead.
