import time
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(BASE_DIR, "..")

_f = None
_role = "?"

def init_log(role, folder=None):
    global _f, _role
    _role = role
    folder = os.path.join(folder or os.environ.get("RJDAP_OUT", ROOT), "logs")
    os.makedirs(folder, exist_ok=True)
    _f = open(os.path.join(folder, f"{role}.log"), "w", buffering=1)

def log(msg):
    line = f"{time.time():.6f} {_role} {msg}"
    print(line, flush=True) if _f is None else _f.write(line + "\n")

def log_pkt(direction, h, size, peer):
    log(f"{direction} {h.msg_type.name} task={h.task_id} worker={h.worker_id} "
        f"att={h.attempt_num} frag={h.frag_index}/{h.frag_count} len={size} peer={peer}")