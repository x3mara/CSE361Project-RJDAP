import socket
import time
import hashlib, struct, random
import os, csv
from collections import deque
from header import Header, MsgType, Reassembler, send_fragmented, TASK_FMT, RESULT_FMT, HEARTBEAT_FMT
from config import SERVER_SOCK_TIMEOUT, N_WORKERS, DEAD_AFTER, SEED, N_TASKS, CHUNK_SIZE, DIGEST_SIZE, CHECK_INTERVAL, RTO_INIT, RTO_MAX, RTO_MIN, CLOCK_G
from log import init_log, log, log_pkt
from typing import Callable

from dataclasses import dataclass
@dataclass
class InFlight:
    worker_id: int
    attempt_num: int
    sent_at: float

@dataclass
class Task:
    worker_id: int
    attempt_num: int
    completed_at: float

@dataclass
class Crash:
    crash_after: int
    on_crash: Callable

class Server:
    def __init__(self, addr, crashes: dict[int, Crash] = dict(), scenario="baseline", run_id=0, netem="none"):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(addr)
        self.sock.settimeout(SERVER_SOCK_TIMEOUT)
        self.workers = dict() # has the ip addresses + ports
        self.idle_workers = deque()
        self.last_seen = dict()
        self.reasm = Reassembler()
        self.in_flight: dict[int, InFlight] = dict()
        self.completed_tasks = set()
        self.last_check = 0

        self.srtt = dict()
        self.rttvar = dict()
        self.rto = dict()

        self.reassigned_task_count = 0
        self.duplicate_result_count = 0
        self.idle_since = dict()
        self.idle_total = 0.0
        self.worker_idle_total = dict()
        self.worker_compute_total = dict()
        self.task_log: dict[int, Task] = dict()

        self.scenario = scenario
        self.run_id = run_id
        self.netem = netem
        self.crashes = crashes

        self.generate_tasks()

    def generate_tasks(self):
        rng = random.Random(SEED)
        self.attempts = {}
        self.payloads = {} # task_id -> payload
        self.expected = {} # task_id -> correct n
        for tid in range(1, N_TASKS + 1):
            start = tid * CHUNK_SIZE
            end = start + CHUNK_SIZE
            n = rng.randrange(start, end)
            target = hashlib.shake_256(n.to_bytes(8, "big")).digest(DIGEST_SIZE) # funny hash function
            self.attempts[tid] = 0
            self.payloads[tid] = struct.pack(TASK_FMT, target, start, end)
            self.expected[tid] = n
        self.free_tasks = deque(self.payloads) 

    def get_rto(self, wid: int):
        return self.rto.get(wid, RTO_INIT)

    def update_rto(self, wid: int, R: float):
        if wid not in self.srtt:
            self.srtt[wid] = R
            self.rttvar[wid] = R / 2
        else:
            self.rttvar[wid] = 0.75 * self.rttvar[wid] + 0.25 * abs(self.srtt[wid] - R)
            self.srtt[wid] = 0.875 * self.srtt[wid] + 0.125 * R
        rto = self.srtt[wid] + max(CLOCK_G, 4 * self.rttvar[wid])
        self.rto[wid] = min(max(rto, RTO_MIN), RTO_MAX)
        log(f"RTO worker={wid} R={R:.4f} rttvar={self.rttvar[wid]:.4f} srtt={self.srtt[wid]:.4f} rto={self.rto[wid]:.4f}")

    def backoff_rto(self, wid):
        self.rto[wid] = min(2 * self.get_rto(wid), RTO_MAX)

    def is_busy(self, wid):
        return any(f.worker_id == wid for f in self.in_flight.values())

    def mark_idle(self, wid):
        if wid not in self.idle_workers:
            self.idle_workers.append(wid)
            self.idle_since[wid] = time.monotonic()
    
    def check_timeouts(self, now: float):
        for tid, f in list(self.in_flight.items()):
            if now - f.sent_at > self.get_rto(f.worker_id):
                # print(f"oops {tid} worker {f.worker_id}")
                log(f"TIMEOUT task={tid} worker={f.worker_id} att={f.attempt_num}")
                log(f"REASSIGN task={tid}")
                del self.in_flight[tid]
                self.free_tasks.appendleft(tid)
                self.reassigned_task_count += 1
                self.backoff_rto(f.worker_id)

    def check_dead_workers(self, now: float):
        for id in list(self.last_seen): # copy since we delete from last_seen
            if now - self.last_seen[id] > DEAD_AFTER:
                log(f"DEAD worker={id}")
                self.last_seen.pop(id)
                if id in self.idle_workers:
                    self.idle_workers.remove(id) # O(n) coz n is like 10
                self.workers.pop(id)
                self.idle_since.pop(id, None)
                for tid, task in list(self.in_flight.items()):
                    if task.worker_id == id:
                        self.free_tasks.appendleft(tid)
                        self.in_flight.pop(tid)
                        self.reassigned_task_count += 1
            

    def dispatch(self):

        if len(self.idle_workers) == 0:
            return

        while len(self.free_tasks) > 0 and self.free_tasks[0] in self.completed_tasks:
            self.free_tasks.popleft()
        
        if len(self.free_tasks) == 0:
            return

        wid = self.idle_workers.popleft()
        tid = self.free_tasks.popleft()

        t = self.idle_since.pop(wid, None)
        if t is not None:
            self.idle_total += time.monotonic() - t

        self.attempts[tid] += 1
        self.in_flight[tid] = InFlight(wid, self.attempts[tid], time.monotonic())

        log(f"DISPATCH task={tid} worker={wid} att={self.attempts[tid]} rto={self.get_rto(wid):.3f}")
        
        send_fragmented(self.sock,
                        self.workers[wid],
                        MsgType.TASK_DISPATCH,
                        self.payloads[tid],
                        worker_id=wid,
                        task_id=tid,
                        attempt_num=min(self.attempts[tid], 255))

        cr = self.crashes.get(wid, None)
        if cr and cr.crash_after < len(self.completed_tasks):
            log(f"CRASH worker={wid} task={tid} completed={len(self.completed_tasks)}")
            cr.on_crash()

        # print(f"J*bless workers: {self.idle_workers}")

    def receive(self, data, addr):

        try:
            header, payload = Header.unpack(data)
            log_pkt("RX", header, len(data), addr)
        except ValueError as e:
            # print(f"Unpacking Packet Error: {e}")
            return

        payload = self.reasm.add(header, payload)

        if payload is None:
            # print("Not all packets recieved.")
            return

        match header.msg_type:
            case MsgType.WORKER_JOIN:
                if header.worker_id in self.workers.keys():
                    # print("worker already joined")
                    pass
                else:
                    self.workers[header.worker_id] = addr
                    self.mark_idle(header.worker_id)
                    log(f"JOIN worker={header.worker_id}")

                    # print(f"added: {header.worker_id}")

            case MsgType.HEARTBEAT:
                if header.worker_id not in self.workers.keys():
                    # self-healing
                    self.workers[header.worker_id] = addr
                    self.mark_idle(header.worker_id)

                try:
                    it, ct = struct.unpack(HEARTBEAT_FMT, payload)
                    self.worker_idle_total[header.worker_id] = it
                    self.worker_compute_total[header.worker_id] = ct
                except struct.error:
                    pass
                
                self.last_seen[header.worker_id] = time.monotonic()
                if header.task_id == 0 and not self.is_busy(header.worker_id) and header.worker_id not in self.idle_workers:
                    self.mark_idle(header.worker_id)
            
            case MsgType.TASK_RESULT:

                if header.worker_id not in self.workers.keys():
                    return
                try:
                    found, received_n = struct.unpack(RESULT_FMT, payload)
                except struct.error:
                    return
                

                f = self.in_flight.get(header.task_id)
                is_owner = (f is not None and f.worker_id == header.worker_id
                            and min(f.attempt_num, 255) == header.attempt_num)
                if is_owner:
                    del self.in_flight[header.task_id]

                h =Header(MsgType.ACK_RESULT, 
                            worker_id=header.worker_id,
                            task_id=header.task_id,
                            attempt_num=header.attempt_num)
                pkt = h.pack()
                log_pkt("TX", h, len(pkt), self.workers[header.worker_id])
                self.sock.sendto(pkt, addr)

                if header.task_id in self.completed_tasks:
                    self.duplicate_result_count += 1
                    log(f"DUP_DROPPED task={header.task_id} worker={header.worker_id}")
                elif found and received_n == self.expected[header.task_id]:
                    if is_owner and f and f.attempt_num == 1:
                        R = time.monotonic() - f.sent_at
                        self.update_rto(header.worker_id, R)
                    self.completed_tasks.add(header.task_id)
                    self.in_flight.pop(header.task_id, None)
                    self.task_log[header.task_id] = Task(header.worker_id,header.attempt_num,time.monotonic() - self.t_start)
                else:
                    log(f"BAD_RESULT task={header.task_id} worker={header.worker_id} n={received_n}")
                    if is_owner and header.task_id not in self.free_tasks:
                        self.free_tasks.appendleft(header.task_id)

                if not self.is_busy(header.worker_id):
                    self.mark_idle(header.worker_id)

    def print_metrics(self):
        total = time.monotonic() - self.t_start
        idle_ms = sum(self.worker_idle_total.values())
        compute_ms = sum(self.worker_compute_total.values())
        dispatch_ms = int(self.idle_total * 1000)
        print(f"total_completion_time     {total:.3f} s")
        print(f"reassigned_task_count     {self.reassigned_task_count}")
        print(f"duplicate_results_dropped {self.duplicate_result_count}")
        print(f"worker_idle_time_ms       {idle_ms} total, {idle_ms / N_WORKERS:.0f} per worker")
        print(f"worker_compute_time_ms    {compute_ms} total, {compute_ms / N_WORKERS:.0f} per worker")
        print(f"dispatch_wait_ms          {dispatch_ms} total, {dispatch_ms / N_WORKERS:.0f} per worker")

    def write_csv(self):

        total = time.monotonic() - self.t_start
        idle_ms = sum(self.worker_idle_total.values())
        compute_ms = sum(self.worker_compute_total.values())
        dispatch_ms = int(self.idle_total * 1000)

        out = os.environ.get("RJDAP_OUT", ".")
        os.makedirs(out, exist_ok=True)

        with open(os.path.join(out, "metrics.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["scenario", "run", "netem", "seed", "total_completion_time_s",
                        "reassigned_task_count", "duplicate_results_dropped",
                        "worker_idle_time_ms", "worker_compute_time_ms", "dispatch_wait_ms"])
            w.writerow([self.scenario, self.run_id, self.netem, SEED, f"{total:.3f}",
                        self.reassigned_task_count, self.duplicate_result_count,
                        idle_ms, compute_ms, dispatch_ms])

        with open(os.path.join(out, "tasks.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["task_id", "worker_id", "winning_attempt",
                        "total_dispatches", "completed_at_s"])
            for tid in sorted(self.task_log):
                t = self.task_log[tid]
                w.writerow([tid, t.worker_id, t.attempt_num, self.attempts[tid], f"{t.completed_at:.4f}"])

    def run(self):
        self.t_start = time.monotonic()
        init_log("server")

        while len(self.completed_tasks) != N_TASKS:
            try: 
                data, addr = self.sock.recvfrom(65535)
                self.receive(data, addr)
            except socket.timeout:
                data = None
                pass
            except ConnectionResetError:
                pass

            now = time.monotonic()
            if now - self.last_check >= CHECK_INTERVAL:
                self.last_check = now
                self.check_dead_workers(now)
                self.check_timeouts(now)

            self.dispatch() 

        now = time.monotonic()
        for t in self.idle_since.values():
            self.idle_total += now - t

        self.write_csv()
        self.print_metrics()