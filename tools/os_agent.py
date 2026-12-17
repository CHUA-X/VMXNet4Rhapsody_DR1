#!/usr/bin/env python3
"""
Host side of the NeXT/OPENSTEP/Rhapsody command agent.

    python os_agent.py deploy                 # upload + compile + start agent.c
    python os_agent.py sh "ls -l /tmp"        # run a shell command
    python os_agent.py put local remote       # push a file
    python os_agent.py get remote local       # pull a file

Targets (default = the OPENSTEP 4.2 build box):

    python os_agent.py --target dr2 deploy
    python os_agent.py --target dr2 sh "ls -l /tmp"
    python os_agent.py --target dr2 put local /tmp/remote
    python os_agent.py --target dr2 get /tmp/remote local

Deploy goes over a telnet session once (a here-doc, then cc, then the
agent is started in the background). After that everything talks straight
to the guest's TCP port 9999, which avoids the telnetd's dead-shell and
slow-output problems entirely.
"""

import argparse
import os
import re
import socket
import sys
import time

import telnet_cli

# (guest ip, agent port, telnet host, telnet port, telnet user)
TARGETS = {
    "openstep": ("192.168.200.168", 9999, "127.0.0.1", 6767, "me"),
    "dr2": ("192.168.200.211", 9999, "192.168.200.211", 23, "root"),
}
GUEST = TARGETS["openstep"][0]
PORT = TARGETS["openstep"][1]


# ---------- agent protocol ----------

def connect(host=GUEST, port=PORT, timeout=15):
    s = socket.create_connection((host, port), timeout=timeout)
    s.settimeout(timeout)
    return s


def _read_line(s):
    buf = b""
    while not buf.endswith(b"\n"):
        chunk = s.recv(1)
        if not chunk:
            raise ConnectionError("agent closed connection")
        buf += chunk
    return buf.decode("latin1").rstrip("\r\n")


def _read_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(min(65536, n - len(buf)))
        if not chunk:
            raise ConnectionError("agent closed connection")
        buf += chunk
    return buf


def recv_reply(s):
    """Read one 'S <len>' / 'E <msg>' header and the payload if any."""
    hdr = _read_line(s)
    if hdr.startswith("E "):
        raise RuntimeError("agent error: %s" % hdr[2:])
    if not hdr.startswith("S "):
        raise RuntimeError("unexpected reply: %r" % hdr)
    n = int(hdr[2:])
    return _read_exact(s, n) if n > 0 else b""


def sh(cmd, host=GUEST, port=PORT, timeout=300):
    s = connect(host, port, timeout=timeout)
    try:
        s.sendall(("SH %s\n" % cmd).encode("latin1"))
        return recv_reply(s)
    finally:
        s.close()


def get(remote, local, host=GUEST, port=PORT):
    s = connect(host, port, timeout=120)
    try:
        s.sendall(("GET %s\n" % remote).encode("latin1"))
        data = recv_reply(s)
    finally:
        s.close()
    with open(local, "wb") as fh:
        fh.write(data)
    return len(data)


def put(local, remote, host=GUEST, port=PORT):
    with open(local, "rb") as fh:
        data = fh.read()
    s = connect(host, port, timeout=120)
    try:
        s.sendall(("PUT %s %d\n" % (remote, len(data))).encode("latin1"))
        s.sendall(data)
        recv_reply(s)
    finally:
        s.close()
    return len(data)


# ---------- deployment over telnet ----------

def open_live_session(telnet_host="127.0.0.1", telnet_port=6767, user="me",
                      tries=25, verbose=True):
    """Return a telnet session whose shell actually answers.

    The OPENSTEP box hands out dead shells on roughly half of its
    connections (echoes input, never runs it), so a probe separates the
    live ones from the dead ones quickly.
    """
    for i in range(tries):
        try:
            tn = telnet_cli.Telnet(telnet_host, telnet_port, timeout=90)
            tn.expect(r"login:", timeout=60)
        except Exception as exc:
            if verbose:
                print("[session] attempt %d: no banner (%s)" % (i + 1, exc),
                      flush=True)
            time.sleep(2)
            continue
        tn.text = ""
        tn.send_line(user)
        time.sleep(2.5)
        tn.pump(3.0)
        if "assword" in tn.text:
            tn.text = ""
            tn.send_line("")
            time.sleep(2.0)
            tn.pump(3.0)
        tn.text = ""
        tn.raw = b""
        tn.local_echo = False
        # The echo of our input line ("WBP""OBE") differs from what the
        # shell prints when it really runs ("WBPOBE").
        tn.sock.sendall(b'echo WBPOB""E\n')
        time.sleep(5.0)
        tn.pump(1.5)
        if b"WBPOBE" in tn.raw:
            tn.text = ""
            tn.raw = b""
            if verbose:
                print("[session] live shell on attempt %d" % (i + 1), flush=True)
            return tn
        if verbose:
            print("[session] attempt %d: dead shell, reconnecting" % (i + 1),
                  flush=True)
        tn.close()
        time.sleep(1.5)
    return None


def deploy(agent_path="agent.c", guest=None, port=9999,
           telnet_host="127.0.0.1", telnet_port=6767, user="me"):
    guest = guest or GUEST
    with open(agent_path, "r", encoding="utf-8") as fh:
        src = fh.read()

    lines = src.splitlines()
    tn = open_live_session(telnet_host, telnet_port, user)
    if tn is None:
        print("[deploy] could not get a live shell")
        return False
    try:
        tn.raw = b""
        # Unquoted delimiter: the NeXT csh does not terminate << 'EOF'.
        tn.sock.sendall(b"cat > /tmp/agent.c << EOF\n")
        time.sleep(0.5)
        for ln in lines:
            tn.sock.sendall(ln.encode("latin1") + b"\n")
            time.sleep(0.05)
        tn.sock.sendall(b"EOF\n")
        time.sleep(2.0)
        tn.sock.sendall(b"wc -l /tmp/agent.c\n")
        time.sleep(6.0)
        tn.pump(1.0)
        print("[deploy] wrote agent.c: %r" % tn.text[-200:])
        tn.text = ""

        tn.sock.sendall(
            b"cc -O -o /tmp/agent /tmp/agent.c >& /tmp/agent.build\n"
            b"echo CC_STATUS_$status\n")
        deadline = time.time() + 120
        while time.time() < deadline:
            tn.pump(1.0)
            if re.search(r"CC_STATUS_\d", tn.text):
                break
        print("[deploy] compile tail: %r" % tn.text[-400:])
        tn.text = ""

        tn.sock.sendall(b"nohup /tmp/agent 9999 >& /tmp/agent.log &\n")
        time.sleep(3)
        tn.sock.sendall(b"echo LAUNCH_$status\n")
        deadline = time.time() + 60
        while time.time() < deadline:
            tn.pump(1.0)
            if re.search(r"LAUNCH_\d", tn.text):
                break
        print("[deploy] launch tail: %r" % tn.text[-300:])
    finally:
        tn.close()

    time.sleep(2)
    try:
        out = sh("echo AGENT-ALIVE; uname; id 2>&1 | head -1",
                 host=guest, port=port)
        print("[deploy] agent says: %r" % out[:300])
        return True
    except Exception as exc:
        print("[deploy] agent not reachable: %s" % exc)
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["deploy", "sh", "put", "get"])
    ap.add_argument("args", nargs="*")
    ap.add_argument("--target", choices=sorted(TARGETS), default="openstep")
    ap.add_argument("--guest")
    ap.add_argument("--port", type=int)
    ap.add_argument("--telnet-host")
    ap.add_argument("--telnet-port", type=int)
    ap.add_argument("--user")
    ap.add_argument("--timeout", type=float, default=120.0)
    a = ap.parse_args()

    preset = TARGETS[a.target]
    guest = a.guest or preset[0]
    port = a.port or preset[1]
    th = a.telnet_host or preset[2]
    tp = a.telnet_port or preset[3]
    user = a.user or preset[4]

    if a.mode == "deploy":
        ok = deploy(guest=guest, port=port, telnet_host=th,
                    telnet_port=tp, user=user)
        sys.exit(0 if ok else 1)
    if a.mode == "sh":
        out = sh(" ".join(a.args), host=guest, port=port, timeout=a.timeout)
        sys.stdout.write(out.decode("latin1", "replace"))
    elif a.mode == "put":
        n = put(a.args[0], a.args[1], host=guest, port=port)
        print("uploaded %d bytes to %s" % (n, a.args[1]))
    elif a.mode == "get":
        n = get(a.args[0], a.args[1], host=guest, port=port)
        print("saved %d bytes to %s" % (n, a.args[1]))


if __name__ == "__main__":
    main()
