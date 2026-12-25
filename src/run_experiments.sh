#!/bin/bash
cd "$(dirname "$0")"
IF=lo
BASE_SEED=442004
STAMP=$(date +%Y%m%d_%H%M%S)

# Run from a copy on the Linux filesystem (fast), then copy the results back.
# Running directly on /mnt/c (Windows/OneDrive) makes every log write slow.
REPO_SRC=$(pwd)
FINAL=$(realpath -m "$REPO_SRC/../results/$STAMP")   # where results end up
WORK=${WORK:-$HOME/rjdap_work}
rm -rf "$WORK/src"
mkdir -p "$WORK"
cp -r "$REPO_SRC" "$WORK/src"
rm -rf "$WORK/src/logs" "$WORK/src/__pycache__"
cd "$WORK/src"
ROOT=$WORK/results/$STAMP
SCENARIOS=${SCENARIOS:-"baseline crash loss delay"}
RUNS=${RUNS:-5}
DIGEST_SIZE=${DIGEST_SIZE:-32}   # above 488 forces fragmentation

clear_netem() { sudo tc qdisc del dev $IF root 2>/dev/null; }
cleanup() {
  sudo pkill -INT -x tcpdump 2>/dev/null
  pkill -f main.py 2>/dev/null
  clear_netem
  kill $KEEPALIVE 2>/dev/null
  # copy whatever was produced back to the repo, also after Ctrl-C or a failure
  if [ -d "$ROOT" ]; then
    mkdir -p "$(dirname "$FINAL")"
    cp -r "$ROOT" "$FINAL" && echo "results copied to: $FINAL"
  fi
}
trap cleanup EXIT

# ask for the password once, and keep sudo alive for the whole sweep
sudo -v || exit 1
( while true; do sudo -n true; sleep 60; done ) 2>/dev/null &
KEEPALIVE=$!

apply() {   # $1 = scenario; sets NETEM to a label of what was applied
  clear_netem
  NETEM="none"
  case $1 in
    baseline|crash) ;;
    loss)      # the required 10% scenario
      NETEM="loss 10%"
      sudo tc qdisc add dev $IF root netem $NETEM ;;
    loss[0-9]*)   # loss sweep for the plot, e.g. loss2 loss5 loss15
      NETEM="loss ${1#loss}%"
      sudo tc qdisc add dev $IF root netem $NETEM ;;
    delay)   # delay only packets sent FROM the server (source port 9000)
      NETEM="delay 150ms (server outbound)"
      sudo tc qdisc add dev $IF root handle 1: prio
      sudo tc qdisc add dev $IF parent 1:3 handle 30: netem delay 150ms
      sudo tc filter add dev $IF protocol ip parent 1: prio 3 u32 \
           match ip sport 9000 0xffff flowid 1:3 ;;
  esac
}

# block until tcpdump prints "listening on" (capture is live), max 5 s
wait_tcpdump() {
  for _ in $(seq 100); do
    grep -q "listening on" "$1" 2>/dev/null && return 0
    sleep 0.05
  done
  echo "warning: tcpdump not ready, see $1"
}

for sc in $SCENARIOS; do
  apply $sc                                  # once per scenario, not per run
  for run in $(seq 1 $RUNS); do
    seed=$((BASE_SEED + run))
    out=$ROOT/$sc/run$run
    mkdir -p "$out"

    sudo tcpdump -U -i $IF -Z "$USER" -w "$out/trace.pcap" \
         "udp port 9000 or portrange 9101-9110" 2> "$out/tcpdump.txt" &
    TPID=$!
    wait_tcpdump "$out/tcpdump.txt"          # replaces sleep 1

    echo "== $sc run $run (seed $seed, netem: $NETEM, digest: $DIGEST_SIZE)"
    timeout 120 python3 -u main.py --scenario $sc --seed $seed --run $run \
         --netem "$NETEM" --digest-size "$DIGEST_SIZE" --out "$out" > "$out/stdout.txt" 2>&1
    rc=$?
    echo "exit=$rc" >> "$out/stdout.txt"     # 124 means the run timed out

    sudo pkill -INT -x tcpdump
    wait $TPID 2>/dev/null                   # returns as soon as the pcap is flushed and closed
    [ $rc -ne 0 ] && pkill -f main.py 2>/dev/null   # orphaned workers, only after a failed run
  done
done

echo "sweep done: $ROOT"

# summary + plots, written into the results folder before it is copied back
if [ -f analyze.py ]; then
  python3 analyze.py "$ROOT" || echo "analyze.py failed, results are still copied"
fi
