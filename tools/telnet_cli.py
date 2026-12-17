#!/usr/bin/env python3
"""
Minimal but complete-enough telnet client for driving the OPENSTEP 4.2 box
from the Windows host.

Windows 11 has no telnet.exe and Python 3.13 dropped telnetlib, so this
implements the parts of RFC 854 that the NeXT telnetd insists on:

  * full IAC state machine (DO / DONT / WILL / WONT / SB subnegotiation)
  * TTYPE exchange: the server asks with SB TTYPE SEND and expects
    SB TTYPE IS "<type>" back. Refusing TTYPE leaves the NeXT telnetd
    with a half-negotiated session and the shell never reads a command.
  * NAWS window size, SGA, STATUS accepted; everything else refused
  * password prompts answered from a queue
  * every command is closed by an `echo <token>` sentinel, so the caller
    can tell exactly where a command's output stops

Passwords come from the environment (TELNET_PASS / TELNET_ROOT_PASS) so
they do not have to sit on the command line.

    TELNET_PASS=xxx TELNET_ROOT_PASS=yyy \
      python telnet_cli.py --cmd "uname -a" --cmd "ls -l /"

    python telnet_cli.py --probe          # banner only, no credentials
"""

import argparse
import os
import re
import socket
import sys
import time

IAC = 255
SE = 240
SB = 250
WILL = 251
WONT = 252
DO = 253
DONT = 254

OPT_ECHO = 1
OPT_SGA = 3
OPT_STATUS = 5
OPT_TTYPE = 24
OPT_NAWS = 31
OPT_LINEMODE = 34
OPT_ENV = 39


class Telnet:
    def __init__(self, host, port, timeout=60.0, local_echo=False,
                 term="vt100", width=80, height=24):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(0.3)
        self.host = host
        self.port = port
        self.timeout = timeout
        self.local_echo = local_echo
        self.term = term
        self.width = width
        self.height = height
        self.text = ""          # decoded, IAC-free output
        self.raw = b""
        self._iac_state = 0
        self._iac_cmd = 0
        self._sb = b""
        self._sb_ttype_pending = False

    # ---------- protocol ----------

    def _send_iac(self, *payload):
        self.sock.sendall(bytes([IAC]) + bytes(payload))

    def _negotiate(self, cmd, opt):
        """Answer one DO/DONT/WILL/WONT.

        Refusing TTYPE is what actually reaches the banner on this
        NeXT telnetd: answering WILL makes it wait for a subnegotiation
        reply that it then ignores.
        """
        if cmd == DO:
            if opt == OPT_TTYPE:
                # The NeXT telnetd sets TERM from whatever type string it
                # receives, and it does not care that we refused the
                # option: refusing alone leaves TERM unset, csh then
                # complains "incomplete termcap entry.  Editing disabled."
                # and stops reading the terminal. So refuse the option
                # and push the type out anyway, right away.
                self._send_iac(WONT, OPT_TTYPE)
                self._send_type()
            elif opt == OPT_NAWS:
                self._send_iac(WILL, OPT_NAWS)
                self._send_iac(SB, OPT_NAWS,
                               self.width >> 8, self.width & 0xFF,
                               self.height >> 8, self.height & 0xFF, SE)
            else:
                self._send_iac(WONT, opt)
        elif cmd == DONT:
            self._send_iac(WONT, opt)
        elif cmd == WILL:
            if opt in (OPT_SGA, OPT_ECHO, OPT_STATUS):
                self._send_iac(DO, opt)
            else:
                self._send_iac(DONT, opt)
        elif cmd == WONT:
            self._send_iac(DONT, opt)

    def _feed(self, data):
        out = bytearray()
        for b in data:
            if self._iac_state == 0:
                if b == IAC:
                    self._iac_state = 1
                else:
                    out.append(b)
            elif self._iac_state == 1:
                if b == IAC:
                    out.append(IAC)
                    self._iac_state = 0
                else:
                    self._iac_cmd = b
                    self._iac_state = 2
            elif self._iac_state == 2:
                if self._iac_cmd in (DO, DONT, WILL, WONT):
                    self._negotiate(self._iac_cmd, b)
                    self._iac_state = 0
                elif self._iac_cmd == SB:
                    self._sb = bytearray([b])
                    self._iac_state = 3
                elif self._iac_cmd == SE:
                    self._iac_state = 0
                else:
                    self._iac_state = 0
            elif self._iac_state == 3:
                if b == IAC:
                    self._iac_state = 4
                else:
                    self._sb.append(b)
            elif self._iac_state == 4:
                if b == SE:
                    self._handle_sb(bytes(self._sb))
                    self._sb = bytearray()
                    self._iac_state = 0
                else:
                    self._sb.append(IAC)
                    self._sb.append(b)
                    self._iac_state = 3
        return bytes(out)

    def _send_type(self):
        name = self.term.encode("latin1")
        self._send_iac(SB, OPT_TTYPE, 0, *name, SE)

    def _handle_sb(self, payload):
        # Deliberately empty: the terminal type is pushed out once, right
        # after the DO TTYPE is refused (see _negotiate). Answering the
        # server's later SB TTYPE SEND a second time makes it abort the
        # negotiation, and csh then starts with an unknown TERM, prints
        # "incomplete termcap entry.  Editing disabled." and stops
        # reading the terminal altogether.
        return

    # ---------- io ----------

    def send(self, data):
        if isinstance(data, str):
            data = data.encode("latin1")
        self.sock.sendall(data)
        if self.local_echo:
            self.text += data.decode("latin1")

    def send_line(self, line=""):
        self.send(line + "\r\n")

    def pump(self, duration=0.5):
        """Read whatever is available for up to `duration` seconds."""
        end = time.time() + duration
        while time.time() < end:
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            self.raw += chunk
            self.text += self._feed(chunk).decode("latin1", "replace")
        return self.text

    def expect(self, pattern, timeout=30.0, consume=True):
        rx = re.compile(pattern)
        end = time.time() + timeout
        while True:
            m = rx.search(self.text)
            if m:
                if consume:
                    self.text = self.text[m.end():]
                return m
            if time.time() > end:
                raise TimeoutError("timeout waiting for %r\n--- tail ---\n%s"
                                   % (pattern, self.text[-800:]))
            self.pump(0.3)

    def drain(self, seconds=1.0):
        self.pump(seconds)
        out = self.text
        self.text = ""
        return out

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def run_commands(tn, commands, timeout=300.0, settle=30.0, gap=12.0):
    """Send every command, then slice the transcript apart.

    This box delivers output very late - sometimes a whole minute after
    the command was typed - so waiting per command and throwing away the
    rest loses the output. The server echoes what we type, so the
    transcript can be cut along the command lines instead.

    Commands are spaced out too: the shell drops input that arrives
    before it has finished setting the terminal up.

    Returns (results, ok) where ok is False when the shell never
    answered - this box hands out dead shells often enough that the
    caller has to be able to ask for another try.
    """
    tokens = ["__WB_%d_%d__" % (int(time.time() * 1000), i)
              for i in range(len(commands))]
    tn.local_echo = False
    for cmd, token in zip(commands, tokens):
        tn.send_line(cmd)
        tn.send_line("echo %s" % token)
        tn.pump(gap)

    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(t in tn.text for t in tokens):
            break
        tn.pump(1.0)
    tn.pump(settle)

    ok = all(t in tn.text for t in tokens)

    transcript = tn.text
    marks = []
    for cmd, token in zip(commands, tokens):
        idx = transcript.find(token)
        marks.append((idx if idx >= 0 else len(transcript), cmd, token))
    marks.sort()

    results = []
    for i, (_, cmd, token) in enumerate(marks):
        # The first command's output can land before its own sentinel, so
        # the first chunk starts at the beginning of the transcript.
        start = 0 if i == 0 else marks[i][0]
        end = marks[i + 1][0] if i + 1 < len(marks) else len(transcript)
        chunk = transcript[start:end]
        chunk = chunk.replace("echo %s" % token, "").replace(token, "")
        results.append((cmd, chunk.strip("\r\n")))
    tn.text = ""
    return results, ok


def login(tn, user, password, timeout=30.0):
    tn.expect(r"login:", timeout=timeout)
    tn.text = ""
    tn.send_line(user)
    time.sleep(0.6)
    tn.pump(1.2)
    if "assword" in tn.text:
        tn.text = ""
        tn.send_line(password)
        time.sleep(0.6)
        tn.pump(1.5)


def open_session(args, user_pass, root_pass):
    tn = Telnet(args.host, args.port, timeout=args.timeout, term=args.term)
    login(tn, args.user, user_pass, timeout=args.timeout)
    if args.su:
        tn.send_line("su")
        time.sleep(0.8)
        tn.pump(1.5)
        if "assword" in tn.text:
            tn.text = ""
            tn.send_line(root_pass)
            time.sleep(0.8)
            tn.pump(2.0)
    try:
        tn.expect(r"[$#>] ", timeout=10)
    except TimeoutError:
        pass
    tn.text = ""
    # The shell needs a moment before the terminal is really live; input
    # sent too early is dropped without a trace.
    tn.pump(20.0)
    tn.text = ""
    return tn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=6767)
    ap.add_argument("--user", default="me")
    ap.add_argument("--probe", action="store_true",
                    help="print the banner and exit, no credentials needed")
    ap.add_argument("--su", action="store_true", help="su to root after login")
    ap.add_argument("--cmd", action="append", default=[],
                    help="command to run (repeatable)")
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--retry", type=int, default=4)
    ap.add_argument("--term", default="vt100")
    ap.add_argument("--gap", type=float, default=12.0)
    ap.add_argument("--settle", type=float, default=30.0)
    args = ap.parse_args()

    user_pass = os.environ.get("TELNET_PASS", "")
    root_pass = os.environ.get("TELNET_ROOT_PASS", user_pass)

    if args.probe:
        tn = Telnet(args.host, args.port, timeout=args.timeout, term=args.term)
        try:
            print(tn.pump(3.0))
        finally:
            tn.close()
        return

    if not args.cmd:
        tn = open_session(args, user_pass, root_pass)
        try:
            print(tn.drain(2.0))
        finally:
            tn.close()
        return

    for attempt in range(args.retry):
        tn = open_session(args, user_pass, root_pass)
        try:
            results, ok = run_commands(tn, args.cmd, gap=args.gap, settle=args.settle)
            if ok:
                for cmd, out in results:
                    print("===== %s =====" % cmd)
                    print(out)
                return
            print("[warn] attempt %d: the shell never answered, retrying"
                  % (attempt + 1), flush=True)
        finally:
            tn.close()
        time.sleep(5)
    print("[warn] gave up after %d attempts" % args.retry)


if __name__ == "__main__":
    main()
