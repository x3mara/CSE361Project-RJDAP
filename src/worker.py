import socket, time
import random
import threading
import struct
from header import MsgType, Header, Reassembler, send_fragmented, TASK_FMT, RESULT_FMT, HEARTBEAT_FMT
import hashlib
from config import RESULT_MAX_RETRIES, WORKER_SOCK_TIMEOUT, SERVER_ADDR, DIGEST_SIZE, HB_INTERVAL, SEED, RETRANSMIT_AFTER
from log import init_log, log, log_pkt

from dataclasses import dataclass
@dataclass
class Result:
    payload: bytes
    attempt_num: int
    last_sent: float
    retries: int = 0

class Worker():

    def __init__(self, worker_id):
        
        self.id = worker_id
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.reasm = Reassembler()
        self.rng = random.Random(SEED + worker_id)
        self.pending: dict[int, Result] = dict()
        self.cache = dict()
        self.current_task = 0

        self.idle_start = time.monotonic()
        self.idle_total = 0.0
        self.busy_start = None
        self.busy_total = 0.0

        init_log(f"worker{self.id}")
        
        self.sock.bind(("127.0.0.1", 9100 + worker_id))
        self.sock.settimeout(WORKER_SOCK_TIMEOUT)
        # worker join
        h = Header(MsgType.WORKER_JOIN, worker_id=worker_id)
        pkt = h.pack()
        log_pkt("TX",h,len(pkt),SERVER_ADDR)
        self.sock.sendto(pkt,SERVER_ADDR)
        
        self.stop = threading.Event()
        threading.Thread(target=self._hb_loop, daemon=True).start()

    def times_ms(self):
        now = time.monotonic()
        idle, busy, busy_start = self.idle_total, self.busy_total, self.busy_start
        if busy_start is None:
            idle += now - self.idle_start
        else:
            busy += now - busy_start
        return int(idle * 1000), int(busy * 1000)

    def _hb_loop(self):
        while not self.stop.is_set():
            payload = struct.pack(HEARTBEAT_FMT, *self.times_ms())
            h = Header(MsgType.HEARTBEAT, worker_id=self.id, task_id=self.current_task)
            pkt = h.pack(payload)
            log_pkt("TX", h, len(pkt), SERVER_ADDR)
            self.sock.sendto(pkt, SERVER_ADDR)
            self.stop.wait(HB_INTERVAL)

    def run_task(self, target, start, end):
        for n in range(start, end):
            if hashlib.shake_256(n.to_bytes(8, "big")).digest(DIGEST_SIZE) == target:
                return True, n
        return False, 0

    def retransmit_pending(self):
        now = time.time()
        for tid, result in list(self.pending.items()):
            if now - result.last_sent > RETRANSMIT_AFTER:
                self.pending.pop(tid)
                self.pending[tid] = Result(result.payload, result.attempt_num, now, result.retries + 1)
                if self.pending[tid].retries > RESULT_MAX_RETRIES:
                    log(f"GIVEUP task={tid}")
                    del self.pending[tid]
                    continue
                self.send_result(tid, result.attempt_num, result.payload)

    def get_result(self, task_id, payload):
        if task_id not in self.cache:
            target, start, end = struct.unpack(TASK_FMT, payload)
            found, n = self.run_task(target, start, end)
            self.cache[task_id] = struct.pack(RESULT_FMT, found, n)
        return self.cache[task_id]

    def send_result(self, task_id, attempt_num, result):
        send_fragmented(self.sock, SERVER_ADDR, MsgType.TASK_RESULT, result,
                    worker_id=self.id, task_id=task_id,
                    attempt_num=attempt_num)

    def run(self):
        self.idle_start = time.monotonic()

        while True:

            self.retransmit_pending()

            try: 
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                data = None
                continue
            except ConnectionResetError:
                continue

            try:
                header, payload = Header.unpack(data)
                log_pkt("RX", header, len(data), addr)
            except ValueError as e:
                continue
    
            payload = self.reasm.add(header, payload)
    
            if payload is None:
                continue

            match header.msg_type:
                case MsgType.TASK_DISPATCH:
                    now = time.monotonic()
                    self.busy_start = now
                    self.idle_total += now - self.idle_start
                    self.current_task = header.task_id
                    try:
                        result_payload = self.get_result(header.task_id, payload)
                    finally: # i hate everybody and everything
                        self.current_task = 0

                    self.pending[header.task_id] = Result(result_payload, header.attempt_num, time.time())
                    self.send_result(header.task_id, header.attempt_num, result_payload)
                    now = time.monotonic()
                    self.busy_total += now - self.busy_start
                    self.idle_start = now
                    self.busy_start = None
                case MsgType.ACK_RESULT:
                    self.pending.pop(header.task_id, None)
            
            