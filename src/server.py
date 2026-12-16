import socket
import random
from header import Header, MsgType

class Server:
    def __init__(self, addr):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(addr)
        self.sock.settimeout(0.1)
        self.workers = dict() # has the ip addresses + ports
        self.idle_workers = list()
        self.free_tasks = list() # generate the tasks

    def send(self):

        if len(self.idle_workers) == 0:
            print("all workers are busy")
            return
        if len(self.free_tasks) == 0:
            print("no currently free tasks")
            return

        worker_id = self.idle_workers[0]
        self.idle_workers = self.idle_workers[1:]

        task = self.free_tasks[0]
        self.free_tasks = self.free_tasks[1:]

        self.sock.sendto(Header(MsgType.TASK_DISPATCH, 
                        worker_id=worker_id,
                        task_id=task.id).pack(),
                        self.workers[worker_id])

        print(f"J*bless workers: {self.idle_workers}")

    def receive(self, data, addr):
        try:
            header, payload = Header.unpack(data)
        except ValueError as e:
            print(f"Unpacking Packet Error: {e}")
            return
        
        match header.msg_type:
            case MsgType.WORKER_JOIN:
                if header.worker_id in self.workers.keys():
                    print("worker already joined")
                else:
                    self.workers[header.worker_id] = addr
                    self.idle_workers.append(header.worker_id)

                    print(f"added: {header.worker_id}")
            
            case MsgType.TASK_RESULT:
                print(f"Worker #{header.worker_id} answers task #{header.task_id} with {str(payload)}")

    def run(self):
        while True:
            try: 
                data, addr = self.sock.recvfrom(65535)
            except socket.timeout:
                data = None
                self.send()
                continue

            self.receive(data, addr)