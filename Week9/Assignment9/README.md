# Assignment 9 - Level 1 결과보고서

## 1. 범위와 환경

구현물은 `memhog`의 `anon`, `file`, `probe` 모드와 live `/proc/zoneinfo` 판독기이다.

실험은 Ubuntu WSL2에서 수행했다. 커널은 `6.18.58.1-microsoft-standard-WSL2`, 페이지 크기는 4 KiB, vCPU는 2개, 총 RAM은 8,092,668 KiB였다. `/home/kelly`는 `/dev/sdc`의 ext4이고, 실행 전 `swapon --show`와 `/proc/swaps`는 활성 장치를 보이지 않았다. 따라서 이 Level의 “swap disabled” 상태는 별도 `swapoff` 변경 없이 충족된다. cgroup v2는 사용 중이나 `memory.max`와 `memory.swap.max`는 모두 `max`였다.

사전점검 뒤 idle `MemAvailable`을 P로 고정했다.

| 항목 | 값 |
|---|---:|
| P | 7,736,205,312 bytes (7,377.820 MiB, 7.205 GiB) |
| B의 ext4 file | 11,603,542,016 bytes = 1.5P를 MiB 단위로 내림 |
| C의 cache warm-up | 7,735,345,152 bytes = 1.0P를 MiB 단위로 내림 |
| C의 anon allocation | 6,962,581,504 bytes = 0.9P를 page 단위로 내림 |
| `vm.min_free_kbytes` / `watermark_scale_factor` / `watermark_boost_factor` / `swappiness` | 45056 / 10 / 15000 / 60 |

## 2. 빌드, 재현 및 제출 구성

과제는 Ubuntu WSL2의 Linux 6.x에서만 수행한다. WSL distribution은 kernel, RAM, swap을 공유하므로 다른 WSL workload와 Docker Desktop을 중지한다. 실행기는 non-WSL2, non-ext4 input storage, active swap, PSI 또는 필요 procfs가 없는 환경을 거부한다.

WSL2 안에서 이 디렉터리로 이동해 다음 명령을 실행한다.

```bash
make clean
make CFLAGS='-O2 -g -std=c11 -Wall -Wextra -Wpedantic -Werror'
python3 level1/run_level1.py --duration 60
python3 level1/analyze_level1.py
```

`run_level1.py`는 정확히 세 번 반복하며 기존 `logs/`를 덮어쓰지 않는다. 재현용 ext4 입력 file은 `~/assignment9-level1-data.bin`에 만들며 제출물에는 포함하지 않는다. 제출물은 `memhog.c`, `zoneinfo.py`, `Makefile`, 실험·분석 script, 수정하지 않은 `student_support/sample.py`, 이 README, `logs/`의 9개 raw CSV·9개 probe/workload log·단일 command/status manifest·derived table이다. 컴파일된 `memhog`와 Python bytecode는 생성물이며 제출하지 않는다.

## 3. 구현과 측정 방법

`memhog anon`은 anonymous mapping을 만들고 각 OS page의 전 범위에 결정적 nonzero byte를 쓴 뒤, 지정 hold 동안 mapping을 유지한다. 따라서 `mmap()`만 수행하는 경우가 아니다. `file`은 1 MiB 버퍼의 `read()`로 short read를 처리하고 pass마다 rewind한다. `probe`는 매 100 ms 새 anonymous mapping의 모든 page를 쓰고 `CLOCK_MONOTONIC`로 시간을 재어 unmap하며, 5초 window와 최종 partial window의 nearest-rank p50/p99/max를 출력한다. `zoneinfo.py`는 각 node/zone의 `free`, `min`, `low`, `high` page를 live procfs에서 읽고 `MemFree`, `MemAvailable`도 KiB로 출력한다.

모든 case는 순서대로 collector, separate probe, workload를 시작했다. collector는 제공된 `student_support/sample.py`를 수정 없이 1초 간격으로 실행했다. workload와 probe의 각 phase는 `CLOCK_MONOTONIC` timestamp를 남긴다. 표의 counter rate는 **workload timestamp에 겹치는 CSV의 첫/마지막 표본 차이 ÷ 그 두 표본의 elapsed seconds**이며, `/proc/vmstat`의 누적 counter를 원값으로 쓰지 않았다. `allocstall/s`는 kernel에 존재하는 모든 `vm_allocstall_*` field를 합산했다.

실행 명령의 대표 형태는 다음과 같고, 실제 workload 명령은 각 `logs/L1_*_*.workload.log`, monitor 종료 status와 common-clock boundary는 `logs/run-manifest.json`에 있다.

```bash
make CFLAGS='-O2 -g -std=c11 -Wall -Wextra -Wpedantic -Werror'
python3 student_support/sample.py logs/L1_B_01.csv --seconds 75 --interval 1
timeout --signal=INT 72s ./memhog probe --interval 100 --size 64
./memhog file /home/kelly/assignment9-level1-data.bin --rate 400 --loops 2
./memhog file /home/kelly/assignment9-level1-data.bin --rate 400 --loops 1 --bytes 7735345152
./memhog anon 6962581504 --rate 0 --hold 25
python3 level1/analyze_level1.py
```

각 case를 세 번 실행했다. A는 50초 sleep으로 idle 기준을, B는 1.5P를 400 MiB/s로 두 pass 읽어 약 55초를, C는 1.0P warm-up 뒤 0.9P fill과 25초 hold로 약 46초를 관찰했다. B 1회차는 23,207,084,032 bytes를 55.333초에 읽어 399.98 MiB/s를 기록했다. C 1회차는 6,962,581,504 bytes를 2.580초에 fill했다. 이 값들은 `L1_B_01.workload.log`, `L1_C_01.workload.log`에 있다.

## 4. Watermarks와 idle 기준

Idle A1 시작 snapshot에서 DMA32는 `free/min/low/high = 14549/5563/6953/8343` pages, Normal은 `8730/5700/7125/8550` pages였다. Normal의 free는 high보다 겨우 180 pages 높고 `MemFree`는 93,116 KiB였지만, `MemAvailable`은 7,532,736 KiB였다. 즉 low `MemFree`만으로 memory shortage라고 결론낼 수 없다. Linux는 reclaim 가능한 file cache를 포함해 allocation 가능 headroom을 `MemAvailable`로 추정한다.

watermark의 순서는 `min < low < high`다. zone별 free가 high 아래로 내려가면 kswapd가 background reclaim으로 high 근처까지 되돌리려 하고, low 부근에서는 wakeup/pressure가 강해진다. request가 쓸 수 있는 zone에서 free reserve를 즉시 확보하지 못하면 allocating task가 direct reclaim과 allocstall을 겪을 수 있다. `vm.min_free_kbytes`는 base reserve를, `watermark_scale_factor`는 zone 크기에 따른 watermark 간격에 영향을 준다. `watermark_boost_factor`는 fragmentation 등 후에 watermark를 일시 boost할 수 있으므로, 단순히 `low - min`이 모든 zone에서 동일하다고 가정하면 안 된다.

## 5. 세 case의 결과

아래는 raw CSV에서 계산한 모든 valid run이다. probe p99는 probe 전체 run의 단일 percentile이며 window별 p99 평균이 아니다.

| Case/run | overlap s | MemAvailable start -> end KiB | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |
|---|---:|---:|---:|---:|---:|---:|
| A1 | 49.011 | 7,526,344 -> 7,524,964 | 0.0 | 0.0 | 0.0 | 107 / 400 |
| A2 | 49.010 | 7,526,660 -> 7,523,964 | 0.0 | 0.0 | 0.0 | 108 / 518 |
| A3 | 49.011 | 7,529,380 -> 7,527,368 | 0.0 | 0.0 | 0.0 | 105 / 330 |
| B1 | 55.007 | 7,516,132 -> 7,610,316 | 92,945.5 | 8,729.8 | 9.3 | 116 / 735 |
| B2 | 55.008 | 7,599,480 -> 7,591,532 | 99,676.8 | 2,524.6 | 3.1 | 99 / 1,872 |
| B3 | 55.007 | 7,591,100 -> 7,597,256 | 99,407.5 | 2,412.6 | 3.1 | 70 / 540 |
| C1 | 46.008 | 7,583,528 -> 1,655,904 | 76,702.1 | 791.7 | 1.9 | 76 / 351 |
| C2 | 46.008 | 7,584,352 -> 2,785,944 | 40,149.0 | 617.6 | 1.1 | 76 / 356 |
| C3 | 46.011 | 7,581,848 -> 799,312 | 39,044.1 | 480.0 | 3.0 | 75 / 419 |

| Case median | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |
|---|---:|---:|---:|---:|
| A (idle) | 0.0 | 0.0 | 0.0 | 107 / 400 |
| B (background file) | 99,407.5 | 2,524.6 | 3.1 | 99 / 735 |
| C (warm + anon) | 40,149.0 | 617.6 | 1.9 | 76 / 356 |

### A - Idle

A의 모든 reclaim rate와 allocstall rate가 0이다. 따라서 p99 330-518 us는 reclaim-induced tail latency가 아니라 baseline scheduler/cache/mapping variation이다. 이 값이 뒤의 probe 결과를 해석하는 기준이다.

### B - Background file-cache pressure

B의 median `pgscan_kswapd`는 99,407.5 pages/s이며 `pgscan_direct` median 2,524.6 pages/s보다 훨씬 크다. 예상한 “주로 background reclaim”과 맞는다. 다만 direct rate와 allocstall이 정확히 0은 아니다. page-cache page를 계속 추가하는 read path도 allocation을 하므로, 충분히 낮은 free-zone 순간에는 그 task가 직접 reclaim을 조금 도울 수 있다. B2의 p99 1,872 us는 A보다 크지만, 세 반복의 p99 spread(540-1,872 us)가 크므로 한 run의 tail spike만으로 지속적인 stall을 주장하지 않는다.

### C - Direct reclaim prediction과 관찰

C 전에 예측한 것은 (1) file warm-up으로 free pages가 줄고, (2) 0.9P anon page를 최대 속도로 실제 write할 때 `pgscan_direct`와 `allocstall`이 A보다 증가하며, (3) probe p99도 악화할 수 있다는 것이었다. Counter 부분은 부분적으로 맞았다. anon fill+hold의 별도 phase 경계를 사용한 rate는 C1/C2/C3 순서대로 `pgscan_direct = 307.7 / 911.3 / 760.2 pages/s`, `allocstall = 0.86 / 1.75 / 4.69 events/s`였다. A의 0보다 크므로 allocating task가 direct path를 전혀 피한 것은 아니다.

그러나 kswapd는 같은 direct phase에서 `61,841.7 / 61,108.0 / 58,610.7 pages/s`로 더 컸다. 또한 median probe p99는 356 us로 idle 400 us보다 상승하지 않았다. 즉 이 bounded load에서는 background reclaim이 reserve를 충분히 회복해 큰 probe tail을 만들기 전에 pressure를 흡수했고, “p99가 반드시 증가한다”는 예측은 관측으로 지지되지 않았다. 이는 실패가 아니라, OOM을 목표로 하지 않고 bounded workload를 쓰라는 과제 안전 조건에 부합하는 결과다.

C의 `MemAvailable` 최소 표본은 C1/C2/C3에서 각각 777,492 / 778,044 / 798,084 KiB였다. 그 CSV row의 Normal free page는 13,142 / 14,131 / 9,401 pages로 모두 해당 high watermark(8,550)보다 위였다. C3가 가장 high에 가까웠다. 정확한 low/min crossing은 1초 CSV로 증명할 수 없고, between-sample crossing은 놓칠 수 있다. 그래서 per-zone row 하나만으로 direct reclaim의 순간을 단정하지 않고, 같은 구간의 `pgscan_direct`와 `allocstall` 증가를 함께 근거로 사용했다.

## 6. 필수 설명 답변

1. **Why can free memory be low on a healthy system, and why is MemAvailable a better estimate of headroom than MemFree?**  
file cache는 빠르게 회수할 수 있는 RAM 사용량이다. `MemFree`는 현재 완전히 비어 있는 page만 세므로 낮아도, cache와 다른 reclaimable memory를 반영하는 `MemAvailable`이 높으면 headroom이 남아 있다. A1의 93 MiB free와 약 7.18 GiB available이 실제 예다.
2. **In terms of watermarks, when does kswapd start, when does it stop, and when does a task start direct reclaim?**  
zone free가 high 아래로 내려가면 kswapd가 background reclaim을 해 high 쪽으로 회복시키려 한다. free가 low/min reserve를 위협하고 request가 쓸 zone에 즉시 page가 없으면 allocation path가 synchronous direct reclaim을 수행하고 task가 대기할 수 있다. A의 0/0과 B/C의 positive scan rates가 차이를 보인다.
3. **Why does direct reclaim raise allocation latency and tail latency, and which counters show that it happened?**  
allocation을 완료하기 전에 task 자신이 page scan, LRU isolation, writeback/reclaim 등의 결과를 기다려야 하므로 wait가 request latency에 들어간다. `pgscan_direct`와 `allocstall_*` 증가는 그 path의 증거다. 이번 run은 direct scan/allocstall 증가를 보였지만 p99 상승은 보이지 않았다. reclaim이 kswapd로 대부분 처리되고 1초 sampling이 짧은 spike를 희석했을 가능성이 있다.
4. **Why must the allocation check use the zones a request can use instead of total free memory?**  
allocation에는 node, zone, DMA 제약과 watermark reserve가 있다. 다른 zone의 free page를 단순 합산해도 target zone의 watermarked reserve를 충족하지 못하면 allocation은 진행할 수 없다. 따라서 Normal과 DMA32의 `free/min/low/high`를 각기 기록해야 한다.

## 7. 한계 및 AI 사용

모든 input 크기, rate, collector interval, probe size와 duration은 세 반복 동안 고정했다. 이 machine은 swap이 없고, global cache drop은 administrator password가 필요한 shared WSL VM에서 수행하지 않았다. 대신 identical ext4 file, rate와 warm-up policy를 유지했다. Raw CSV의 1초 해상도는 watermark crossing의 정확한 순간을 증명하지 못한다. 이 한계는 counter rate, CSV 안의 per-zone state, workload phase time을 함께 남긴 이유다.

`logs/`는 9개 sampler CSV, 9개 workload/probe log, 하나의 command/exit-status manifest와 derived table만 보관한다. per-zone 상태는 별도 snapshot을 중복 저장하지 않고 각 CSV의 `zones_json`에 들어 있다.

Codex를 PDF 요구사항 분석, source 작성, raw-log 분석에 사용했다. Smoke test에서 probe final line의 window start가 latency 값으로 잘못 찍히는 오류를 발견해 monotonic start timestamp로 수정했다. 또한 처음 분석에서는 zone별 `allocstall_*`를 하나의 `vm_allocstall` field처럼 보려 했으나, raw CSV의 실제 schema를 확인한 뒤 모든 해당 field를 합산하도록 analyzer를 고쳤다.
