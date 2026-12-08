#!/usr/bin/env python3
"""通过 VMware GDB stub 读取 panic 时的栈帧链，绕开 mini-monitor 的屏幕限制。

用法:
    python gdbstack.py                # 自动从实时寄存器取 EBP
    python gdbstack.py 0x11fd0a70 40  # 指定起始 EBP 与帧数

关键约束（2026-12-08 实测）：
  1. VMware GDB stub 在 DR1 停在 mini-monitor 时，必须先发 'g' 命令同步一次，
     后续 'm' 内存读取才有效；否则一律返回 E00。
  2. RSP 报文前有 '+' ACK，必须跳过，否则响应被污染。
"""
import struct
import sys

from gdbstub import GdbStub, rsp


def read_mem(g, addr, size):
    """读取内存；VMware stub 偶发把上一条 g 响应串到 m 上，需按长度校验并重试。"""
    expected = size * 2
    for attempt in range(4):
        raw = rsp(g.sock, f"m{addr:x},{size:x}")
        if not raw or raw.startswith(b"E"):
            continue
        if len(raw) != expected:       # 响应错位（如上一条 344 字符的 g 包）
            g.registers()              # 重新同步一次再试
            continue
        try:
            return bytes.fromhex(raw.decode("ascii"))
        except ValueError:
            continue
    return None


def main():
    g = GdbStub()
    print(f"已连接 GDB stub，停止原因: {g.stop_reason[:60].decode('latin1','ignore')}")

    regs, _, _ = g.registers()   # 关键：同步寄存器，否则 'm' 返回 E00
    if len(sys.argv) > 1:
        start_ebp = int(sys.argv[1], 16)
    else:
        start_ebp = regs.get("ebp") or 0

    max_frames = int(sys.argv[2]) if len(sys.argv) > 2 else 40
    print(f"EIP=0x{regs.get('eip') or 0:08x}  ESP=0x{regs.get('esp') or 0:08x}  "
          f"EBP=0x{regs.get('ebp') or 0:08x}")
    print(f"从 EBP=0x{start_ebp:08x} 开始追栈，最多 {max_frames} 帧\n")

    print(f"{'深度':<5} {'EBP':<12} {'返回地址':<12} {'下一帧EBP':<12} {'参数区(前4个dword)'}")
    print("-" * 90)

    ebp = start_ebp
    seen = set()
    for depth in range(max_frames):
        if ebp in seen:
            print(f"[{depth}] 检测到循环 @ 0x{ebp:x}，停止")
            break
        seen.add(ebp)

        data = read_mem(g, ebp, 8)
        if data is None or len(data) < 8:
            print(f"[{depth}] 读内存失败 @ 0x{ebp:x}")
            break
        next_ebp, ret_addr = struct.unpack("<II", data)

        args_data = read_mem(g, ebp + 8, 16)
        args = ""
        if args_data and len(args_data) >= 16:
            words = struct.unpack("<4I", args_data)
            args = " ".join(f"0x{w:08x}" for w in words)

        marker = ""
        if not (ebp < next_ebp < 0x01200000):
            marker = "  <== 链断开/异常"

        print(f"{depth:<5} 0x{ebp:08x}  0x{ret_addr:08x}  0x{next_ebp:08x}  {args}{marker}")

        if marker:
            break
        ebp = next_ebp

    g.sock.close()


if __name__ == "__main__":
    main()
