import threading
import socket
from header import Header, MsgType
from server import Server
from worker import worker

SERVER_ADDR = ("127.0.0.1", 9000)

def main():
    server = Server(SERVER_ADDR)

    for i in range(1,11):
        t = threading.Thread(target=worker, args=(i,), daemon=True)
        t.start()

    server.main()

if __name__ == "__main__":
    main()