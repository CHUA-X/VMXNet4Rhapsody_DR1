#!/usr/bin/env python3
"""一次性抓取当前卡死现场：EIP 指令字节 + 反汇编 + ESP 栈 + EBP 帧链。"""
import socket
import struct

from gdbstub import rsp

EIP = 0xd1fe76f4
ESP = 0x11fefcc0
EBP = 0x11fefcd8


def read_mem(sock, addr, size):
    for _ in range(5):
        raw = rsp(sock, 'm%x,%x' % (addr, size), timeout=2)
        if not raw or raw.startswith(b'E'):
            continue
        if len(raw) != size * 2:
            rsp(sock, 'g', timeout=1)  # 重新同步，消除串包
            continue
        try:
            return bytes.fromhex(raw.decode('ascii'))
        except ValueError:
            pass
    return None


def main():
    sock = socket.create_connection(('127.0.0.1', 8832), timeout=10)
    print('=== 确认当前寄存器 ===')
    raw = rsp(sock, 'g', timeout=1)
    txt = raw.decode('ascii', 'ignore')
    names = ['eax', 'ecx', 'edx', 'ebx', 'esp', 'ebp', 'esi', 'edi', 'eip']
    regs = {}
    for i, n in enumerate(names):
        v = int(txt[i * 8:(i + 1) * 8], 16)
        regs[n] = int.from_bytes(v.to_bytes(4, 'big'), 'little')
    print('EIP=0x%08x ESP=0x%08x EBP=0x%08x EAX=0x%08x EDX=0x%08x' %
          (regs['eip'], regs['esp'], regs['ebp'], regs['eax'], regs['edx']))
    cur_eip = regs['eip']

    print('\n=== EIP 指令字节 (0x%08x) ===' % cur_eip)
    data = read_mem(sock, cur_eip, 64)
    if data:
        print('HEX:', data.hex(' '))
        try:
            import capstone
            md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
            for ins in md.disasm(data[:48], cur_eip):
                print('  %08x: %-20s %s %s' %
                      (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str))
        except ImportError:
            print('  (capstone 未安装)')
    else:
        print('  读取失败')

    print('\n=== ESP 栈 (0x%08x) ===' % regs['esp'])
    st = read_mem(sock, regs['esp'], 128)
    if st:
        for i in range(0, len(st), 16):
            print('  0x%08x: %s' % (regs['esp'] + i, st[i:i + 16].hex(' ')))
    else:
        print('  读取失败')

    print('\n=== EBP 帧链 ===')
    fp = regs['ebp']
    for d in range(24):
        b = read_mem(sock, fp, 8)
        if not b:
            print('  [%d] read fail @ %08x' % (d, fp))
            break
        nxt, ret = struct.unpack('<II', b)
        marker = ''
        if not (fp < nxt < 0x01200000):
            marker = '  <== 链断开'
        print('  [%d] ebp=%08x ret=%08x next=%08x%s' % (d, fp, ret, nxt, marker))
        if marker:
            break
        fp = nxt

    sock.close()


if __name__ == '__main__':
    main()
