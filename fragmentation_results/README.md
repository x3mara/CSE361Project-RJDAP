# Fragmentation results

The default sweep (baseline, crash, 10% loss, 150 ms delay; 5 runs each, seeds 442005 to 442009) with 500-byte digests instead of 32. Every task payload is 508 bytes (500-byte digest + 8 bytes), which exceeds the 496-byte fragment size, so each TASK_DISPATCH is sent as 2 fragments: `frag=0/2` (512 bytes) and `frag=1/2` (28 bytes).

Command (WSL2, with netem and tcpdump), from `src/`:

```
DIGEST_SIZE=500 ./run_experiments.sh
```

All 20 runs completed all 1,000 tasks. Medians of 5 runs:

| Scenario | Completion time (s) | Reassigned | Duplicates dropped |
|---|---|---|---|
| baseline | 1.27 | 0 | 0 |
| crash | 1.50 | 1 | 0 |
| loss 10% | 45.7 | 326 | 153 |
| delay 150 ms | 38.8 | 0 | 0 |

A task only counts as complete when the worker returns the right value, which requires the full 500-byte target, so every completed task was reassembled correctly.

With 10% loss there are more reassignments than with 32-byte digests (326 against 205) because a dispatch is lost if either of its fragments is lost: 1 - 0.9^2 = 19% instead of 10%.

Each `<scenario>/run<N>/` folder has the logs, `trace.pcap`, `metrics.csv` and `tasks.csv`. `summary.csv` has the min, median and max of every metric.
