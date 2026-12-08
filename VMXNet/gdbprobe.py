#!/usr/bin/env python3
"""高频采样 EIP 分布，定位自旋死锁点。

与 gdbstub_watch.py 的区别：不要求 EIP 完全不变（自旋循环会在 2-3 条指令间跳），
而是统计一段时间内的 EIP 直方图，把出现频率最高的地址反汇编出来。

用法（guest 已卡死时直接运行）：
    python gdbprobe.py
"""
import socket
import time
import sys
import collections

from gdbstub import rsp

REGS = ['eax', 'ecx', 'edx', 'ebx', 'esp', 'ebp', 'esi', 'edi',
        'eip', 'eflags', 'cs', 'ss', 'ds', 'es', 'fs', 'gs']


def read_regs(sock):
    raw = rsp(sock, 'g', timeout=1.0)
    txt = raw.decode('ascii', 'ignore')
    if len(txt) < 128:
        return None
    regs = {}
    for i, name in enumerate(REGS):
        v = int(txt[i * 8:(i + 1) * 8], 16)
        regs[name] = int.from_bytes(v.to_bytes(4, 'big'), 'little')
    return regs


def read_mem(sock, addr, size):
    for _ in range(4):
        raw = rsp(sock, 'm%x,%x' % (addr, size), timeout=2)
        if not raw or raw.startswith(b'E'):
            continue
        if len(raw) != size * 2:
            read_regs(sock)  # 重新同步，消除串包
            continue
        try:
            return bytes.fromhex(raw.decode('ascii'))
        except ValueError:
            continue
    return None


def main():
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 120
    sock = socket.create_connection(('127.0.0.1', 8832), timeout=10)
    print('已连接 GDB stub，采样 %d 次（约 %.1f 秒）...' % (count, count * 0.05))

    hist = collections.Counter()
    latest = None
    for i in range(count):
        regs = read_regs(sock)
        if regs:
            hist[regs['eip']] += 1
            latest = regs
        time.sleep(0.05)

    if not latest:
        print('读取寄存器全部失败，检查 GDB stub 是否仍可用')
        return

    print('\n===== EIP 直方图（Top 8）=====')
    for eip, c in hist.most_common(8):
        print('  0x%08x  %3d/%d' % (eip, c, count))

    print('\n最后一组寄存器: EIP=0x%08x ESP=0x%08x EBP=0x%08x '
          'EAX=0x%08x EDX=0x%08x' %
          (latest['eip'], latest['esp'], latest['ebp'], latest['eax'], latest['edx']))

    for eip, c in hist.most_common(3):
        data = read_mem(sock, eip, 48)
        if not data:
            print('\n0x%08x 内存读取失败' % eip)
            continue
        print('\n===== 0x%08x 指令字节（命中 %d 次）=====' % (eip, c))
        print('  ' + data.hex(' '))
        try:
            import capstone
            md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
            for ins in md.disasm(data[:32], eip):
                print('  %08x: %-16s %s %s' %
                      (ins.address, ins.bytes.hex(), ins.mnemonic, ins.op_str))
        except ImportError:
            pass

    esp = latest['esp']
    data = read_mem(sock, esp, 64)
    if data:
        print('\n===== ESP 栈 0x%08x =====' % esp)
        for i in range(0, len(data), 16):
            print('  0x%08x: %s' % (esp + i, data[i:i + 16].hex(' ')))

    sock.close()


if __name__ == '__main__':
    main()
