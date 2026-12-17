#!/usr/bin/env python3
"""
Logging TCP proxy: capture exactly what a working telnet client negotiates.

    python telnet_proxy.py --listen 6768 --target 6767 --log proxy.log

Point the client at 6768 instead of 6767 and the full byte stream of both
directions is written to the log, with the IAC sequences decoded.
"""

import argparse
import socket
import threading
import time

IAC = 255
SE = 240
SB = 250
WILL = 251
WONT = 252
DO = 253
DONT = 254

NAMES = {WILL: "WILL", WONT: "WONT", DO: "DO", DONT: "DONT", SB: "SB", SE: "SE"}
OPTNAMES = {1: "ECHO", 3: "SGA", 5: "STATUS", 6: "TIMING-MARK", 18: "TTYPE-OLD",
            24: "TTYPE", 31: "NAWS", 32: "LINEMODE?", 33: "XDISPLOC?", 34: "LINEMODE",
            35: "ENV?", 36: "AUTH?", 39: "ENV", 0: "BINARY"}


def decode_iac(data):
    """Render the IAC sequences inside a chunk in a readable way."""
    out = []
    i = 0
    n = len(data)
    while i < n:
        b = data[i]
        if b != IAC:
            out.append(chr(b) if 32 <= b < 127 else "\\x%02x" % b)
            i += 1
            continue
        i += 1
        if i >= n:
            break
        cmd = data[i]
        i += 1
        if cmd == IAC:
            out.append("<IAC>")
            continue
        if cmd in (DO, DONT, WILL, WONT):
            if i < n:
                opt = data[i]
                i += 1
                out.append("<%s %s>" % (NAMES[cmd], OPTNAMES.get(opt, str(opt))))
            continue
        if cmd == SB:
            j = i
            while j + 1 < n and not (data[j] == IAC and data[j + 1] == SE):
                j += 1
            payload = data[i:j]
            i = j + 2
            opt = payload[0] if payload else -1
            label = OPTNAMES.get(opt, str(opt))
            if opt == 24 and len(payload) > 1:
                out.append("<SB %s %s %r>" % (label, "SEND" if payload[1] == 1 else "IS",
                                             payload[2:]))
            else:
                out.append("<SB %s %r>" % (label, payload[1:]))
            continue
        out.append("<%d>" % cmd)
    return "".join(out)


def pump(src, dst, tag, log):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            log.write("%s %s\n" % (tag, decode_iac(data)))
            log.write("%s raw: %r\n" % (tag, data))
            log.flush()
            dst.sendall(data)
    except Exception as exc:
        log.write("%s closed: %s\n" % (tag, exc))
        log.flush()
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listen", type=int, default=6768)
    ap.add_argument("--target", type=int, default=6767)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--log", default="proxy.log")
    args = ap.parse_args()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.listen))
    srv.listen(4)
    print("proxy %s:%d -> %s:%d" % (args.host, args.listen, args.host, args.target),
          flush=True)

    with open(args.log, "a", buffering=1) as log:
        while True:
            conn, addr = srv.accept()
            up = socket.create_connection((args.host, args.target))
            log.write("\n=== session %s ===\n" % time.strftime("%H:%M:%S"))
            log.flush()
            t1 = threading.Thread(target=pump, args=(conn, up, "C->S", log), daemon=True)
            t2 = threading.Thread(target=pump, args=(up, conn, "S->C", log), daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
            conn.close()
            up.close()


if __name__ == "__main__":
    main()
