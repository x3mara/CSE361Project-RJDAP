import multiprocessing as mp
import argparse, os
import threading

p = argparse.ArgumentParser()
p.add_argument("--out", default=None)
p.add_argument("--seed", type=int, default=None)
p.add_argument("--scenario", default="baseline")
p.add_argument("--run", type=int, default=0)
p.add_argument("--netem", default="none")
p.add_argument("--digest-size", type=int, default=None) # above 488 forces fragmentation
args = p.parse_args()

if args.out:
    os.environ["RJDAP_OUT"] = os.path.abspath(args.out)
if args.seed is not None:
    os.environ["RJDAP_SEED"] = str(args.seed)
if args.digest_size is not None:
    os.environ["RJDAP_DIGEST_SIZE"] = str(args.digest_size)

from server import Server, Crash
from worker import Worker
from config import SERVER_ADDR, N_WORKERS

def run_worker(i):
    worker = Worker(i)
    worker.run()

def main():

    workers = [mp.Process(target=run_worker, args=(i,), daemon=True)
                for i in range(1, N_WORKERS+1)]

    crashes = dict()
    if args.scenario == "crash":
        crashes[1] = Crash(250, workers[0].kill)

    server = Server(SERVER_ADDR, crashes, args.scenario, args.run, args.netem)
    
    for w in workers:
        w.start()
    
    server.run()

    for w in workers:
        w.terminate()

if __name__ == "__main__":
    main()