"""Summarize an RJDAP results folder and draw the report plots.

Usage:  python3 analyze.py ../results/<stamp>

Reads every <scenario>/run<N>/metrics.csv and tasks.csv under that folder and writes:
  summary.csv               min / median / max of every metric, per scenario
  loss_vs_reassign.png      packet loss vs reassigned tasks and dropped duplicates
  completion_time.png       completion time per scenario (median, min-max bars)
  tasks_per_worker.png      task distribution per worker, per scenario
  progress_over_time.png    tasks completed vs time (baseline, crash, loss, delay)
  crash_timeline.png        when each worker completed tasks in the crash run
  rto_over_time.png         adaptive RTO and SRTT per worker (from logs/server.log)
"""
import csv, re, sys, statistics as st
from pathlib import Path
from collections import Counter, defaultdict

import matplotlib
matplotlib.use("Agg")              # no window, just files
import matplotlib.pyplot as plt

METRICS = ["total_completion_time_s", "reassigned_task_count",
           "duplicate_results_dropped", "worker_idle_time_ms", "worker_compute_time_ms",
           "dispatch_wait_ms"]


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load(root):
    runs = []                                       # one dict per run
    for m in sorted(root.glob("*/run*/metrics.csv")):
        row = read_csv(m)[0]
        row["dir"] = m.parent
        tasks = m.with_name("tasks.csv")
        row["tasks"] = read_csv(tasks) if tasks.exists() else []
        runs.append(row)
    return runs


def by_scenario(runs):
    groups = defaultdict(list)
    for r in runs:
        groups[r["scenario"]].append(r)

    # order: baseline, crash, delay, then the loss scenarios by increasing rate
    def key(sc):
        rate = loss_rate(groups[sc][0]["netem"])
        if sc.startswith("loss") and rate is not None:
            return (1, rate)
        return (0, ["baseline", "crash", "delay"].index(sc) if sc in ("baseline", "crash", "delay") else 9)
    return {sc: groups[sc] for sc in sorted(groups, key=key)}


def loss_rate(netem):
    """'loss 10%' -> 10.0, 'none' -> 0.0, anything else (delay) -> None"""
    if netem == "none":
        return 0.0
    m = re.fullmatch(r"loss (\d+(?:\.\d+)?)%", netem)
    return float(m.group(1)) if m else None


def summary(root, groups):
    rows = []
    for sc, rs in groups.items():
        for metric in METRICS:
            vals = [float(r[metric]) for r in rs if r.get(metric)]
            if not vals:
                continue
            rows.append([sc, metric, len(vals), min(vals), st.median(vals), max(vals)])
    with open(root / "summary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scenario", "metric", "runs", "min", "median", "max"])
        w.writerows(rows)
    for r in rows:
        print(f"{r[0]:9} {r[1]:27} n={r[2]}  min={r[3]:<9g} median={r[4]:<9g} max={r[5]:g}")


def med_err(vals):
    """median and the (below, above) distances for min-max error bars"""
    m = st.median(vals)
    return m, (m - min(vals), max(vals) - m)


def plot_loss(root, runs):
    # group by loss rate (crash runs excluded: they reassign for another reason)
    pts = defaultdict(list)
    for r in runs:
        rate = loss_rate(r["netem"])
        if rate is not None and r["scenario"] != "crash":
            pts[rate].append(r)
    if len(pts) < 2:
        print("loss plot skipped: need baseline and at least one loss scenario")
        return
    x = sorted(pts)
    fig, ax = plt.subplots()
    for metric, label in [("reassigned_task_count", "reassigned tasks"),
                          ("duplicate_results_dropped", "duplicates dropped")]:
        meds = [st.median(float(r[metric]) for r in pts[k]) for k in x]
        ax.plot(x, meds, "o-", label=label)
    ax.set_xlabel("Packet loss (%)")
    ax.set_ylabel("Count per 1,000 tasks (median of runs)")
    ax.set_title("Network loss vs. reassignment count")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.savefig(root / "loss_vs_reassign.png", dpi=150, bbox_inches="tight")


def plot_completion(root, groups):
    names = list(groups)
    meds, errs = zip(*(med_err([float(r["total_completion_time_s"]) for r in groups[n]])
                       for n in names))
    fig, ax = plt.subplots()
    ax.bar(names, meds, yerr=list(zip(*errs)), capsize=4)
    ax.tick_params(axis="x", labelrotation=30)
    ax.set_ylabel("Total completion time (s)")
    ax.set_title("Completion time per scenario (median, min-max)")
    ax.grid(axis="y", alpha=0.3)
    fig.savefig(root / "completion_time.png", dpi=150, bbox_inches="tight")


def plot_workers(root, groups):
    # average number of tasks each worker completed per run
    names = [n for n in groups if any(r["tasks"] for r in groups[n])]
    if not names:
        return
    workers = sorted({int(t["worker_id"]) for n in names for r in groups[n] for t in r["tasks"]})
    width = 0.8 / len(workers)
    fig, ax = plt.subplots()
    for i, wid in enumerate(workers):
        avg = [st.mean(Counter(int(t["worker_id"]) for t in r["tasks"])[wid] for r in groups[n])
               for n in names]
        ax.bar([j + i * width for j in range(len(names))], avg, width, label=f"worker {wid}")
    ax.set_xticks([j + width * (len(workers) - 1) / 2 for j in range(len(names))], names)
    ax.set_ylabel("Tasks completed (mean per run)")
    ax.set_title("Task distribution per worker")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.08), ncol=4)
    fig.savefig(root / "tasks_per_worker.png", dpi=150, bbox_inches="tight")


REQUIRED = ["baseline", "crash", "loss", "delay"]


def first_run(groups, sc):
    """the run with the lowest run number in a scenario (used for the per-run plots)"""
    return min(groups[sc], key=lambda r: int(r["run"]))


def plot_progress(root, groups):
    # tasks completed vs time, one line per required scenario (first run of each)
    fig, ax = plt.subplots()
    for sc in [s for s in REQUIRED if s in groups]:
        times = sorted(float(t["completed_at_s"]) for t in first_run(groups, sc)["tasks"])
        if times:
            ax.plot(times, range(1, len(times) + 1), label=sc)
    ax.set_xlabel("Time since start (s)")
    ax.set_ylabel("Tasks completed")
    ax.set_title("Progress over time (run 1 of each scenario)")
    ax.grid(alpha=0.3)
    ax.legend()
    fig.savefig(root / "progress_over_time.png", dpi=150, bbox_inches="tight")


def log_lines(run_dir):
    f = run_dir / "logs" / "server.log"
    return f.read_text().splitlines() if f.exists() else []


def plot_crash(root, groups):
    if "crash" not in groups:
        return
    run = first_run(groups, "crash")
    tasks = run["tasks"]
    fig, ax = plt.subplots(figsize=(8, 3.5))
    for wid in sorted({int(t["worker_id"]) for t in tasks}):
        xs = [float(t["completed_at_s"]) for t in tasks if int(t["worker_id"]) == wid]
        ax.scatter(xs, [wid] * len(xs), s=6, label=f"worker {wid}")
    # mark the events from the server log (times relative to its first line)
    lines = log_lines(run["dir"])
    if lines:
        t0 = float(lines[0].split()[0])
        def first(pattern):
            for ln in lines:
                if re.search(pattern, ln):
                    return ln, float(ln.split()[0]) - t0
            return None, None
        ln, t_crash = first(r" CRASH ")
        if ln:
            tid = re.search(r"task=(\d+)", ln)[1]
            ax.axvline(t_crash, color="r", linestyle="--",
                       label=f"worker 1 killed, holding task {tid} ({t_crash:.2f} s)")
            _, t_re = first(rf" REASSIGN task={tid}$")
            if t_re is not None:
                ax.axvline(t_re, color="g", linestyle="-.",
                           label=f"task {tid} timed out, reassigned ({t_re:.2f} s)")
            done = [t for t in tasks if t["task_id"] == tid]
            if done:
                ax.scatter([float(done[0]["completed_at_s"])], [int(done[0]["worker_id"])],
                           s=120, marker="*", color="k", zorder=4,
                           label=f"task {tid} completed by worker {done[0]['worker_id']}")
        _, t_dead = first(r" DEAD worker=")
        if t_dead is not None:
            ax.axvline(t_dead, color="k", linestyle=":",
                       label=f"worker 1 declared dead, missed heartbeats ({t_dead:.2f} s)")
    ax.set_yticks(sorted({int(t["worker_id"]) for t in tasks}))
    ax.set_xlabel("Time since start (s)")
    ax.set_ylabel("Worker")
    ax.set_title("Crash scenario: task completions per worker (run 1)")
    ax.legend(loc="center left", bbox_to_anchor=(1, 0.5), fontsize=8)
    fig.savefig(root / "crash_timeline.png", dpi=150, bbox_inches="tight")


RTO_RE = re.compile(r"^(\S+) server RTO worker=(\d+) R=(\S+) rttvar=(\S+) srtt=(\S+) rto=(\S+)")


def plot_rto(root, groups):
    scenarios = [s for s in REQUIRED if s in groups and s != "crash"]
    data = {}
    for sc in scenarios:
        lines = log_lines(first_run(groups, sc)["dir"])
        pts = defaultdict(list)             # worker -> [(t, srtt, rto)]
        for ln in lines:
            m = RTO_RE.match(ln)
            if m:
                t0 = float(lines[0].split()[0])
                pts[int(m[2])].append((float(m[1]) - t0, float(m[5]), float(m[6])))
        if pts:
            data[sc] = pts
    if not data:
        print("RTO plot skipped: no RTO lines in logs/server.log")
        return
    fig, axes = plt.subplots(1, len(data), figsize=(5 * len(data), 3.8), squeeze=False)
    for ax, (sc, pts) in zip(axes[0], data.items()):
        for i, wid in enumerate(sorted(pts)):
            t, srtt, rto = zip(*pts[wid])
            color = f"C{i}"
            ax.plot(t, rto, color=color, label=f"RTO w{wid}")
            ax.plot(t, srtt, color=color, linestyle=":", label=f"SRTT w{wid}")
        ax.set_title(sc)
        ax.set_xlabel("Time since start (s)")
        ax.grid(alpha=0.3)
    axes[0][0].set_ylabel("Seconds")
    axes[0][-1].legend(loc="center left", bbox_to_anchor=(1, 0.5), fontsize=8)
    fig.suptitle("Adaptive timeout per worker (solid RTO, dotted SRTT; run 1)")
    fig.savefig(root / "rto_over_time.png", dpi=150, bbox_inches="tight")


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    runs = load(root)
    if not runs:
        sys.exit(f"no */run*/metrics.csv under {root}")
    groups = by_scenario(runs)
    summary(root, groups)
    plot_loss(root, runs)
    plot_completion(root, groups)
    plot_workers(root, groups)
    plot_progress(root, groups)
    plot_crash(root, groups)
    plot_rto(root, groups)
    print("plots written to", root)
