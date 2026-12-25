# CSE361 Project 2: RJDAP

**Reliable Job Dispatch & Aggregation Protocol.** RJDAP is a custom UDP protocol in which one server (the Command Hub) hands out 1,000 hash-search tasks to 4 workers. It guarantees that every task is completed and counted exactly once, even when workers crash, packets are lost, or acknowledgments are delayed.

The protocol specification is in [`reports/mini-RFC.pdf`](reports/mini-RFC.pdf).

## Repository layout

```
src/
  main.py              starts the server and 4 worker processes (one run)
  server.py            Command Hub: task queue, dispatch, timeouts, duplicate suppression, metrics
  worker.py            compute node: join, heartbeats, hash search, result retransmission
  header.py            16-byte binary header, fragmentation and reassembly
  config.py            all tunable constants (timeouts, task count, payload limit, ...)
  log.py               per-process packet log with timestamps
  run_experiments.sh   runs every netem scenario 5 times with tcpdump capture
  analyze.py           min/median/max summary and plots from a results folder
reports/               project proposal and Mini-RFC
current_results/       raw output of the latest full sweep (logs, pcaps, CSVs)
fragmentation_results/ raw output of the default sweep with 500-byte digests, showing fragmentation
```

## Requirements

- Python 3.10 or newer (the code uses `match`). Only the standard library is needed to run the protocol.
- `matplotlib`, only for the plots in `analyze.py`: `sudo apt install python3-matplotlib` (or `pip install matplotlib`)
- For the experiments: Linux (or WSL2) with `tc` (iproute2), `tcpdump` and `sudo`.

Tested on: **Windows 11** with **Python 3.14.3** (single runs), and **WSL2 (Ubuntu)** with **Python 3.12.3** and **matplotlib 3.6.3** (all experiments and plots in `current_results/`).

## Quick start (single run, no network impairment)

Works on Linux and Windows:

```bash
cd src
python3 main.py                                   # baseline, default seed
python3 main.py --scenario crash --seed 442005 --out ../results/test
```

| Option | Meaning |
|---|---|
| `--scenario` | `baseline` (default) or `crash` (hard-kills worker 1 once 250 tasks are complete, right after it is sent a task). Other names are only labels; loss and delay are applied by netem, outside the program. |
| `--seed` | Seed for task generation (default 442004). |
| `--out` | Folder for `logs/`, `metrics.csv` and `tasks.csv` (default: repo root). |
| `--run` | Run number, written to `metrics.csv` (default 0). |
| `--netem` | Label of the network impairment, written to `metrics.csv` (default `none`). |
| `--digest-size` | Hash size in bytes (default 32). Above 488, every task dispatch is fragmented. |

The server prints the metrics when all 1,000 tasks are done and then stops the workers.

## Running the experiments

```bash
cd src
./run_experiments.sh
```

This asks for the sudo password once, then:

1. copies `src/` to `~/rjdap_work/src` and runs from there (the Linux filesystem is much faster than `/mnt/c` under WSL; set `WORK=...` to use another folder),
2. runs each scenario 5 times with seeds 442005 to 442009, capturing every run with tcpdump,
3. runs `analyze.py` on the results,
4. copies everything back to `results/<timestamp>/<scenario>/run<N>/` in the repo (also after Ctrl+C or a failure).

Optional variables:

```bash
SCENARIOS="loss" RUNS=1 ./run_experiments.sh        # quick check
DIGEST_SIZE=500 SCENARIOS="baseline loss" ./run_experiments.sh   # with fragmentation (default 32, fragments above 488)
SCENARIOS="baseline crash delay loss1 loss2 loss5 loss loss15 loss20" ./run_experiments.sh   # full sweep (as in current_results/)
```

### Scenarios and netem commands

All scenarios run on the loopback interface (`lo`). The script applies and removes these itself:

| Scenario | netem command | Acceptance criterion |
|---|---|---|
| `baseline` | none | 1,000 tasks complete, 0 duplicates |
| `crash` | none; worker 1 is hard-killed (SIGKILL) after 250 tasks complete, while it holds a task | server detects it, reassigns its tasks, 100% complete |
| `loss` | `sudo tc qdisc add dev lo root netem loss 10%` | duplicates suppressed, no result counted twice |
| `delay` | see below (150 ms on server outbound only) | workers handle delayed ACKs without crashing or retransmitting forever |
| `lossN` | `sudo tc qdisc add dev lo root netem loss N%` | used for the loss vs. reassignment plot |

The delay scenario delays only packets sent by the server (source port 9000):

```bash
sudo tc qdisc add dev lo root handle 1: prio
sudo tc qdisc add dev lo parent 1:3 handle 30: netem delay 150ms
sudo tc filter add dev lo protocol ip parent 1: prio 3 u32 match ip sport 9000 0xffff flowid 1:3
```

Remove any impairment with:

```bash
sudo tc qdisc del dev lo root
```

On Windows, use [Clumsy](https://jagt.github.io/clumsy/) for manual loss or delay. The automated experiments need Linux or WSL2.

### Output of each run

| File | Contents |
|---|---|
| `stdout.txt` | metrics printed by the server, plus `exit=<code>` (124 means the run timed out) |
| `metrics.csv` | one row: scenario, run, netem, seed and the metrics below |
| `tasks.csv` | task distribution: `task_id, worker_id, winning_attempt, total_dispatches, completed_at_s` |
| `logs/*.log` | every sent and received packet, with timestamp, type, task, worker, attempt and fragment |
| `trace.pcap` | tcpdump capture (UDP port 9000 and ports 9101 to 9110), opens in Wireshark |
| `tcpdump.txt` | tcpdump's own messages |

### Metrics

| Metric | Meaning |
|---|---|
| `total_completion_time` | wall-clock time for the full 1,000-task queue |
| `reassigned_task_count` | tasks dispatched again after a timeout or a dead worker |
| `duplicate_results_dropped` | results for already completed tasks, ACKed but not counted |
| `worker_idle_time_ms` | time workers spent waiting for a task, measured on the workers and reported in heartbeats |
| `worker_compute_time_ms` | time workers spent computing tasks and sending results, measured and reported the same way |
| `dispatch_wait_ms` | time the server kept a free worker waiting, measured on the server |

Note: timings include the overhead of tcpdump and per-packet logging, which run on every run.

## Analysis and plots

```bash
cd src
python3 analyze.py ../results/<timestamp>
```

`run_experiments.sh` runs this automatically at the end. It writes into the results folder:

| File | Shows |
|---|---|
| `summary.csv` | min, median and max of every metric, per scenario |
| `loss_vs_reassign.png` | packet loss (0 to 20%) vs. reassigned tasks and dropped duplicates (median of 5 runs) |
| `completion_time.png` | total completion time per scenario (median, min-max) |
| `tasks_per_worker.png` | task distribution across the 4 workers, per scenario |
| `progress_over_time.png` | tasks completed over time for baseline, crash, loss and delay |
| `crash_timeline.png` | crash run: each worker's completions, the kill, the timeout and reassignment, and dead-worker detection |
| `rto_over_time.png` | adaptive RTO and SRTT per worker over time (from `logs/server.log`) |

## Results

`current_results/` holds the final sweep: 9 scenarios x 5 runs, each with logs, `trace.pcap`, `metrics.csv` and `tasks.csv`, plus the summary and plots above. All 45 runs completed all 1,000 tasks. Medians:

| Scenario | Completion time (s) | Reassigned | Duplicates dropped |
|---|---|---|---|
| baseline | 0.93 | 0 | 0 |
| crash | 1.18 | 1 | 0 |
| loss 1% | 2.6 | 26 | 20 |
| loss 2% | 4.3 | 41 | 30 |
| loss 5% | 9.2 | 104 | 90 |
| loss 10% | 21.2 | 205 | 150 |
| loss 15% | 44.0 | 306 | 246 |
| loss 20% | 77.8 | 377 | 292 |
| delay 150 ms | 38.1 | 0 | 0 |

### Fragmentation

The sweep above uses 32-byte digests, so no packet is fragmented. `fragmentation_results/` holds a second sweep (baseline, crash, loss and delay, 5 runs each) with 500-byte digests, where every 508-byte task payload is sent as two fragments (512 and 28 bytes). All 20 runs completed all 1,000 tasks. Medians:

| Scenario | Completion time (s) | Reassigned | Duplicates dropped |
|---|---|---|---|
| baseline | 1.27 | 0 | 0 |
| crash | 1.50 | 1 | 0 |
| loss 10% | 45.7 | 326 | 153 |
| delay 150 ms | 38.8 | 0 | 0 |

Every completed task was reassembled correctly: a task only counts as complete when the worker returns the right value, which requires the full 500-byte target. Loss causes more reassignments than without fragmentation, because losing either fragment loses the whole dispatch. See `fragmentation_results/README.md`.

To force fragmentation in any run, without editing `config.py`:

```bash
python3 main.py --digest-size 500 --out ../results/fragmentation
```

## Configuration

All constants are in `src/config.py`. The main ones:

| Constant | Value | Purpose |
|---|---|---|
| `N_TASKS`, `N_WORKERS` | 1000, 4 | task queue size and worker pool |
| `MAX_PAYLOAD` | 512 | maximum UDP payload per packet, including the 16-byte header; messages over 496 bytes are fragmented |
| `HB_INTERVAL`, `DEAD_AFTER` | 0.1 s, 0.6 s | heartbeat period; a worker is declared dead after 6 missed heartbeats |
| `RTO_INIT`, `RTO_MIN`, `RTO_MAX` | 0.2, 0.2, 2.0 s | adaptive per-worker task timeout (SRTT + 4·RTTVAR, Karn's rule, exponential backoff) |
| `RETRANSMIT_AFTER`, `RESULT_MAX_RETRIES` | 0.5 s, 5 | worker result retransmission timer and cap |
| `DIGEST_SIZE` | 32 | hash size; raise it above 488 (here or with `--digest-size`) to force fragmentation (task payload = digest + 8 bytes) |

## Demo video

Phase 1 demo (prototype): https://drive.google.com/file/d/1rDnUQxhABd9InW_DNyDD3opyYjFL1sw9/view?usp=sharing

Phase 3 demo (final): https://drive.google.com/file/d/1xRfq-kKk7AKq_qGEPekX36qLYPxmbkIl/view?usp=sharing

## Team

- Ahmed Mohamed Emara (24P0359)
- Hajar Mohammed Jaber (24P0217)
- Mohamed Fawzy Elsherbiny (23P0447)
- Youssef Amr Abdelrahman (23P0257)
- Mohamed Bassam Muslim (17T0338)
