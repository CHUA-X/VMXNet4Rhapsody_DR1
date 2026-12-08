#!/usr/bin/env python3
"""持续采样 guest 寄存器到日志，直到被停止。

用于捕捉 ifconfig up 卡死现场：启动后去 guest 执行 up，卡住后停止脚本，
分析 eip_monitor.log 尾部即可看到稳定的 EIP。

每 0.2 秒采样一次，日志实时刷盘。
"""
import socket
import time

from gdbstub import rsp

REGS = ['eax', 'ecx', 'edx', 'ebx', 'esp', 'ebp', 'esi', 'edi',
        'eip', 'eflags', 'cs', 'ss', 'ds', 'es', 'fs', 'gs']

LOG = r'C:\Users\CHUA某人\Desktop\VMXNet\eip_monitor.log'


def main():
    sock = socket.create_connection(('127.0.0.1', 8832), timeout=10)
    log = open(LOG, 'w', buffering=1)
    print('监控已启动，写入', LOG, flush=True)
    i = 0
    while True:
        try:
            raw = rsp(sock, 'g', timeout=1.0)
            txt = raw.decode('ascii', 'ignore')
            if len(txt) >= 128:
                regs = {}
                for k, name in enumerate(REGS):
                    v = int(txt[k * 8:(k + 1) * 8], 16)
                    regs[name] = int.from_bytes(v.to_bytes(4, 'big'), 'little')
                line = ('%s %5d eip=%08x esp=%08x ebp=%08x eax=%08x edx=%08x eflags=%08x' %
                        (time.strftime('%H:%M:%S'), i, regs['eip'], regs['esp'],
                         regs['ebp'], regs['eax'], regs['edx'], regs['eflags']))
                log.write(line + '\n')
                if i % 25 == 0:
                    print(line, flush=True)
        except Exception as e:
            log.write('ERR %s\n' % e)
        i += 1
        time.sleep(0.2)


if __name__ == '__main__':
    main()
