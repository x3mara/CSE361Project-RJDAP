# Fragmentation check

One baseline run with `DIGEST_SIZE = 500` in `src/config.py` (default 32), so that every task payload (500-byte digest + 8 bytes) exceeds the 496-byte fragment size and each TASK_DISPATCH is sent as 2 fragments.

Command (Windows, no netem, no tcpdump), from `src/`:

```
python main.py --out ../fragmentation_results
```

Seed 442004 (default).

Result: all 1000 tasks completed, 0 reassigned, 0 duplicates, 3.07 s. Every dispatch went out as `frag=0/2` (512 bytes) and `frag=1/2` (28 bytes), 2000 datagrams in total, and every task returned the correct value, so all 1000 dispatches were reassembled correctly. See `logs/server.log` and `logs/worker*.log`.
