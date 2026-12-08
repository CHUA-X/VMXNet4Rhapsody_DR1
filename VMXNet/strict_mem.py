#!/usr/bin/env python3
"""严格 RSP 内存读取：每个地址用全新连接，避免 VMware stub 串包。"""
import socket
import sys


def checksum(data):
    return '%02x' % (sum(data) & 0xff)


def strict_rsp(sock, cmd, timeout=2.0):
    sock.settimeout(0.08)
    try:
        while sock.recv(65536):
            pass
    except Exception:
        pass
    payload = cmd.encode('ascii')
    packet = b'$' + payload + b'#' + checksum(payload).encode('ascii')
    sock.sendall(packet)
    sock.settimeout(timeout)
    started = False
    buf = bytearray()
    while True:
        c = sock.recv(1)
        if not c:
            return b''
        if c == b'+':
            continue
        if c == b'$':
            started = True
            buf = bytearray()
            continue
        if not started:
            continue
        if c == b'#':
            try:
                sock.settimeout(0.5)
                sock.recv(2)
            except Exception:
                pass
            return bytes(buf)
        buf += c


def read_addr(addr, size=32):
    s = socket.create_connection(('127.0.0.1', 8832), timeout=10)
    strict_rsp(s, '?')
    strict_rsp(s, 'g')
    raw = strict_rsp(s, 'm%x,%x' % (addr, size))
    s.close()
    return raw


def main():
    addrs = [int(a, 0) for a in sys.argv[1:]] or [0xd1fe76f0]
    for a in addrs:
        raw = read_addr(a, 32)
        print('0x%08x -> len=%d %s' % (a, len(raw), raw.decode('ascii', 'replace')))


if __name__ == '__main__':
    main()
