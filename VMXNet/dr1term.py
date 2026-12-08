"""Minimal TELNET client for driving the Rhapsody DR1 console over 86Box port forward."""
import socket, time

IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
OPT_ECHO, OPT_SGA, OPT_TTYPE, OPT_NAWS, OPT_LINEMODE, OPT_STATUS, OPT_FLOW = 1, 3, 24, 31, 34, 5, 33


class Dr1Term:
    def __init__(self, host='127.0.0.1', port=2323, timeout=10):
        self.s = socket.socket()
        self.s.settimeout(timeout)
        self.s.connect((host, port))
        self.pending = b''
        time.sleep(0.6)
        self._negotiate(rounds=8)

    def _read(self, dur):
        buf = b''
        try:
            while True:
                self.s.settimeout(dur)
                d = self.s.recv(8192)
                if not d:
                    break
                buf += d
                dur = min(dur, 0.35)
        except socket.timeout:
            pass
        return buf

    def _negotiate(self, rounds=8):
        for _ in range(rounds):
            d = self._read(1.0)
            if not d:
                break
            self.pending += d
            resp = self._answer(d)
            if not resp:
                break
            self.s.sendall(resp)
            time.sleep(0.25)

    def _answer(self, d):
        out = b''
        i = 0
        while i < len(d):
            if d[i] != IAC:
                i += 1
                continue
            if i + 1 >= len(d):
                break
            c = d[i + 1]
            if c == DO:
                if i + 2 >= len(d):
                    break
                opt = d[i + 2]
                if opt == OPT_TTYPE:
                    out += bytes([IAC, WILL, OPT_TTYPE])
                elif opt == OPT_NAWS:
                    out += bytes([IAC, WILL, OPT_NAWS]) + bytes([IAC, SB, OPT_NAWS]) + bytes([0, 80, 0, 25]) + bytes([IAC, SE])
                elif opt == OPT_SGA:
                    out += bytes([IAC, WILL, OPT_SGA])
                else:
                    out += bytes([IAC, WONT, opt])
                i += 3
            elif c == WILL:
                if i + 2 >= len(d):
                    break
                opt = d[i + 2]
                out += bytes([IAC, DO if opt in (OPT_SGA, OPT_STATUS) else DONT, opt])
                i += 3
            elif c == SB:
                # subnegotiation: find IAC SE
                j = i + 2
                while j + 1 < len(d) and not (d[j] == IAC and d[j + 1] == SE):
                    j += 1
                if j + 1 >= len(d):
                    break
                body = d[i + 2:j]
                if body[:1] == bytes([OPT_TTYPE]) and len(body) > 1 and body[1] == 1:
                    out += bytes([IAC, SB, OPT_TTYPE, 0]) + b'VT100' + bytes([IAC, SE])
                i = j + 2
            else:
                i += 3
        return out

    def text(self):
        """Return decoded output received so far, stripping IAC sequences."""
        raw = self.pending
        self.pending = b''
        out = bytearray()
        i = 0
        while i < len(raw):
            if raw[i] == IAC:
                if i + 1 < len(raw) and raw[i + 1] == SB:
                    j = i + 2
                    while j + 1 < len(raw) and not (raw[j] == IAC and raw[j + 1] == SE):
                        j += 1
                    i = j + 2
                else:
                    i += 3
            else:
                out.append(raw[i])
                i += 1
        return out.decode('latin1', 'ignore')

    def send(self, cmd, wait=1.6):
        self.s.sendall(cmd.encode() + b'\r\n')
        time.sleep(wait)
        self.pending += self._read(wait)
        return self.text()

    def close(self):
        try:
            self.s.close()
        except Exception:
            pass


def login(host='127.0.0.1', port=2323, user='root', password=None):
    t = Dr1Term(host, port)
    banner = t.text()
    t.send('', 1.0)
    out = banner + t.text()
    if 'login' in out.lower() or '#' not in out:
        out += t.send(user, 1.5)
        if password and 'assword' in out:
            out += t.send(password, 1.5)
    return t, out


if __name__ == '__main__':
    t, out = login()
    print('=== 登录输出 ===')
    print(out)
    print('=== uname ===')
    print(t.send('uname -a', 1.5))
    t.close()
