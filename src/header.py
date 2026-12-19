from enum import IntEnum
from dataclasses import dataclass
import struct 
import zlib
from config import DIGEST_SIZE, MAX_PAYLOAD
from log import log_pkt

class MsgType(IntEnum):
    WORKER_JOIN = 1
    HEARTBEAT = 2
    TASK_DISPATCH = 3
    TASK_RESULT = 4
    ACK_RESULT = 5

PROTOCOL_NAME = "RJDAP"
MAGIC = zlib.crc32(PROTOCOL_NAME.encode()) & 0xFFFF # protocol name hash
VERSION = 1

HEADER_FMT = "!HBBHBBBBH"
# magic, version, msg_type, task_id, worker_id, attempt_num, frag_index, frag_count, payload_len

HEARTBEAT_FMT = "!II"
# total idle time, total compute time :+1:

TASK_FMT = f"!{DIGEST_SIZE}sII"
RESULT_FMT = "!?I"

HEADER_SIZE = struct.calcsize(HEADER_FMT)
CHECKSUM_SIZE = 4
FRAG_SIZE = MAX_PAYLOAD - HEADER_SIZE - CHECKSUM_SIZE

@dataclass
class Header:
    msg_type: MsgType
    task_id: int = 0
    worker_id: int = 0
    attempt_num: int = 0
    frag_index: int = 0
    frag_count: int = 0
    payload_len: int = 0
    # payload_checksum is calculated during packing and unpacking

    def pack(self, payload: bytes = b"") -> bytes:
        self.payload_len = len(payload)
        body = struct.pack(HEADER_FMT, MAGIC, VERSION, self.msg_type, self.task_id,
                           self.worker_id, self.attempt_num, 
                           self.frag_index, self.frag_count, self.payload_len)
        checksum = struct.pack("!I", zlib.crc32(body + payload))
        return body + checksum + payload

    @classmethod
    def unpack(cls, data: bytes) -> tuple["Header", bytes]:
        if len(data) < HEADER_SIZE + 4:
            raise ValueError("too short")
        
        body, (crc,) = data[:HEADER_SIZE], struct.unpack("!I", data[HEADER_SIZE:HEADER_SIZE+4])
        payload = data[HEADER_SIZE + 4:]
        mg, vr, mt, ti, wi, an, fi, fc, pl = struct.unpack(HEADER_FMT, body)

        if mg != MAGIC:
            raise ValueError("bad magic")
        if vr != VERSION:
            raise ValueError("bad version")
        if len(payload) != pl:
            raise ValueError("bad payload length")
        if zlib.crc32(body + payload) != crc:
            raise ValueError("bad checksum")
        
        return cls(MsgType(mt), ti, wi, an, fi, fc, pl), payload

def send_fragmented(sock, addr, msg_type, payload, **fields):
    chunks = [payload[i:i+FRAG_SIZE] for i in range(0, max(len(payload), 1), FRAG_SIZE)]
    for i, c in enumerate(chunks):
        h = Header(msg_type, frag_index=i, frag_count=len(chunks), **fields)
        pkt = h.pack(c)
        log_pkt("TX", h, len(pkt), addr)
        sock.sendto(pkt, addr)

class Reassembler:
    def __init__(self):
        self.frags = {}

    def add(self, header: Header, payload):
        if header.frag_count <= 1:
            return payload
        key = (header.task_id, header.attempt_num)
        buf = self.frags.setdefault(key, {})
        buf[header.frag_index] = payload
        if len(buf) == header.frag_count:
            del self.frags[key]
            return b"".join(buf[i] for i in range(header.frag_count))
        return None