#!/usr/bin/env python3
"""
Bidirectional FTP bridge between the Windows host and an OPENSTEP 4.2 box.

The OPENSTEP `ftp` client can both `get` and `put`, so one server covers
both directions:

  * RETR / LIST  -> serve files out of --serve  (source tarball, tables,
                    build instructions)
  * STOR         -> drop files into --dir      (the driver built on OPENSTEP)

    python ftp_bridge.py --serve ./serve --dir ./incoming --port 2121 \
                         --host 0.0.0.0

Binding to 0.0.0.0 matters when the OPENSTEP box lives in a VMware NAT
segment: it reaches the host at the NAT gateway address (for example
192.168.200.2), and a server bound to loopback only would refuse it.

Both PASV (passive) and PORT (active) data connections are supported; old
NeXT ftp clients differ in which one they speak.
"""

import argparse
import os
import socket
import threading


class Session(threading.Thread):
    def __init__(self, conn, addr, upload_root, serve_root, once, stop_event):
        super().__init__(daemon=True)
        self.conn = conn
        self.addr = addr
        self.upload_root = upload_root
        self.serve_root = serve_root
        self.once = once
        self.stop_event = stop_event
        self.data_sock = None
        self.data_listener = None
        self.cwd = "/"

    # ---------- helpers ----------

    def send(self, text):
        self.conn.sendall((text + "\r\n").encode("latin1"))

    def _in_root(self, path, root):
        full = os.path.normpath(os.path.join(root, path.lstrip("/")))
        if not full.startswith(os.path.abspath(root)):
            return None
        return full

    def _resolve_upload(self, path):
        """Resolve a STOR path against the upload root, honouring cwd."""
        if path.startswith("/"):
            return self._in_root(path, self.upload_root)
        full = os.path.normpath(
            os.path.join(self.upload_root, self.cwd.strip("/"), path))
        if not full.startswith(os.path.abspath(self.upload_root)):
            return None
        return full

    def _resolve_serve(self, path):
        """Resolve a RETR/LIST path against the serve root."""
        if not path or path in (".", "/"):
            return os.path.abspath(self.serve_root)
        if path.startswith("/"):
            return self._in_root(path, self.serve_root)
        full = os.path.normpath(os.path.join(self.serve_root, path))
        if not full.startswith(os.path.abspath(self.serve_root)):
            return None
        return full

    def _data_connect(self):
        """Return a connected data socket, or None."""
        if self.data_listener:
            try:
                conn, _ = self.data_listener.accept()
                conn.settimeout(60)
                return conn
            except Exception as exc:
                print("[recv] data accept failed: %s" % exc, flush=True)
            finally:
                try:
                    self.data_listener.close()
                except Exception:
                    pass
                self.data_listener = None
        if self.data_sock:
            sock = self.data_sock
            self.data_sock = None
            sock.settimeout(60)
            return sock
        return None

    # ---------- command loop ----------

    def run(self):
        self.conn.settimeout(120)
        self.send("220 WorkBuddy OPENSTEP build bridge ready")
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
                    target = self._resolve_serve(arg)
                    if target and os.path.isdir(target):
                        rel = os.path.relpath(target, self.serve_root)
                        self.cwd = "/" if rel == "." else "/" + rel.replace("\\", "/")
                        self.send("250 Directory changed")
                    else:
                        self.send("550 No such directory")
                elif cmd == "PASV":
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
                    path = self._resolve_upload(arg)
                    if path is None:
                        self.send("550 Permission denied")
                        continue
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    mode = "ab" if cmd == "APPE" else "wb"
                    self.send("150 Opening data connection for %s" % os.path.basename(path))
                    data = b""
                    sock = self._data_connect()
                    if sock:
                        try:
                            while True:
                                chunk = sock.recv(65536)
                                if not chunk:
                                    break
                                data += chunk
                        except Exception:
                            pass
                        sock.close()
                    with open(path, mode) as fh:
                        fh.write(data)
                    self.send("226 Transfer complete (%d bytes)" % len(data))
                    print("[recv] %s -> %s (%d bytes)" % (arg, path, len(data)), flush=True)
                elif cmd == "RETR":
                    path = self._resolve_serve(arg)
                    if not path or not os.path.isfile(path):
                        self.send("550 No such file")
                        continue
                    self.send("150 Opening data connection for %s" % os.path.basename(path))
                    sock = self._data_connect()
                    size = os.path.getsize(path)
                    sent = 0
                    if sock:
                        try:
                            with open(path, "rb") as fh:
                                while True:
                                    chunk = fh.read(65536)
                                    if not chunk:
                                        break
                                    sock.sendall(chunk)
                                    sent += len(chunk)
                        except Exception as exc:
                            print("[send] %s aborted: %s" % (arg, exc), flush=True)
                        sock.close()
                    self.send("226 Transfer complete (%d bytes)" % sent)
                    print("[send] %s -> %d bytes" % (arg, sent), flush=True)
                elif cmd == "LIST":
                    base = self._resolve_serve(arg if arg not in ("", ".", "/") else self.cwd)
                    self.send("150 Here comes the directory listing")
                    listing = ""
                    if base and os.path.isdir(base):
                        for name in sorted(os.listdir(base)):
                            full = os.path.join(base, name)
                            listing += "%s %10d %s\r\n" % (
                                "d" if os.path.isdir(full) else "-",
                                os.path.getsize(full) if os.path.isfile(full) else 0,
                                name,
                            )
                    sock = self._data_connect()
                    if sock:
                        try:
                            sock.sendall(listing.encode("latin1"))
                        except Exception:
                            pass
                        sock.close()
                    self.send("226 Directory send OK")
                elif cmd == "SIZE":
                    path = self._resolve_serve(arg)
                    if path and os.path.isfile(path):
                        self.send("213 %d" % os.path.getsize(path))
                    else:
                        self.send("550 No such file")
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
    ap.add_argument("--dir", default="incoming", help="upload destination")
    ap.add_argument("--serve", default="serve", help="download source root")
    ap.add_argument("--port", type=int, default=2121)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--once", action="store_true",
                    help="exit after the first client finishes")
    args = ap.parse_args()

    os.makedirs(args.dir, exist_ok=True)
    os.makedirs(args.serve, exist_ok=True)
    upload_root = os.path.abspath(args.dir)
    serve_root = os.path.abspath(args.serve)
    stop = threading.Event()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((args.host, args.port))
    srv.listen(4)
    print("[bridge] serve %s  <-  upload %s" % (serve_root, upload_root), flush=True)
    print("[bridge] listening on %s:%d" % (args.host, args.port), flush=True)

    while not stop.is_set():
        srv.settimeout(1.0)
        try:
            conn, addr = srv.accept()
        except socket.timeout:
            continue
        print("[bridge] client %s:%d" % addr, flush=True)
        Session(conn, addr, upload_root, serve_root, args.once, stop).start()

    srv.close()


if __name__ == "__main__":
    main()
