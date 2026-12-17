#!/bin/bash
cd "$(dirname "$0")"
IF=lo
BASE_SEED=442004
STAMP=$(date +%Y%m%d_%H%M%S)
ROOT=$(realpath -m ../results/$STAMP)

clear_netem() { sudo tc qdisc del dev $IF root 2>/dev/null; }
cleanup() {
  sudo pkill -INT -x tcpdump 2>/dev/null
  pkill -f main.py 2>/dev/null
  clear_netem
}
trap cleanup EXIT

apply() {   # $1 = scenario
  clear_netem
  case $1 in
    baseline|crash) ;;
    loss)
      sudo tc qdisc add dev $IF root netem loss 10% ;;
    delay)   # delay only packets sent FROM the server (source port 9000)
      sudo tc qdisc add dev $IF root handle 1: prio
      sudo tc qdisc add dev $IF parent 1:3 handle 30: netem delay 150ms
      sudo tc filter add dev $IF protocol ip parent 1: prio 3 u32 \
           match ip sport 9000 0xffff flowid 1:3 ;;
  esac
}

for sc in baseline crash loss delay; do
  for run in 1 2 3 4 5; do
    seed=$((BASE_SEED + run))
    out=$ROOT/$sc/run$run
    mkdir -p "$out"

    pkill -f main.py 2>/dev/null
    apply $sc

    sudo tcpdump -U -i $IF -Z "$USER" -w "$out/trace.pcap" \
         "udp port 9000 or portrange 9101-9110" 2> "$out/tcpdump.txt" &
    sleep 1

    echo "== $sc run $run (seed $seed)"
    timeout 120 python3 -u main.py --scenario $sc --seed $seed --out "$out" \
         > "$out/stdout.txt" 2>&1
    echo "exit=$?" >> "$out/stdout.txt"      # 124 means the run timed out

    sleep 1
    sudo pkill -INT -x tcpdump
    sleep 1
    pkill -f main.py 2>/dev/null             # orphaned workers after a timeout
    clear_netem
  done
done

echo "done: $ROOT"