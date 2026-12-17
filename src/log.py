import time

_f = None
_role = "?"

def init_log(role, folder="./logs"):
    global _f, _role
    _role = role
    _f = open(f"{folder}/{role}.log", "w", buffering=1)   # line-buffered

def log(msg):
    line = f"{time.time():.6f} {_role} {msg}"
    print(line, flush=True) if _f is None else _f.write(line + "\n")

def log_pkt(direction, h, size, peer):
    log(f"{direction} {h.msg_type.name} task={h.task_id} worker={h.worker_id} "
        f"att={h.attempt_num} frag={h.frag_index}/{h.frag_count} len={size} peer={peer}")