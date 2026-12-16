import socket, time
import random
import threading
import struct
from header import MsgType, Header, Reassembler, send_fragmented, TASK_FMT, RESULT_FMT
import hashlib
from config import SERVER_ADDR, DIGEST_SIZE, HB_INTERVAL, SEED

class Worker():

    def __init__(self, worker_id):
        
        self.id = worker_id
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.reasm = Reassembler()
        self.rng = random.Random(SEED + worker_id)
        
        self.sock.bind(("127.0.0.1", 9100 + worker_id))
        self.sock.settimeout(1)
        # worker join
        self.sock.sendto(Header(MsgType.WORKER_JOIN, worker_id=worker_id).pack(),SERVER_ADDR)
        
        self.stop = threading.Event()
        threading.Thread(target=self._hb_loop, daemon=True).start()

    def _hb_loop(self):
        while not self.stop.is_set():
            self.sock.sendto(Header(MsgType.HEARTBEAT, worker_id=self.id).pack(), SERVER_ADDR)
            self.stop.wait(HB_INTERVAL)

    def run_task(self, target, start, end):
        if self.rng.randint(0,3) == 0: # 25% chance of being lazy lol
            return False, 0
        for n in range(start, end):
            if hashlib.shake_256(n.to_bytes(8, "big")).digest(DIGEST_SIZE) == target:
                return True, n
        return False, 0

    def run(self):
        while True:
            try: 
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                data = None
                continue

            try:
                header, payload = Header.unpack(data)
            except ValueError as e:
                print(f"Unpacking Packet Error: {e}")
                continue
    
            payload = self.reasm.add(header, payload)
    
            if payload is None:
                print("Not all packets recieved.")
                continue

            match header.msg_type:
                case MsgType.TASK_DISPATCH:
                    target, start, end = struct.unpack(TASK_FMT, payload)
                    found, n = self.run_task(target,start,end)
                    send_fragmented(self.sock,
                                    SERVER_ADDR,
                                    MsgType.TASK_RESULT,
                                    struct.pack(RESULT_FMT, found, n),
                                    worker_id=header.worker_id,
                                    task_id=header.task_id,
                                    attempt_num=header.attempt_num)

            
            