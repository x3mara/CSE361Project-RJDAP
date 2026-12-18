"""Summarize an RJDAP results folder and draw the report plots.

Usage:  python3 analyze.py ../results/<stamp>

Reads every <scenario>/run<N>/metrics.csv and tasks.csv under that folder and writes:
  summary.csv               min / median / max of every metric, per scenario
  loss_vs_reassign.png      packet loss vs reassigned tasks and dropped duplicates
  completion_time.png       completion time per scenario (median, min-max bars)
  tasks_per_worker.png      task distribution per worker, per scenario
"""
import csv, re, sys, statistics as st
from pathlib import Path
from collections import Counter, defaultdict

import matplotlib
matplotlib.use("Agg")              # no window, just files
import matplotlib.pyplot as plt

METRICS = ["total_completion_time_s", "reassigned_task_count",
           "duplicate_results_dropped", "worker_idle_time_ms", "dispatch_wait_ms"]


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def load(root):
    runs = []                                       # one dict per run
    for m in sorted(root.glob("*/run*/metrics.csv")):
        row = read_csv(m)[0]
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
            vals = [float(r[metric]) for r in rs]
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
    ax.legend()
    fig.savefig(root / "tasks_per_worker.png", dpi=150, bbox_inches="tight")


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
    print("plots written to", root)
