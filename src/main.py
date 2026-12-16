import multiprocessing as mp
from header import Header, MsgType
from server import Server
from worker import Worker
from config import SERVER_ADDR, N_WORKERS

def run_worker(i):
    worker = Worker(i)
    worker.run()

def main():
    server = Server(SERVER_ADDR)
    
    workers = [mp.Process(target=run_worker, args=(i,), daemon=True)
            for i in range(1, N_WORKERS+1)]
    
    for w in workers:
        w.start()
    
    server.run()

if __name__ == "__main__":
    main()