#!/usr/bin/env python3
"""实时捕获 DR1 panic 前的 EIP 变化轨迹（VMware GDB stub）。

与 gdbstub_watch.py 的区别：
  - watch 只判“EIP 稳定 3 秒”，抓到的是 panic 后 mini-monitor 的键盘等待，无用。
  - capture 记录**每一次 EIP 变化**，稳定后回溯输出完整轨迹，
    并反汇编轨迹中每个独特 EIP 的指令字节，定位 panic 前最后执行路径。

用法:
    python gdbstub_capture.py [稳定判定次数=8] [采样间隔秒=0.15]

操作时序（重要）：
    1. 先在宿主机启动本脚本（它会一直连着 stub 采样）。
    2. 再在 guest 里执行 ifconfig up 触发 panic。
    3. guest 停进 monitor 后，本脚本会自动输出轨迹并退出。
"""
import socket
import struct
import sys
import time

try:
    import capstone
    MD = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
except ImportError:
    MD = None

from gdbstub import rsp, GdbStub

HOST, PORT = "127.0.0.1", 8832
MONITOR_EIPS = {0xC025EDF5}   # 已知 mini-monitor 键盘等待循环地址


def eip_from_stop(stop: bytes):
    """从 'T05...;08:<hex eip>;...' 中取 EIP（GDB i386 regnum 8，字节序反转）。"""
    txt = stop.decode("latin1", "ignore")
    for part in txt.split(";"):
        if part.startswith("08:"):
            try:
                v = int(part[3:], 16)
                return int.from_bytes(v.to_bytes(4, "big"), "little")
            except (ValueError, OverflowError):
                pass
    return None


def read_mem(g, addr, size):
    expected = size * 2
    for _ in range(4):
        raw = rsp(g.sock, f"m{addr:x},{size:x}", timeout=2)
        if raw and not raw.startswith(b"E") and len(raw) == expected:
            try:
                return bytes.fromhex(raw.decode("ascii"))
            except ValueError:
                pass
        g.registers()   # 重新同步
    return None


def main():
    need = int(sys.argv[1]) if len(sys.argv) > 1 else 8
    interval = float(sys.argv[2]) if len(sys.argv) > 2 else 0.15

    g = GdbStub()
    g.registers()   # 先同步，否则 m 读取返回 E00
    print(f"已连接 {HOST}:{PORT}，停止原因: {g.stop_reason[:60]!r}")
    print(f"稳定判定: 连续 {need} 次相同 EIP（约 {need*interval:.1f}s）后输出轨迹")
    print("请在 guest 中执行 ifconfig up 触发 panic。开始采样...\n", flush=True)

    trace = []          # (时间, EIP, stop_reason 摘要)
    last_eip = None
    stable = 0
    t0 = time.time()

    while True:
        stop = rsp(g.sock, "?", timeout=2)
        eip = eip_from_stop(stop)
        now = time.time() - t0
        if eip is None:
            time.sleep(interval)
            continue

        if eip != last_eip:
            trace.append((now, eip, stop[:40].decode("latin1", "ignore")))
            print(f"[{now:7.2f}s] EIP=0x{eip:08x}  <== 变化", flush=True)
            stable = 0
            last_eip = eip
        else:
            stable += 1

        if stable >= need:
            print(f"\n*** EIP 连续 {need} 次停在 0x{eip:08x}，输出轨迹 ***\n", flush=True)
            break
        time.sleep(interval)

    # ---- 输出完整轨迹 ----
    print("=" * 78)
    print("EIP 变化轨迹（时间 / 地址）")
    print("=" * 78)
    for i, (t, e, s) in enumerate(trace):
        tag = ""
        if e in MONITOR_EIPS:
            tag = "  <== mini-monitor（panic 后）"
        print(f"[{i:3d}] {t:7.2f}s  0x{e:08x}{tag}")

    # ---- 反汇编轨迹中每个独特 EIP ----
    unique = []
    seen = set()
    for _, e, _ in trace:
        if e not in seen and e not in MONITOR_EIPS:
            seen.add(e)
            unique.append(e)

    print("\n" + "=" * 78)
    print("轨迹中各 EIP 处指令字节（panic 前最后执行路径）")
    print("=" * 78)
    for e in unique:
        data = read_mem(g, e, 32)
        if data is None:
            print(f"\n0x{e:08x}: <读取失败>")
            continue
        print(f"\n0x{e:08x}: {data.hex(' ')}")
        if MD:
            for ins in MD.disasm(data, e):
                print(f"    {ins.address:08x}: {ins.bytes.hex():16s} {ins.mnemonic} {ins.op_str}")

    # ---- 尝试取 panic 时刻寄存器快照（最后一个非 monitor EIP 附近） ----
    regs, _, _ = g.registers()
    print("\n" + "=" * 78)
    print("停止时寄存器")
    print("=" * 78)
    for k in ("eax", "ecx", "edx", "ebx", "esp", "ebp", "esi", "edi", "eip", "eflags"):
        print(f"  {k:7s} = 0x{regs.get(k) or 0:08x}")

    g.sock.close()


if __name__ == "__main__":
    main()
