import socket
import time
import hashlib, struct, random
from collections import deque
from header import Header, MsgType, Reassembler, send_fragmented, TASK_FMT, RESULT_FMT
from config import DEAD_AFTER, SEED, N_TASKS, CHUNK_SIZE, DIGEST_SIZE

from dataclasses import dataclass
@dataclass
class InFlight:
    worker_id: int
    attempt_num: int
    sent_at: float

class Server:
    def __init__(self, addr):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(addr)
        self.sock.settimeout(0.1)
        self.workers = dict() # has the ip addresses + ports
        self.idle_workers = deque()
        self.last_seen = dict()
        self.reasm = Reassembler()
        self.in_flight: dict[int, InFlight] = dict()
        self.completed_tasks = set()
        self.reassigned_task_count = 0
        self.duplicate_result_count = 0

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

    def check_dead_workers(self, now: float):
        for id in list(self.last_seen): # copy since we delete from last_seen
            if now - self.last_seen[id] > DEAD_AFTER:
                self.last_seen.pop(id)
                self.idle_workers.remove(id) # O(n) coz n is like 10
                self.workers.pop(id)
                for tid, task in list(self.in_flight.items()):
                    if task.worker_id == id:
                        self.free_tasks.appendleft(tid)
                        self.in_flight.pop(tid)
                        self.reassigned_task_count += 1
            

    def send(self):

        if len(self.idle_workers) == 0:
            # print("all workers are busy")
            return
        if len(self.free_tasks) == 0:
            # print("no currently free tasks")
            return

        wid = self.idle_workers.popleft()
        tid = self.free_tasks.popleft()

        self.attempts[tid] += 1
        self.in_flight[tid] = InFlight(wid, self.attempts[tid], time.time())

        send_fragmented(self.sock,
                        self.workers[wid],
                        MsgType.TASK_DISPATCH,
                        self.payloads[tid],
                        worker_id=wid,
                        task_id=tid,
                        attempt_num=self.attempts[tid])

        print(f"J*bless workers: {self.idle_workers}")

    def receive(self, data, addr):

        try:
            header, payload = Header.unpack(data)
        except ValueError as e:
            print(f"Unpacking Packet Error: {e}")
            return

        payload = self.reasm.add(header, payload)

        if payload is None:
            print("Not all packets recieved.")
            return

        match header.msg_type:
            case MsgType.WORKER_JOIN:
                if header.worker_id in self.workers.keys():
                    print("worker already joined")
                else:
                    self.workers[header.worker_id] = addr
                    self.idle_workers.append(header.worker_id)

                    print(f"added: {header.worker_id}")

            case MsgType.HEARTBEAT:
                if header.worker_id not in self.workers.keys():
                    print("worker not in server")

                    # depends on what i should do with wonky heartbeats
                    self.workers[header.worker_id] = addr
                    self.idle_workers.append(header.worker_id)
                    print(f"added: {header.worker_id}")
                
                self.last_seen[header.worker_id] = time.time()
            
            case MsgType.TASK_RESULT:
                # print(f"Worker #{header.worker_id} answers task #{header.task_id} with {str(payload)}")
                found, received_n = struct.unpack(RESULT_FMT, payload)

                if header.worker_id not in self.workers.keys():
                    print(f"Worker who did not join attempted to answer")
                    return
                
                success = found and received_n == self.expected[header.task_id]

                if success:
                    print(f"COR: Worker #{header.worker_id} answered correctly to task #{header.task_id} on attempt #{header.attempt_num}")
                elif found:
                    print(f"WRO: Worker #{header.worker_id} answered wrong to task #{header.task_id} on attempt #{header.attempt_num}")
                else:
                    print(f"NON: Worker #{header.worker_id} didn't find the answer to task #{header.task_id} on attempt #{header.attempt_num}")

                if header.worker_id not in self.idle_workers:
                    self.idle_workers.append(header.worker_id)
                self.in_flight.pop(header.task_id, None)

                if success:
                    if header.task_id not in self.completed_tasks:
                        self.completed_tasks.add(header.task_id)
                    else:
                        print("Task Already Completed")
                        self.duplicate_result_count += 1

                    self.sock.sendto(Header(MsgType.ACK_RESULT, 
                                        worker_id=header.worker_id,
                                        task_id=header.task_id).pack(),
                                        self.workers[header.worker_id])
                else:
                    self.free_tasks.appendleft(header.task_id)

    def run(self):
        while len(self.completed_tasks) != N_TASKS:

            self.check_dead_workers(time.time())

            try: 
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                data = None
                self.send()
                continue

            self.receive(data, addr)

        print(self.completed_tasks)