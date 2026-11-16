# Assignment 8 — Level 1 보고서

## 1. 구현 및 제출 파일

| 제출 경로 | 역할 |
|---|---|
| `level1/faultwatch.py` | PID·명령 모드, procfs 파싱, pagemap·PFN, 주기 샘플링, `wait4()`, 종료 처리. `make`가 `./faultwatch`를 생성한다. |
| `level1/memory_workload.c` | 단계별로 멈추는 자체 워크로드. `demand`, `read-write`, `cow`, `file default\|random`, `dense`, `sparse` 모드. `make`가 `./memory_workload`를 생성한다. |
| `workloads/run_level1.py` | 파일 준비, 체크포인트 동기화, 실험별 세 차례 실행, procfs 대조, 단계 차이와 중앙값 계산. |
| `workloads/check_faultwatch.py` | GNU Time과 종료 누계 비교, 인자·PID·프로세스 그룹 종료 검증. |
| `logs/fault-accounting.jsonl`, `logs/validation.txt` | UTC 단계 타임스탬프, 개별 스냅샷, 비교 자료, 33개 단계 차이, 11개 중앙값, CLI 검증 원본. |
| `Makefile`, `README.md` | 빌드, 환경과 재현 절차, 실측 Fault Accounting Table과 해석. |

실행 파일 두 개와 64 MiB 입력 파일은 재현 과정에서 생성한다.

## 2. `faultwatch` 구현 체크리스트

- `./faultwatch [--range START-END] [--pfn] [--interval SEC] PID`로 기존 프로세스를 관찰한다. 구간은 16진수의 페이지 정렬 반개구간 `[START, END)`이며, `--pfn`은 `--range`와 함께 쓴다. 명령 모드에서는 두 옵션을 거부한다.
- `./faultwatch [--delay SEC] [--interval SEC] -- COMMAND [ARGS...]`로 자식을 실행한다. 기본 지연은 1초다. 자식이 그 전에 끝나도 `wait4()` minor/major 누계와 종료 상태를 출력한다. 간격을 지정하면 첫 샘플을 baseline으로 표시하고 이후 경과 시간, 누계와 이전 샘플 대비 fault 증분을 출력한다.
- `/proc/PID/stat`의 마지막 닫는 괄호 뒤에서 `minflt`, `majflt`를 읽는다. `status`의 `VmRSS`, `RssAnon`, `RssFile`, `RssShmem`, `VmPTE`와 전체 `smaps`의 `Pss`, `Private_Dirty`, `Shared_Clean`, `AnonHugePages`를 KiB로 표시한다. 표의 RSS에는 `smaps`의 `Rss` 합계도 사용한다.
- 구간 관찰에서는 런타임 페이지 크기 기준으로 pagemap의 64비트 엔트리를 읽는다. present, swapped, neither는 서로 겹치지 않는다. present 엔트리의 exclusive를 별도로 세고, 권한 확인 후 페이지별 PFN과 서로 다른 PFN 수를 표시한다. PFN 마스킹, 권한, short read, 사라진 PID 및 누락 필드를 진단한다. `neither`에는 미매핑 주소와 아직 접근하지 않은 페이지가 모두 들어갈 수 있다.
- PID 모드에서 Ctrl-C는 관찰자를 종료한다. 명령 모드에서는 별도 프로세스 그룹에 SIGTERM을 보내고 1초 유예 후 필요하면 SIGKILL을 보내 직접 자식을 회수한다.

## 3. 재현 환경과 실행 방법

Ubuntu 26.04.1 LTS / WSL2 3.0.5.0에서 실행했다. 커널은 `6.18.58.1-microsoft-standard-WSL2`, x86-64, vCPU 2개, 기본 페이지 4 KiB, RAM 8,092,664 KiB, swap 0이었다. GCC 15.2.0, Python 3.14.4, bpftrace 0.25.0을 확인했다.

Linux에서 이 디렉터리로 이동한 후 실행한다.

```bash
make CFLAGS="-O2 -g -std=c11 -Wall -Wextra -Wpedantic -Werror"
python3 workloads/run_level1.py --log logs/fault-accounting-rerun.jsonl
python3 workloads/check_faultwatch.py > logs/validation-rerun.txt 2>&1
```

드라이버는 각 작업을 새 프로세스로 3회 시작한다. 각 워크로드가 PID, 체크포인트 이름, 해당 구간의 시작·끝 주소와 바이트 길이를 출력하면 한 줄의 입력을 기다린다. 관찰을 마친 뒤 드라이버가 줄바꿈을 보낸다. 수동 실험은 한 터미널에서 `./memory_workload demand`를 시작하고, 다른 터미널에서 `./faultwatch --range START-END PID`를 실행한다. `START`, `END`, `PID`에는 출력된 값을 넣는다. 명령 모드에서 체크포인트를 진행할 때는 stdin을 파이프나 파일로 제공한다.

파일 실험은 WSL Linux 디스크의 ext4 `/var/tmp`에서 64 MiB 전체를 기록한 뒤 `fsync`한다. 이번 실행은 cold 준비에 파일별 `POSIX_FADV_DONTNEED`를 사용했다. 전용 VM에서 명세의 전역 cache-drop 절차를 적용하려면 root로 드라이버에 `--drop-caches`를 지정한다. 각 cold 실험 전에 `sync` 후 `drop_caches=3`을 적용하며 warm 단계에서는 기존 매핑을 해제하고 동일 파일을 다시 매핑한다.

### 측정 절차

- 실험 유형별로 새 프로세스를 3회씩 시작했다. 최대 예약 구간은 sparse의 512 MiB로 RAM의 25% 이하였다. THP 전역 설정은 `always [madvise] never`였다. 익명 구간의 `MADV_NOHUGEPAGE` 반환값을 검사했고, `smaps`의 `nh`와 `AnonHugePages=0`을 확인했다.
- 워크로드가 입력을 기다리는 동안 관찰했다. `/proc/PID/stat`의 minor/major, `smaps` 전체 `Rss`, `status`의 `VmPTE`에 대해 단계 직후에서 단계 직전 값을 뺐다. COW는 자식의 쓰기 전후만 계산했고 같은 시점에 부모도 관찰했다. dense/sparse는 mmap 전을 기준으로 삼았다. 초기 실행에서 생긴 fault는 해당 단계의 차이에 포함되지 않는다.
- 파일은 WSL 내부 ext4 `/dev/sdc`의 `/var/tmp`에 67,108,864 bytes를 실제로 쓰고 `fsync`했다. 이번 WSL 측정의 cold 준비에는 파일 단위 `POSIX_FADV_DONTNEED`를 사용했다. 명세 §3.1은 전용 VM에서 `sync`와 전역 `drop_caches=3`을 지정한다. 새 매핑을 읽기 직전마다 `mincore`는 cold에서 0/16,384, warm에서 16,384/16,384를 반환했다. 두 경우 모두 읽기 직전 pagemap present는 0이었다.

[실험 원본](logs/fault-accounting.jsonl)에 사전 예측, 실제 실행 명령, UTC 타임스탬프, 체크포인트 주소, raw procfs, 단계별 차이 33개와 중앙값 11개를 기록했다.

## 4. Fault Accounting Table

횟수와 메모리 변화량은 세 차례의 항목별 중앙값이다. 예측은 익명 최초 접근과 COW에서 4 KiB 페이지당 minor fault 1건, 덮어쓰기에서는 0건을 가정했다. 파일은 64 KiB씩 캐시된 페이지를 매핑하는 단순 fault-around 모델로 약 1,024건을 예상했다. `RANDOM` cold는 readahead가 억제되어 대부분 major fault가 될 것으로 보고 minor 0건을 예상했다. 예측과 준비 상태는 첫 실행 전에 로그에 저장했다.

| Phase | Pages touched | Predicted minor | Measured minor / major | ΔRss KiB | ΔVmPTE KiB |
|---|---:|---:|---:|---:|---:|
| Demand write | 16,384 | 16,384 | 16,384 / 0 | +65,536 | +128 |
| Write every byte after page touch | 16,384 | 0 | 0 / 0 | 0 | 0 |
| First read | 16,384 | 16,384 | 16,384 / 0 | 0 | +128 |
| Write after read | 16,384 | 16,384 | 16,384 / 0 | +65,536 | 0 |
| Child COW writes | 4,096 | 4,096 | 4,096 / 0 | 0 | 0 |
| Default cold file | 16,384 | 약 1,024 | 436 / 1 | +65,536 | +80 |
| Default warm remapping | 16,384 | 약 1,024 | 436 / 0 | +65,536 | +80 |
| RANDOM cold file | 16,384 | 0 | 0 / 16,384 | +65,536 | +128 |
| RANDOM warm remapping | 16,384 | 약 1,024 | 1,024 / 0 | +65,536 | +128 |
| Dense mapping | 256 | 256 | 256 / 0 | +1,024 | 0 |
| Sparse mapping | 256 | 256 | 256 / 0 | +1,024 | +1,024 |

기본 cold minor는 435–436건, dense ΔVmPTE는 0–4 KiB, sparse ΔVmPTE는 1,024–1,028 KiB였다. 그 외 표에 제시한 측정값은 세 차례 모두 같았다.

## 5. 실험 해석

### 5.1 Week 7의 Size와 Rss 가설

Week 7에서 8 MiB 익명 BSS 꼬리의 Size/Rss가 8,192/0 KiB였다. 이번 demand 실험도 `mmap` 직후 64 MiB VMA의 Size/Rss가 65,536/0 KiB였고, base page 16,384개가 전부 `neither`였다. 페이지당 한 바이트 쓰자 16,384개가 present이고 구간 Rss가 65,536 KiB가 됐다. 이어서 모든 바이트를 써도 fault와 Rss가 늘지 않았다. read-then-write는 이 가설에 접근 유형의 차이를 추가한다. 익명 첫 접근으로 PTE가 생겨도 읽기만 하면 private Rss가 늘지 않을 수 있다.

### 5.2 익명 첫 읽기와 zero page

첫 읽기 뒤 present는 0에서 16,384개로, VmPTE는 128 KiB 늘었다. 같은 구간의 Rss와 exclusive는 모두 0이었다. 이후 쓰기에서 minor 16,384건과 Rss +65,536 KiB를 얻었고 exclusive도 16,384개가 됐다. 읽기에서 공유 zero page를 매핑하고 쓰기에서 private 페이지를 얻는 경로와 일치한다. 비특권 `--pfn` 검사에서는 마스킹이 감지되어 PFN 분석을 N/A로 기록했다. 이 실행에서 공유 zero page의 PFN 자체는 확인하지 못했다. [Linux pagemap 문서](https://docs.kernel.org/admin-guide/mm/pagemap.html)

### 5.3 Fork와 COW

부모가 먼저 쓸 때 구간의 Rss/Pss는 65,536/65,536 KiB이고 exclusive는 16,384개였다. fork 뒤에는 부모와 자식 각각 Rss 65,536 KiB, Pss 32,768 KiB, exclusive 0개였다. 자식이 16 MiB를 쓰는 동안 부모가 대기했다. 첫 회에서 자식의 minor 누계는 23에서 4,119로 늘었고 부모 누계는 16,449로 같았다. 두 프로세스의 구간 Rss는 그대로였고 Pss는 각각 40,960 KiB, exclusive는 각각 4,096개가 됐다. 쓰기한 16 MiB는 부모와 자식에 각자 남고 나머지 48 MiB는 계속 공유한다. 따라서 각 Pss는 `16 MiB + 48 MiB / 2`다. exclusive는 관측 시점의 매핑 단서다. 다중 페이지 할당에 대한 커널의 집계 방식과 한 프로세스 안의 중복 매핑이 해석에 영향을 줄 수 있다. [Linux pagemap의 bit 56 설명](https://docs.kernel.org/admin-guide/mm/pagemap.html)

### 5.4 Cold와 warm 파일 재매핑

기본 cold는 첫 major fault 뒤 readahead의 영향을 받고, 캐시된 이웃 페이지까지 매핑하는 fault-around로 minor fault도 줄어든다. warm은 새 매핑의 페이지 테이블을 채워야 해서 major가 0이어도 minor가 발생했다. `MADV_RANDOM`을 적용한 cold에서는 읽는 페이지마다 major가 관측됐고, warm에서는 캐시가 이미 채워진 상태에서 16페이지당 평균 1회의 minor가 발생했다. 따라서 이번 결과에서는 `MADV_RANDOM` warm에서도 이웃 페이지를 함께 매핑하는 동작이 관측값과 일치한다. [Linux v6.18 파일 매핑 코드](https://github.com/torvalds/linux/blob/v6.18/mm/filemap.c) · [Linux v6.18 fault-around 코드](https://github.com/torvalds/linux/blob/v6.18/mm/memory.c#L5278-L5355)

기본 모드의 cold와 warm에서 구간 `FilePmdMapped`가 모두 24,576 KiB였다. 2 MiB PMD 매핑 12개가 최하위 PTE 테이블을 건너뛴다. 64 MiB에서 그 12개를 뺀 20개 구간의 PTE 테이블 비용 `20 × 4 KiB = 80 KiB`가 관측값과 일치한다. RANDOM에서는 `FilePmdMapped=0`, `32 × 4 KiB = 128 KiB`였다. 기본 모드의 436건은 사전 모델의 고정 64 KiB 묶음보다 작은 fault 횟수다. PMD 매핑과 큰 파일 folio의 여러 PTE를 한 fault에서 설정할 수 있는 경로가 이 차이의 원인으로 해석된다. 각 fault가 어느 크기를 매핑했는지는 이벤트 단위로 수집하지 않았다. [Linux v6.18 파일 매핑 코드](https://github.com/torvalds/linux/blob/v6.18/mm/filemap.c) · [Linux v6.18의 큰 folio 페이지 테이블 경로](https://github.com/torvalds/linux/blob/v6.18/mm/memory.c#L5178-L5236)

### 5.5 Dense와 sparse의 페이지 테이블 비용

x86-64에서 PTE는 8 bytes이므로 4 KiB짜리 최하위 PTE 테이블 한 장은 512개 base page, 즉 2 MiB 가상 범위를 담당한다. 두 워크로드 모두 256페이지를 써서 Rss가 1,024 KiB 늘었다. 실제 시작 주소와 VmPTE 증분은 아래와 같다.

| 실행 | Dense 시작 주소 | Dense 2 MiB 내 오프셋 | Dense ΔVmPTE KiB | Sparse 시작 주소 | Sparse 1 GiB 내 오프셋 | Sparse ΔVmPTE KiB |
|---|---|---:|---:|---|---:|---:|
| 1 | `0x775d95300000` | `0x100000` | +4 | `0x7526bbe00000` | `0x3be00000` | +1,028 |
| 2 | `0x7e5b9f624000` | `0x24000` | 0 | `0x7c0c96e00000` | `0x16e00000` | +1,024 |
| 3 | `0x7027accf5000` | `0xf5000` | 0 | `0x7fd85b800000` | `0x1b800000` | +1,024 |

dense 매핑은 매번 단일 2 MiB 경계 안에 들어갔다. 2·3회차에는 baseline의 libc 매핑 일부도 같은 2 MiB 구간에 있어서 기존 PTE 테이블을 재사용한 것으로 보인다. sparse는 세 차례 모두 2 MiB에 정렬됐고 256개의 서로 다른 2 MiB 구간을 건드려 최하위 테이블 비용이 `256 × 4 KiB = 1,024 KiB`로 예상된다. 1회차는 1 GiB 경계를 넘으므로 4 KiB짜리 상위 PMD 테이블 추가와 +1,028 KiB가 일치한다. `VmPTE`는 프로세스 전체에 대한 수치여서 어느 상위 테이블이 새로 할당됐는지 직접 열거하지는 않는다.

## 6. 독립 대조와 구현 검증

- PID가 멈춘 시점의 76개 스냅샷을 원본 `stat`, `status`, `smaps_rollup`과 대조했다. fault 누계, Rss, VmPTE 및 다른 수치가 일치했다. Pss는 `smaps_rollup`이 1–6 KiB 높았다. 개별 VMA마다 KiB 단위로 잘라서 합산하는 방식과 커널이 전체를 합산한 뒤 표시하는 방식의 차이와 일치한다. 범위 분류 합계도 전체 페이지 수와 일치했다.
- 같은 dense 워크로드의 별도 실행에서 `wait4()`는 320 minor / 1 major, GNU Time은 333 minor / 1 major였다. 각각 새 프로세스의 시작과 종료까지 포함한 누계라 13건 차이가 있었고, 체크포인트 사이에서 대조한 워크로드 증분은 256 minor / 0 major였다. `true`의 지연 전 종료, 주기 샘플링, 닫는 괄호가 들어간 `comm`, 잘못된 입력, 사라진 PID를 검증했다. 관찰자에 SIGINT를 보내 PID 모드의 대상을 살려 두는지, 명령 모드에서 SIGTERM을 무시하는 그룹에 1초 뒤 SIGKILL을 보내고 직접 자식을 회수하는지도 확인했다.

## 7. AI 사용 명세

Codex를 요구사항 분석, 코드 작성, 실험 실행, 로그 검증과 결과보고서 작성에 사용했다. 명령 실행의 초기 구현은 Python `fork()` 뒤 `exec`하는 방식이었다. GNU Time 대조에서 exec 전 활동이 누계에 개입할 수 있음을 확인한 뒤 프로세스 그룹을 설정하는 `posix_spawnp()`로 바꿨다. 짧은 명령의 종료, 인터럽트 처리, GNU Time 대조와 본 실험을 최종 코드에서 다시 실행했다.
