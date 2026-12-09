# Rhapsody DR1 (x86) 网卡驱动改造记录

[English version](README.en.md) · 中文版

# 完整求助在[这里](./VMXNet/Rhapsody_DR1_VMXNet驱动改造_完整求助文档.md)

> ## ⚠️ 状态：未完成 / 不可用于生产环境（WORK IN PROGRESS — NOT FUNCTIONAL）
>
> **这个项目没有成功。** 如果你正在找能让 Rhapsody DR1 在 VMware 里联网的驱动，
> **这里没有可用成果，请停手，别浪费时间**。本仓库只是失败过程的调试档案，
> 供后来者参考、避免重复踩坑。实测结论：**VMware VMXNet 在 DR1 上无法联网**（ABI 不兼容）。
> 能用的方案是 **86Box + DEC 21140 (Tulip)**，见第 5 节。
>
> 补丁盘 `VMXNet_v*.img` 均为实验版本，**没有一版能真正发包**；请勿当作可用驱动下载。

> 一次完整的逆向与调试实践：尝试让 1997 年的 Apple Rhapsody DR1 (x86, Mach 2.5 / DriverKit)
> 在 VMware Workstation 中通过 VMware VMXNet 网卡实现稳定联网。
>
> **最终结论：此路不通。** 驱动的 `en0` 可以注册、接口可以 UP，但只要真正发送数据包，
> 就触发内核态 `Failed instruction exception (2, d.0)`。崩溃发生在 DriverKit / 内核网络栈
> 的 Objective-C 虚表调用中，**不在驱动代码内**，二进制补丁无法触及。
> 可用的联网方案是 **86Box + DEC 21140 (Tulip)**（见结论章节）。

---

## 1. 项目目标与环境

| 项 | 内容 |
|---|---|
| 目标 | DR1 x86 在 VMware 中识别 `en0`、`ifconfig up` 不死锁、能 ping 通 |
| 宿主机 | Windows |
| 客户机 | Apple Rhapsody DR1 (x86)，Mach 2.5 内核 + 早期 DriverKit |
| VMware 虚拟网卡 | `vmxnet` (`0x15AD:0x0720`) / `vlance` = AMD PCnet32 (`0x1022:0x2000`) |
| 网络 | VMware NAT `192.168.200.0/24`，DR1 用 `192.168.200.15`，网关 `192.168.200.2` |
| 对照环境 | 86Box + `[PCI] DEC 21140 (Tulip)` + SLiRP，DR1 `10.0.2.15` |

**强制约定**：Rhapsody DR1 是基于 Mach 2.5 与早期 DriverKit 的半成品系统。
**严禁套用现代 Linux 或 macOS (Darwin / IOKit) 驱动模型**，必须按 NeXTSTEP / OPENSTEP
遗留 API（`vm_allocate`、IODKit 底层接口）分析。

---

## 2. 驱动源码来源

- `VMXNet-1.3.I.bs.tar`：完整源码包（**保留**），解包到 `VMXNet-1.3.I.bs/`。
- 主实现：`VMXNet-1.3.I.bs/VMXNet/VMXNet_reloc.tproj/VMXNet.m`，约 1260 行，
  版本标称 1.4，作者 Jens Heise (2005–2007)，基于 Linux `vmxnet2` 驱动移植，GPLv2+。
- 作者 README 明确：这是**第三方为 NeXT / OPENSTEP 移植的驱动**，"从未打算公开发布、文档稀疏"。
- **不存在为 Rhapsody DR1 专门编译的 PCnet32 / VMXNet 驱动**。DR1 / DR2 共用同一份二进制。
- `VMXNet-1.1.tar`（保留）解包后的 `VMXNet_reloc` 与实际使用的原厂二进制**逐字节完全相同**
  （`sum 28718 39`，cmp 差异 0 字节）——所以"1.1 才兼容"的假设不成立，
  用的一直是社区验证过的那份 1.1 产物。

---

## 3. 完整经过（时间线）

### 阶段一：VMware + VMXNet，反复 Kernel Panic
- 配置网络即致命陷阱：`Failed instruction exception (2, d.0)`（x86 非法指令）。
- 崩溃阶段：驱动配置接口、读写 PCI 配置空间、开启 Bus Mastering 时。
- 早期线索：OPENSTEP PCnet32 驱动有"芯片初始化前临时关闭 PCI 总线主控"的已知问题；
  DR1 对内存边界（>192MB）与 DMA 分配容忍度极低。

### 阶段二：搭建调试与文件传输通道
- **Telnet（主调试通道）**：`telnet 127.0.0.1 2323` → DR1 终端，用于实时观测 printf/IOLog。
- **FTP 导出**：DR1 作 FTP 客户端主动连宿主机。宿主机 pyftpdlib：
  ```
  python -m pyftpdlib -i 127.0.0.1 -p 8022 -u dr1 -P dr1pass -w \
    -d "C:\Users\CHUA某人\Desktop\VMXNet" -n 10.0.2.2 -r 60000-60100
  ```
  关键参数 `-n 10.0.2.2`：强制 PASV 应答公布 guest 可见地址，否则 DR1 会误连自身。
  DR1 侧必须 `passive` 模式（跨 SLiRP NAT）。旧 8021 服务有此 bug，已弃用。
- **并口调试已废弃**：`/dev/pp0` 写入返回 "Operation not supported by device"。
- **86Box 作编译/对照链**：VMware 与 QEMU 因硬件仿真兼容性不足被放弃。

### 阶段三：二进制补丁版本迭代（v1 → v11）
所有驱动二进制 `sum` 值均为 **DR1 系统内 `sum` 命令**的输出（与宿主机算法不同）。

| 版本 | 关键改动 | 现象 |
|---|---|---|
| 原厂 | — | 配置网络即 panic |
| v1 | 短路 `setMulticastList`（`0x197c:55→C3`）| `en0` 出现，但 `ifconfig up` 死锁 |
| v6 | 短路 `doTransmit` | 接口能 UP、配 IP，但 ping 全丢 |
| v7/v8 | 保留发包，NOP TX 锁 19 字节 | `unexpected kernel trap` |
| v9 | v1 + 短路 `close`（`0x209c:55→C3`）| 仍死锁 |
| v10 | v9 + NOP `0x16d0–0x16e2` 全 19 字节 | kernel trap（**补丁自己制造**：破坏了 eax/标志位）|
| **v11** | v9 + 只 NOP simple_lock 两条回边（4 字节）| panic 消失，但真实发包仍 kernel trap |

v11 锁区字节（文件偏移 `0x16d0` 起，已确认打上补丁）：
```
83 3a 00 90 90 b8 01 00 00 00 87 02 83 f0 01 85 c0 90 90
```

### 阶段四：GDB stub 调试（关键发现与陷阱）
- `.vmx` 配置：`debugStub.listen.guest32 = "TRUE"`、`debugStub.hideBreakpoints = "TRUE"`，端口 8832。
- 修复了自研 RSP 客户端的 ACK、串包、需先 `g` 同步等问题（脚本保留）。
- **重大陷阱 1**：panic 后进入 mini-monitor（`0xc025edf5` 键盘等待循环），
  真正的 trap 现场被覆盖，`?` 读到的 EIP 是 monitor 而非故障指令。
- **重大陷阱 2**：硬件断点 `Z0` 虽返回 `OK`，但 `z0` 删除不可靠，
  残留断点导致 guest 一执行到该地址就停机、stub 无应答，只能强杀虚拟机进程。
  因此放弃"在 `call eax` 下硬件断点抓 eax"的方案。
- **有效数据**：mini-monitor 的 backtrace（`called by` 返回地址）：
  ```
  v10: 1750bf / 1ccaaf / 1c1c1e / 1c1884
  v11: 1e3605 / 11b7c0 / 12087f
  ```
  补 `c0` 前缀后全部落在 `0xc01xxxxx–0xc01cxxxx`（内核代码段），
  **没有一个落在驱动代码区 `0xd1exxxxx`**。

### 阶段五：替换驱动调研（B 方案，已穷尽）
- 系统性调研确认：没有为 DR1 专门编译的驱动；社区教程甚至建议 DR2 安装时选 "No Internet"，
  不要配网卡——这套驱动在网络这件事上社区从未跑通。
- 对照 `VMXNet-1.1.tar` 产物与在用的二进制，逐字节相同，版本假设被否。
- 结论：B 方案无东西可找。

---

## 4. 决定性结论

崩溃点附近的反汇编（内核 `0xc0120870` 起）：

```
8b 55 ec    mov  edx, [ebp-0x14]
52          push edx
57          push edi
8b 55 08    mov  edx, [ebp+0x8]
8b 42 68    mov  eax, [edx+0x68]    ; 从对象 +0x68 取函数指针
ff d0       call eax                ; ObjC / DriverKit 虚表调用
```

这是典型的 Objective-C 消息分发 / DriverKit 虚表调用模式：从对象结构取函数指针再间接调用。
驱动按较新 OPENSTEP 的 ObjC ABI 编译（`__class` 类结构 0x78），
与 DR1 DriverKit 基类期望的布局不一致，导致虚表指针无效 → 非法指令。

**这是 ABI / DriverKit 版本不兼容，发生在内核基类里，二进制补丁碰不到。**

---

## 5. 可用的联网方案（最终采用）

**86Box + DEC 21140 (Tulip)**：网络已通，Telnet/FTP 调试通道都在。
- DR1 IP `10.0.2.15`，SLiRP 网关 `10.0.2.2`
- Telnet 端口转发 `127.0.0.1:2323 → 23`，FTP `127.0.0.1:2121 → 21`
- 86Box 源码片段与配置见保留的 `86box_*` 文件。

VMware VMXNet 归档为"已尽力、受限于驱动 ABI"。

---

## 6. 文件索引（保留文件）

| 文件 | 用途 |
|---|---|
| `VMXNet-1.3.I.bs.tar` / `VMXNet-1.3.I.bs/` | 完整驱动源码 |
| `VMXNet-1.1.tar` | 社区 1.1 产物，用于版本对比 |
| `VMXNet_driver.mach-o` | 原厂基线二进制 (`sum 28718 39`) |
| `VMXNet_final_src.m` / `VMXNet_hooks.m` / `VMXNet_instance_append.m` | 源码级修改尝试 |
| `VMXNet_v*.img` | 各补丁版本软盘（v1/v6/v8/v9/v10/v11 等） |
| `VMXNet_DR1_setMulticastList.patch` | 关键补丁文本 |
| `Rhapsody_DR1_VMXNet_驱动改造_完整求助文档.md` | 更详尽的技术求助文档 |
| `DR1_PATCH_BUNDLE_MANIFEST.txt` | 补丁包清单 |
| `gdbstub.py` / `gdbstack.py` / `gdbprobe.py` / `strict_mem.py` / `gdbstub_watch.py` / `gdbstub_capture.py` / `grab_now.py` / `eip_monitor.py` / `dr1term.py` | 自研 GDB RSP / Telnet 调试脚本 |
| `86box_*.c/.h/.cfg/.json` | 86Box 串口透传与配置 |

---

## 7. 复现关键命令

```sh
# DR1 单用户下安装驱动盘
mount -w /
cd /private/Drivers/i386
tar -xf /dev/rfd0b
sum VMXNet.config/VMXNet_reloc        # 核对版本

# 避开启动自动加载
mv VMXNet.config VMXNet.config.off
sync; sync; sync
reboot

# GUI 内手动加载
cd /private/Drivers/i386
mv VMXNet.config.off VMXNet.config
/usr/sbin/driverLoader D=VMXNet v
ifconfig -a
ifconfig en0 192.168.200.15 netmask 0xffffff00 up
```

---

## 8. 许可与致谢

本仓库整体采用 **GPL v3**（正文见 `LICENSE`）。许可分三层，请分别看待：

- **驱动源码**（NeXT/OpenStep 移植部分）：© Jens Heise，原授权为 "GPL v2 **or any later version**"，
  因此可合法地按 GPL v3 使用；本仓库沿用 GPL v3。
- **`VMXNet-1.3.I.bs/VMXNet/vmxnet-only.tar.gz`**：这是 VMware 提供的 Linux 原始驱动源码，
  **并非 GPL 授权**，按其自身许可分发；本仓库仅原样保留作参考，不声称其为 GPL。
- **本文档、调试脚本与补丁分析**：© 本仓库贡献者，采用 GPL v3。

上游 Jens Heise 的 README 原文与版权声明完整保留在 `VMXNet-1.3.I.bs/VMXNet/README`，未作删改。

本文档为调试过程记录，供后来者（"以俟君子"）参考，避免重复踩坑。

**核心经验**：① 不要在 panic 后用 GDB 读现场（mini-monitor 会覆盖）；
② 硬件断点在这套 VMware stub 上不可靠，会锁死 guest；
③ 遇到内核态虚表调用崩溃时，先判断是不是 ABI 不匹配——二进制补丁救不了 ABI。

---

## 9. AI 辅助声明（请读者辨别）

本仓库的**文档与调试脚本有 AI 辅助生成/改写的痕迹**，请读者加以辨别：

- 本 README（中英两版）、许可说明、警示文字由 AI 协助撰写与整理。
- GDB RSP 调试脚本（`gdbstub.py`、`gdbstack.py`、`gdbprobe.py`、`strict_mem.py`、`grab_now.py`、
  `eip_monitor.py` 等）、部分二进制补丁（v10/v11）及反汇编分析由 AI 协助编写和推算。
- **所有实测结论、地址、校验值、崩溃现象均由人在真实 Rhapsody DR1 环境中操作验证**，
  并非 AI 凭空推断；但文字表述、分析判断中可能含有 AI 的错误或夸大之处，
  请以实际复现结果为准，对关键数字和结论保持独立核实。
- 上游 Jens Heise 的驱动源码保持原样，未由 AI 改写。

声明目的：保持透明，避免读者误以为全部内容均为人工一手撰写。
