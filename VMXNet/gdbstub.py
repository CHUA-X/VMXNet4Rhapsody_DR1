#!/usr/bin/env python3
"""
Minimal GDB Remote Serial Protocol client for VMware Workstation GDB stub.
Reads EIP/registers when Rhapsody DR1 deadlocks on `ifconfig up`.

VMware .vmx:
    debugStub.listen.guest32 = "TRUE"
    debugStub.hideBreakpoints = "TRUE"
Default port: 8832 (guest32)

Usage:
    python gdbstub.py                     # connect + dump registers once
    python gdbstub.py --mem 0x1000 64     # also dump memory
    python gdbstub.py --shell             # interactive
"""
import socket, sys, argparse

def checksum(data: bytes) -> str:
    return f"{sum(data) & 0xff:02x}"

def recv_packet(sock, timeout=5.0) -> bytes:
    """Read one complete $...#cs packet payload."""
    sock.settimeout(timeout)
    # skip stray ACK/NAK/whitespace
    while True:
        try:
            c = sock.recv(1)
            if not c:
                return b''
            if c in (b'+', b'-', b'\r', b'\n', b'\x00'):
                continue
            break
        except socket.timeout:
            return b''
    if c != b'$':
        # desynced: hunt for '$'
        found = False
        for _ in range(8192):
            if c == b'$':
                found = True
                break
            try:
                c = sock.recv(1)
                if not c:
                    return b''
            except socket.timeout:
                return b''
        if not found:
            return b''
    buf = bytearray()
    while True:
        try:
            x = sock.recv(1)
            if not x:
                return bytes(buf)
            if x == b'#':
                break
            buf += x
        except socket.timeout:
            break
    try:
        sock.settimeout(0.3)
        sock.recv(2)  # checksum
    except socket.timeout:
        pass
    return bytes(buf)

def rsp(sock, cmd: str, timeout=5.0) -> bytes:
    """Send an RSP command, return response payload."""
    # drain stale bytes
    sock.settimeout(0.05)
    try:
        while sock.recv(65536):
            pass
    except Exception:
        pass
    payload = cmd.encode('ascii')
    packet = b'$' + payload + b'#' + checksum(payload).encode('ascii')
    for _ in range(3):
        sock.sendall(packet)
        # read ACK (or an unsolicited packet)
        sock.settimeout(1.2)
        got_payload = None
        while True:
            try:
                c = sock.recv(1)
                if not c:
                    break
                if c == b'+':
                    break
                if c == b'-':
                    got_payload = b'NAK'
                    break
                if c == b'$':
                    got_payload = recv_packet(sock, timeout)
                    break
            except socket.timeout:
                break
        if got_payload == b'NAK':
            continue
        if got_payload is not None:
            return got_payload
        resp = recv_packet(sock, timeout)
        if resp:
            return resp
    return b''

class GdbStub:
    REGS32 = ['eax','ecx','edx','ebx','esp','ebp','esi','edi',
              'eip','eflags','cs','ss','ds','es','fs','gs']

    def __init__(self, host='127.0.0.1', port=8832):
        self.sock = socket.create_connection((host, port), timeout=10)
        self.stop_reason = rsp(self.sock, '?')
        rsp(self.sock, '!')  # extended mode (may be unsupported)

    def registers(self):
        raw = rsp(self.sock, 'g')
        txt = raw.decode('ascii', 'ignore')
        # retry if stub returned a stop packet instead of registers
        if txt.startswith('T') or len(txt) < 128:
            raw = rsp(self.sock, 'g')
            txt = raw.decode('ascii', 'ignore')
        regs = {}
        for i, name in enumerate(self.REGS32):
            chunk = txt[i*8:(i+1)*8]
            try:
                # GDB RSP i386 registers are little-endian: reverse byte order
                v = int(chunk, 16)
                regs[name] = int.from_bytes(v.to_bytes(4, 'big'), 'little')
            except ValueError:
                regs[name] = None
        return regs, raw, txt

    def memory(self, addr, length):
        raw = rsp(self.sock, f'm{addr:x},{length:x}')
        try:
            return bytes.fromhex(raw.decode('ascii'))
        except Exception:
            return raw

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--port', type=int, default=8832)
    ap.add_argument('--mem', nargs=2, metavar=('ADDR','LEN'))
    ap.add_argument('--shell', action='store_true')
    args = ap.parse_args()

    g = GdbStub(args.host, args.port)
    print('停止原因(?):', g.stop_reason)
    regs, raw, txt = g.registers()
    print('\n=== 寄存器 ===')
    print('raw g 响应长度:', len(txt), '字符')
    for k in g.REGS32:
        v = regs.get(k)
        print(f'  {k:7s} = ' + (f'0x{v:08x}' if v is not None else '<读取失败>'))
    eip = regs.get('eip')
    if eip is not None:
        print(f'\n  >>> EIP = 0x{eip:08x}')
        if regs.get('esp') is not None and regs.get('ebp') is not None:
            print(f'  >>> ESP = 0x{regs["esp"]:08x}   EBP = 0x{regs["ebp"]:08x}')

    if args.mem:
        addr = int(args.mem[0], 0)
        length = int(args.mem[1], 0)
        data = g.memory(addr, length)
        print(f'\n=== 内存 0x{addr:x} +{length} ===')
        if isinstance(data, bytes):
            for i in range(0, len(data), 16):
                print(f'  0x{addr+i:08x}: {data[i:i+16].hex(" ")}')
        else:
            print(data)

    if args.shell:
        print('\n交互模式 (help / regs / q)')
        while True:
            try:
                cmd = input('gdb> ').strip()
                if cmd in ('q','quit'):
                    break
                if cmd == 'regs':
                    r,_,_ = g.registers()
                    for k,v in r.items():
                        print(f'  {k} = {v}')
                elif cmd:
                    print(rsp(g.sock, cmd))
            except (KeyboardInterrupt, EOFError):
                break

if __name__ == '__main__':
    main()
