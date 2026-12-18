import multiprocessing as mp
import argparse, os
import threading
from server import Server
from worker import Worker
from config import SERVER_ADDR, N_WORKERS

p = argparse.ArgumentParser()
p.add_argument("--out", default=None)
p.add_argument("--seed", type=int, default=None)
p.add_argument("--scenario", default="baseline")
args = p.parse_args()

if args.out:
    os.environ["RJDAP_OUT"] = os.path.abspath(args.out)
if args.seed is not None:
    os.environ["RJDAP_SEED"] = str(args.seed)

def run_worker(i):
    worker = Worker(i)
    worker.run()

def main():
    server = Server(SERVER_ADDR)
    workers = [mp.Process(target=run_worker, args=(i,), daemon=True)
            for i in range(1, N_WORKERS+1)]
    for w in workers:
        w.start()

    if args.scenario == "crash":
        threading.Timer(0.2, workers[0].kill).start()
    
    server.run()

    for w in workers:
        w.terminate()

if __name__ == "__main__":
    main()