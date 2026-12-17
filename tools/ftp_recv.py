#!/usr/bin/env python3
"""
Minimal FTP server used to receive the driver built on an OPENSTEP 4.2 box.

The OPENSTEP `ftp` client pushes Pro1000.config/Pro1000_reloc (plus the
two tables) back to the Windows host, so the result never has to travel
through floppy images by hand.

    python ftp_recv.py --dir ./incoming --port 2121

Supports PASV (passive, the default) and PORT (active). Anonymous login
is accepted; the server is bound to the loopback/private interface you
choose, so keep it behind the firewall or stop it as soon as the files
have arrived.

    python ftp_recv.py --dir ./incoming --port 2121 --once
"""

import argparse
import os
import socket
import threading


class Session(threading.Thread):
    def __init__(self, conn, addr, root, once, stop_event):
        super().__init__(daemon=True)
        self.conn = conn
        self.addr = addr
        self.root = root
        self.once = once
        self.stop_event = stop_event
        self.data_sock = None
        self.data_listener = None
        self.cwd = "/"

    # ---------- helpers ----------

    def send(self, text):
        self.conn.sendall((text + "\r\n").encode("latin1"))

    def resolve(self, path):
        if path.startswith("/"):
            full = os.path.normpath(os.path.join(self.root, path.lstrip("/")))
        else:
            # cwd is stored as "/sub/dir"; strip the leading slash so
            # os.path.join does not discard the root.
            full = os.path.normpath(
                os.path.join(self.root, self.cwd.strip("/"), path))
        if not full.startswith(os.path.abspath(self.root)):
            return None
        return full

    # ---------- command loop ----------

    def run(self):
        self.conn.settimeout(120)
        self.send("220 WorkBuddy OPENSTEP build receiver ready")
        try:
            while True:
                line = self.conn.recv(4096).decode("latin1", "replace").strip()
                if not line:
                    continue
                cmd, _, arg = line.partition(" ")
                cmd = cmd.upper()
                arg = arg.strip()

                if cmd == "USER":
                    self.send("331 Password required")
                elif cmd == "PASS":
                    self.send("230 Login successful")
                elif cmd == "SYST":
                    self.send("215 UNIX Type: L8")
                elif cmd == "TYPE":
                    self.send("200 Type set to %s" % arg)
                elif cmd == "PWD" or cmd == "XPWD":
                    self.send('257 "%s"' % self.cwd)
                elif cmd == "CWD":
                    target = self.resolve(arg)
                    if target and os.path.isdir(target):
                        self.cwd = "/" + os.path.relpath(target, self.root).replace("\\", "/")
                        self.send("250 Directory changed")
                    else:
                        self.send("550 No such directory")
                elif cmd == "PASV":
                    # Passive mode: we listen, the client connects to us.
                    if self.data_listener:
                        try:
                            self.data_listener.close()
                        except Exception:
                            pass
                    self.data_listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    self.data_listener.bind(("0.0.0.0", 0))
                    self.data_listener.listen(1)
                    self.data_listener.settimeout(30)
                    port = self.data_listener.getsockname()[1]
                    self.send("227 Entering Passive Mode (127,0,0,1,%d,%d)"
                              % (port // 256, port % 256))
                elif cmd == "PORT":
                    try:
                        nums = [int(x) for x in arg.split(",")]
                        host = ".".join(str(n) for n in nums[:4])
                        port = nums[4] * 256 + nums[5]
                        self.data_sock = socket.create_connection((host, port), timeout=30)
                        self.send("200 PORT command successful")
                    except Exception as exc:
                        self.data_sock = None
                        self.send("501 Illegal PORT: %s" % exc)
                elif cmd == "STOR" or cmd == "APPE":
                    path = self.resolve(arg)
                    if path is None:
                        self.send("550 Permission denied")
                        continue
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    mode = "ab" if cmd == "APPE" else "wb"
                    self.send("150 Opening data connection for %s" % os.path.basename(path))
                    data = b""
                    if self.data_listener:
                        try:
                            conn, _ = self.data_listener.accept()
                            conn.settimeout(60)
                            while True:
                                chunk = conn.recv(65536)
                                if not chunk:
                                    break
                                data += chunk
                            conn.close()
                        except Exception as exc:
                            print("[recv] data read failed: %s" % exc, flush=True)
                        finally:
                            self.data_listener.close()
                            self.data_listener = None
                    elif self.data_sock:
                        self.data_sock.settimeout(60)
                        try:
                            while True:
                                chunk = self.data_sock.recv(65536)
                                if not chunk:
                                    break
                                data += chunk
                        except Exception:
                            pass
                        self.data_sock.close()
                        self.data_sock = None
                    with open(path, mode) as fh:
                        fh.write(data)
                    self.send("226 Transfer complete (%d bytes)" % len(data))
                    print("[recv] %s -> %s (%d bytes)" % (arg, path, len(data)), flush=True)
                elif cmd == "LIST":
                    self.send("150 Here comes the directory listing")
                    listing = ""
                    base = self.resolve(arg if arg not in ("", ".") else self.cwd) or self.root
                    if os.path.isdir(base):
                        for name in sorted(os.listdir(base)):
                            full = os.path.join(base, name)
                            listing += "%s %10d %s\r\n" % (
                                "d" if os.path.isdir(full) else "-",
                                os.path.getsize(full) if os.path.isfile(full) else 0,
                                name,
                            )
                    self.send("226 Directory send OK")
                    if self.data_sock:
                        self.data_sock.sendall(listing.encode("latin1"))
                        self.data_sock.close()
                        self.data_sock = None
                elif cmd == "NOOP":
                    self.send("200 NOOP ok")
                elif cmd == "QUIT":
                    self.send("221 Goodbye")
                    break
                else:
                    self.send("502 Command not implemented")
        except Exception as exc:
            print("[recv] session ended: %s" % exc, flush=True)
        finally:
            try:
                self.conn.close()
            except Exception:
                pass
            if self.once:
                self.stop_event.set()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="incoming")
    ap.add_argument("--port", type=int, default=2121)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--once", action="store_true",
                    help="exit after the first client finishes")
    args = ap.parse_args()

    os.makedirs(args.dir, exist_ok=True)
    root = os.path.abspath(args.dir)
    stop = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.port))
    srv.listen(4)
    print("FTP receiver on %s:%d -> %s" % (args.host, args.port, root), flush=True)

    while not stop.is_set():
        srv.settimeout(1.0)
        try:
            conn, addr = srv.accept()
        except socket.timeout:
            continue
        print("[recv] client %s:%d" % addr, flush=True)
        Session(conn, addr, root, args.once, stop).start()

    srv.close()


if __name__ == "__main__":
    main()
