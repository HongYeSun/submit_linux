# Level 1 derived measurements

All rates are `(last cumulative counter - first cumulative counter) / sampled elapsed seconds` over the workload overlap window.

| Case/run | elapsed s | MemAvailable start -> end KiB | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |
|---|---:|---:|---:|---:|---:|---:|
| A1 | 49.011 | 7526344 -> 7524964 | 0.0 | 0.0 | 0.0 | 107/400 |
| A2 | 49.010 | 7526660 -> 7523964 | 0.0 | 0.0 | 0.0 | 108/518 |
| A3 | 49.011 | 7529380 -> 7527368 | 0.0 | 0.0 | 0.0 | 105/330 |
| B1 | 55.007 | 7516132 -> 7610316 | 92945.5 | 8729.8 | 9.3 | 116/735 |
| B2 | 55.008 | 7599480 -> 7591532 | 99676.8 | 2524.6 | 3.1 | 99/1872 |
| B3 | 55.007 | 7591100 -> 7597256 | 99407.5 | 2412.6 | 3.1 | 70/540 |
| C1 | 46.008 | 7583528 -> 1655904 | 76702.1 | 791.7 | 1.9 | 76/351 |
| C2 | 46.008 | 7584352 -> 2785944 | 40149.0 | 617.6 | 1.1 | 76/356 |
| C3 | 46.011 | 7581848 -> 799312 | 39044.1 | 480.0 | 3.0 | 75/419 |

## Per-case medians

| Case | pgscan_kswapd/s | pgscan_direct/s | allocstall/s | probe p50/p99 us |
|---|---:|---:|---:|---:|
| A | 0.0 | 0.0 | 0.0 | 107/400 |
| B | 99407.5 | 2524.6 | 3.1 | 99/735 |
| C | 40149.0 | 617.6 | 1.9 | 76/356 |
