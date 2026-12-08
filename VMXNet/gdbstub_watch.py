#!/usr/bin/env python3
"""
Continuously monitor guest EIP via VMware GDB stub.
Detects deadlock: EIP stops changing AND stop-reason stays SIGTRAP.
Auto-dumps registers + stack + EIP bytes when deadlock detected.

Usage:
    python gdbstub_watch.py            # monitor until EIP stable for N seconds
"""
import socket, time, sys
from gdbstub import rsp, GdbStub, checksum

def read_regs(sock):
    raw = rsp(sock, 'g', timeout=1.0)
    txt = raw.decode('ascii', 'ignore')
    if len(txt) < 128:
        return None
    names = ['eax','ecx','edx','ebx','esp','ebp','esi','edi',
             'eip','eflags','cs','ss','ds','es','fs','gs']
    regs = {}
    for i, n in enumerate(names):
        v = int(txt[i*8:(i+1)*8], 16)
        regs[n] = int.from_bytes(v.to_bytes(4,'big'), 'little')
    return regs

def main():
    sock = socket.create_connection(('127.0.0.1', 8832), timeout=10)
    print('已连接 GDB stub 127.0.0.1:8832')
    print('请在 guest 里执行: /usr/sbin/driverLoader D=VMXNet v  然后 ifconfig en0 ... up')
    print('本脚本将持续监控 EIP，一旦稳定 3 秒即判定死锁并 dump。\n')

    last_eip = None
    stable_count = 0
    need = 6  # 6 samples * 0.5s = 3s
    sample = 0
    while True:
        sample += 1
        regs = read_regs(sock)
        if regs is None:
            print(f'[{sample}] 读取失败')
            time.sleep(0.5)
            continue
        eip = regs['eip']
        flag = ''
        if eip == last_eip:
            stable_count += 1
            flag = f' 稳定 {stable_count}/{need}'
        else:
            stable_count = 0
        print(f'[{sample:3d}] EIP=0x{eip:08x} ESP=0x{regs["esp"]:08x} eflags=0x{regs["eflags"]:08x}{flag}')
        last_eip = eip
        if stable_count >= need:
            print('\n*** EIP 稳定 3 秒，判定为死锁点 ***')
            print(f'*** EIP = 0x{eip:08x} ***\n')
            # dump stack (64 bytes from ESP)
            esp = regs['esp']
            raw = rsp(sock, f'm{esp:x},40', timeout=2)
            print(f'=== ESP 栈 0x{esp:x} ===')
            try:
                data = bytes.fromhex(raw.decode('ascii'))
                for i in range(0, len(data), 16):
                    print(f'  0x{esp+i:08x}: {data[i:i+16].hex(" ")}')
            except Exception as e:
                print('  栈 dump 失败:', raw)
            # dump EIP bytes (instruction stream)
            raw = rsp(sock, f'm{eip:x},40', timeout=2)
            print(f'\n=== EIP 指令字节 0x{eip:x} ===')
            try:
                data = bytes.fromhex(raw.decode('ascii'))
                print('  ', data.hex(' '))
                # quick disassemble
                try:
                    import capstone
                    md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
                    for ins in md.disasm(data, eip):
                        print(f'  {ins.address:08x}: {ins.bytes.hex():14s} {ins.mnemonic} {ins.op_str}')
                except ImportError:
                    pass
            except Exception as e:
                print('  EIP dump 失败:', raw)
            # dump ebp frame
            ebp = regs['ebp']
            raw = rsp(sock, f'm{ebp:x},40', timeout=2)
            print(f'\n=== EBP 帧 0x{ebp:x} ===')
            try:
                data = bytes.fromhex(raw.decode('ascii'))
                for i in range(0, len(data), 16):
                    print(f'  0x{ebp+i:08x}: {data[i:i+16].hex(" ")}')
            except Exception:
                pass
            break
        time.sleep(0.5)

if __name__ == '__main__':
    main()
