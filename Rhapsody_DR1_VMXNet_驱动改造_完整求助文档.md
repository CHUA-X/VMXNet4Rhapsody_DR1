# Rhapsody DR1 (x86) 在 VMware 上的 VMXNet 网卡驱动改造 — 完整探索记录与求助

> 本文档记录一次持续数日的底层驱动调试全过程，目标是让 1997 年的 Apple Rhapsody DR1 (x86)
> 在 VMware Workstation 上通过 VMXNet 虚拟网卡实现网络通信。
> 目前进展：**驱动已能成功加载并注册 en0，`ifconfig -a` 可见；但 `ifconfig en0 up` 会引发
> 内核完全冻结（非 panic，是所有中断停止的硬死锁）。**
> 寻求对 NeXTSTEP / OPENSTEP DriverKit、Mach 2.5、VMware 虚拟中断模型有经验的开发者帮助。

---

## 一、背景与环境

### 1.1 目标系统

| 项目 | 内容 |
|---|---|
| 操作系统 | Apple Rhapsody DR1 (x86)，Developer Release 1，1997 年 |
| 内核 | Mach 2.5 + 早期 DriverKit（**不是** Darwin/IOKit，**不是** Linux） |
| 宿主 | Windows 11/10 |
| 目标虚拟机 | VMware Workstation Pro |
| 目标网卡 | VMware VMXNet（原生 `0x15AD:0x0720`）或 vlance（`0x1022:0x2000`，AMD PCnet32） |
| 对照环境 | 86Box + DEC 21140 (Tulip) PCI 网卡，**已能正常联网** |

### 1.2 驱动源码

- 来源：`VMXNet-1.3.I.bs.tar`，解包于 `VMXNet-1.3.I.bs/VMXNet/`
- 主文件：`VMXNet_reloc.tproj/VMXNet.m`，约 1260 行，版本 1.4（2005–2007，Jens Heise）
- 授权：GPLv2+
- 性质：从 Linux vmxnet2 驱动移植而来的 **Objective-C DriverKit 内核驱动**
- 结构：Mach-O `MH_PRELOAD`，i386，含 `__TEXT`/`__DATA`/`__OBJC`/`Loaded Server` 四段

### 1.3 关键约束（踩过的坑）

1. **绝不能套用现代 Linux/macOS 驱动模型**。Rhapsody DR1 只能用 NeXTSTEP/OPENSTEP 遗留 API
   （`vm_allocate`、IODKit 底层接口、`IOEthernet`/`IONetworkDeviceMethods` 等）。
2. 编译器是 DR1 自带的 `cc`（gcc 2.7.2.1）与 `kl_ld`（shell 脚本封装的 `ld -r -preload`）。
3. `cc` 默认带 `-dynamic -fPIC`，会产生 `__picsymbol_stub` 导致 `kl_com_add()` 失败；
   必须加 `-static`。
4. `net.h` 里的 `u_int64_t` 与 DR1 头文件冲突；`kernserv/prototypes.h` 会让 cc1obj 崩溃；
   `kern/lock.h` 与 `driverkit/i386/ioPorts.h` 需要本地 shim。
5. 工具的字节序/数值显示容易误读：DR1 的 `hexdump -x` 输出是 **小端 16-bit word**，
   例如文件字节 `8b 45 08 c3` 显示为 `458b c308`。位图字体下 `8/0`、`8/6` 极易混淆。
   **校验版本请用 BSD `sum`**，不要用 hexdump 目视。
6. 文件系统曾经损坏（fsck 报 `FREE BLK COUNT WRONG`、`BLK(S) MISSING IN BIT MAPS`、
   `LINK COUNT DIR ... SHOULD BE`），导致大量"改了配置却没生效"的假象。
7. 修改 `.config` 下的文件前必须 `chmod +w`：tar 解包后 `Default.table` 权限是 `-r--r--r--`（444）。
8. DR1 的 shell 是 **csh**：`2>/dev/null` 会被当成文件名，应改用 `|&` 或直接不重定向。

---

## 二、探索时间线（总览表）

| 日期/阶段 | 关键动作 | 结果 |
|---|---|---|
| 12-04 | 从 86Box 的 DR1 软盘中切出 VMXNet 供应商二进制 `VMXNet_driver.mach-o`（39696 B） | 获得可对照的"原厂基线" |
| 12-04 | 搭建 DR1→宿主机 FTP 上传通道（pyftpdlib，`-n 10.0.2.2` 修正 PASV） | 源码/二进制可双向传输 |
| 12-04 | VMware 上捕获首次 Kernel Panic 截图，用 EIP 符号化定位到 `setMulticastList:` | 找到第一个崩溃点 |
| 12-04 | 手工二进制补丁 v1：`0x197c: 0x55→0xC3`（短路 `setMulticastList`） | Panic 消失，但出现 `ifconfig up` 卡顿（当时误判为 performCommand 缺失） |
| 12-05 | 解决编译链三层问题：PIC桩 → 命名钩子类缺失 → ObjC module 数量不对 | 能在 DR1 内编译出可链接驱动 |
| 12-05 | 解决 `Loaded Server @0x8000` 无法加载：用 `-O2` + 裁字符串 + 手工紧凑重排到 `@0x6000` | 编译产物可被 `kl_com_add` 接受（当时以为） |
| 12-07 | 大量截图排查：卡在声卡后、无 en0、V/W 字形误判、`Default.table` 重复 Server Name 等 | 多为误报，路径与配置实际正确 |
| 12-07 | 发现 `__TEXT` 段 `0x1a98+0x56a=0x2002`，**超 2 字节**导致段扩张到 0x4000 | 解释"紧凑重排"为何必要 |
| 12-07 | 86Box 加 PCnet32 网卡试图用 telnet 调试 | 失败：86Box 无 VMware morph 扩展，VMXNet probe 走不到 morph |
| 12-08 上午 | 回到原厂二进制 + v1 补丁，验证能加载出 en0 | **重大突破** |
| 12-08 上午 | 单用户模式把 `VMXNet.config` 目录改名 → 系统正常进 GUI | 证明卡死唯一来源是驱动自动加载 |
| 12-08 上午 | GUI 内手动 `driverLoader D=VMXNet v` → **en0 出现且系统不卡** | 证明驱动本体完全正常 |
| 12-08 上午 | `ifconfig en0 ... up` → **内核完全冻结** | 定位到最后一道墙 |
| 12-08 上午 | 反汇编定位 `open`/`close`/`resetAndEnable`，做 v2a/v2b/v3/v5 补丁并逐个验证 | 全部无效 |
| 12-08 10:20 | 最终分析：死锁在 DriverKit 基类方法 `enableAllInterrupts` / `setRunning:` | 二进制补丁无法触及，到此为止 |

---

## 三、关键技术发现（按主题）

### 3.1 PCI ID 与网卡选择

| 网卡 | PCI ID | 说明 |
|---|---|---|
| VMware 原生 VMXNet | `0x15AD:0x0720` | 驱动识别表原生支持 |
| VMware vlance | `0x1022:0x2000` | AMD PCnet32，驱动通过 morph 机制支持 |
| VMware e1000 | `0x8086:0x100F` | 82545EM 千兆，DR1 自带的 82557 驱动只认 `0x8086:0x1229`（8255x 百兆），**不匹配** |
| 86Box Tulip | DEC 21140 | DR1 自带驱动，已能用，但与 VMware 无关 |

驱动的 `Auto Detect IDs = "0x072015ad 0x20001022"`（注意是 device 在前、vendor 在后的字符串顺序）。

### 3.2 加载路径（已用 `cp ... are identical` 证实是同一目录）

```
/usr/Devices/VMXNet.config/VMXNet_reloc
  → /private/Devices/  (符号链接)
  → /private/Drivers/i386/VMXNet.config/VMXNet_reloc
```

### 3.3 驱动加载机制的重要纠正

- **改 `Default.table` 的 `Active Drivers` 无效**：移除 VMXNet 后驱动仍被加载。
- **改 `Auto Detect IDs` 为 `0x00000000` 无效**：驱动仍被加载。
- **唯一有效手段**：把整个 `VMXNet.config` 目录改名。说明 ConfigServer 是按
  **驱动配置目录的存在性** 来枚举加载的，这两个 table 字段不控制加载。

### 3.4 Mach-O 结构对比（原厂 39696 vs 重编译 41140/49332）

| 段 | 原厂驱动 | DR1 现场编译产物 |
|---|---|---|
| `__TEXT` | vmaddr=0x0, vmsize=0x2000, initprot=5, nsects=2 | 同（但 `__cstring` 超 2 字节时会扩张到 0x4000） |
| `__DATA` | vm=0x2000, initprot=7, nsects=2（含 `__bss`） | vm=0x2000, initprot=7, nsects=1（无 `__bss`） |
| `__OBJC` | vm=0x4000, initprot=7, nsects=18 | vm=0x4000, initprot=3, nsects=20 |
| `Loaded Server` | vm=0x6000, initprot=7 | vm=0x6000, initprot=3 |
| `LC_SYMTAB` | symoff=0x9624, nsyms=46, strsize=708 | symoff=0x96d8, nsyms=58, strsize=1828 |

段命令布局（现场产物）：`0x1C(__TEXT,+0xC0)` → `0xDC(__DATA,+0x7C)` →
`0x158(__OBJC,+0x588)` → `0x6E0(Loaded Server,+0x148)` → `0x828(SYMTAB)` →
`0x840(DYSYMTAB)` → `0x890` 结束。`initprot` 位于每段命令 `+44 (0x2C)`。

**重编译路线最终失败**：即使把段布局、`initprot`、`Server Version`（=2，匹配 `KS_VERSION`）、
`Server Name`、`Instance Var` 全部对齐原厂，`kl_com_add()` 仍静默拒绝加载。原因分析到
`scattered relocation`、`__symbols` 指针、`objc_symtab` 结构等层面，最终放弃。

### 3.5 `kl_ld` 的隐藏依赖

`kl_ld` 是 shell 脚本，依赖 `NEXT_ROOT` 读取
`$NEXT_ROOT/NextLibrary/Frameworks/System.framework/Headers/kernserv/kern_server_types.h`
中的 `KS_VERSION`，并把它写入 `Loaded Server.Server Version` 段。
若读不到则 fallback 为 `version=1`。原厂驱动的该字节是 `b'2'`。

### 3.6 Objective-C 方法表解析结果（原厂驱动）

用 capstone + 手工解析 `objc_method_list`（8 字节头 + 每条 12 字节 `name/types/imp`）得到：

| 方法 | 类型 | 文件偏移 |
|---|---|---|
| `setMulticastList:` | `v9@8:12c16` | 0x197c |
| `enablePromiscuousMode` | `c8@8:12` | 0x1904 |
| `disablePromiscuousMode` | `v8@8:12` | 0x1944 |
| `enableMulticastMode` | `c8@8:12` | 0x1a8c |
| `disableMulticastMode` | `v8@8:12` | 0x1adc |
| `addMulticastAddress:` / `removeMulticastAddress:` | `v12...` | 0x1b28 / 0x1ba8 |
| `resetAndEnable:` | `c9@8:12c16` | 0x12e4 |
| `initRing`（category） | — | 0x1cf8 |
| `open` / `close`（category） | `@8@8:12` | 0x1c2c / 0x209c |

`__message_refs` 全部 selector（0x422c–0x42b0）：
`alloc, initFromDeviceDescription:, setName:, getPCIConfigSpace:withDeviceDescription:,
name, stringFromReturn:, free, setPortRangeList:num:, setInterruptList:num:,
getPCIConfigData:atRegister:withDeviceDescription:, setPCIConfigData:atRegister:...,
resetAndEnable:, initWithMaxCount:, attachToNetworkWithAddress:, close,
disableAllInterrupts, setRunning:, open, enableAllInterrupts, incrementInputErrors,
handleInputPacket:extra:, isRunning, count, dequeue, transmit:, receivePackets,
checkTxQueue, enqueue:, doTransmit::, setRelativeTimeout:, setMulticastList:,
initRing, incrementOutputPackets, clearTimeout`

### 3.7 `resetAndEnable:` 的反汇编调用链（关键）

```
0x12f4  disableAllInterrupts        ← DriverKit 基类方法
0x1304  cmp [ebx+0x174], 0
0x130d  cmp byte [eax+0x220], 0
0x131c  close                        ← 已短路
0x132c  open                         ← 已短路（v3）
0x1342  enableAllInterrupts          ← DriverKit 基类方法（嫌疑最大）
0x1358  setRunning:                  ← DriverKit 基类方法
```

`close` 内部有原地自旋：`0x20d8: cmp dword [ecx], 0` / `0x20db: jne 0x20d8`，
以及 `push 0x2710`（10000 次）的硬件状态轮询。

`initRing` 内有两个有界循环（`0x1e96: ja 0x1dbc`、`0x1f66: ja 0x1f20`），
由 `numRxBuffers=(100*64)=6400` 控制，不是无限循环。

### 3.8 二进制补丁版本汇总（均为 39696 字节原厂基线）

| 版本 | `sum` 校验 | 差异字节数 | 内容 | 结果 |
|---|---|---|---|---|
| 原厂 | `28718 39` | 0 | 无补丁 | 配置网络时 panic |
| v1 | — | 1 | `0x197c: 55→C3`（`setMulticastList`） | **en0 出现、panic 消除**；up 卡死 |
| v2a | — | 17 | v1 + 6 个 multicast/promiscuous 方法短路 | up 仍卡死 |
| v2b | — | 23 | v2a + `resetAndEnable` 等 | up 仍卡死 |
| v3 | `30563 39` | 29 | v2a + `open@0x1c2c`/`close@0x209c` 改 `8B 45 08 C3`（返回 self） | **已确认正确落盘**，up 仍卡死 |
| v5 | `19636 39` | 11 | v1 + open/close 短路 + `0x20d8` 自旋改 NOP（该偏移实际是 cmp，改错了） | 未测试 |
| 早期重编译 | `53067 49` | — | 49332 字节，`kl_ld` 产物 | 无法加载 |

v3 落盘已用两种方式交叉确认：
- `sum` = `30563 39`
- `hexdump -s 0x1c2c -n 4 -x` = `458b c308`（小端 word）= 字节 `8b 45 08 c3`

---

## 四、当前状态（精确到命令输出）

### 4.1 驱动加载成功

在单用户模式把 `VMXNet.config` 改名为 `VMXNet.config.off` 后正常进 GUI（无 en0、不卡），
再改回目录名、**不重启**，手动加载：

```
# /usr/sbin/driverLoader D=VMXNet v
Loading /usr/Devices/VMXNet.config/VMXNet_reloc for driver VMXNet
No Instance file for VMXNet.instance 0/1
```

```
# ifconfig -a
lo0: flags=8009<UP,LOOPBACK,MULTICAST>
        inet 127.0.0.1 netmask 0xff000000
en0: flags=8822<BROADCAST,NOTRAILERS,SIMPLEX,MULTICAST>
```

**系统活着，无 panic，en0 存在但没有 UP 和 IP。**

### 4.2 致命操作

```
# ifconfig en0 192.168.200.15 netmask 0xffffff00 up
```

**立即内核冻结**：整个 GUI 停止响应，鼠标不动，键盘大写锁定/Scroll Lock 灯熄灭，
再按这两个键灯也无反应，Ctrl+C 完全无效。注意这是在**手动加载**的场景下发生的，
不依赖 ConfigServer 自动配置，因此排除了启动脚本的因素。

### 4.3 启动时如果让驱动自动加载

启动日志走到：

```
VMXNet: Found vmxnet/PCI at 0x2004, irq 11
VMXNet (vmxnet): numRxBuffers=(100*64) numTxBuffers=(100*64) driverDataSize 9000
Registering: en0
en0: Ethernet address 00:0c:29:34:64:6c
configuring network
VMXNet: vmxnet_init_ring: offset=9800 length=9000
Warning: skipped setting tape block size
Network interfaces: en0      ← 停在这里，永久冻结
```

### 4.4 网络配置事实

- VMware NAT 网段：`192.168.200.0/24`，网关 `192.168.200.2`
- 桥接模式：家用光猫网段（曾试 `192.168.1.153`）
- 早期误用 `10.0.2.15`（那是 86Box SLiRP 的地址，VMware 下无效）——已纠正

---

## 五、已排除的方向（避免重复劳动）

| 方向 | 排除依据 |
|---|---|
| 网卡硬件不兼容 | 驱动 probe 成功，`Found vmxnet/PCI at 0x2004, irq 11` |
| PCI 枚举问题 | `dmesg` 显示 `Found PCI 2.1 device: ID=0x20001022` 正常 |
| 驱动目录/路径错误 | `/usr/Devices` → `/private/Devices` → `Drivers/i386` 同一目录，`cp` 报 identical |
| `Default.table` 配置错误 | 与官方源码包逐字节一致，`Active Drivers` 含 VMXNet |
| `Server Name` 重复 | 官方原版就是两处，非问题 |
| `Auto Detect IDs` 错误 | 改成 `0x00000000` 驱动仍加载（不靠这个字段） |
| `kl_com_add` 加载失败 | 手动加载成功、en0 出现；运行时报 failed 是"已加载"的假象 |
| `setMulticastList` panic | v1 补丁已消除（启动日志无 trap） |
| `performCommand` 缺失 | 原厂二进制里根本没有 `performCommand`/`getDriverCmd`/`DriverCmd` 选择器，旧假设作废 |
| initprot / Server Version / 段布局 | 逐项对齐原厂后仍失败 |
| `open`/`close` 硬件轮询 | v3 短路二者并确认落盘后，up 仍冻结 |
| multicast/promiscuous 系列方法 | v2a/v2b 短路全部后仍冻结 |
| ACPI/xAPIC | 与加载和冻结无关，未启用 |
| e1000 换硬件 | 驱动 ID 不匹配（`8086:100F` vs `8086:1229`），且需重写驱动 |
| 用户态等待/DHCP 超时 | 等待 5 分钟无变化；键盘灯熄灭证明中断全部停止 |

---

## 六、核心未解问题

**`ifconfig en0 up` 究竟触发了哪条路径，导致内核完全冻结（所有中断停止）？**

已知：

1. 驱动本体加载、probe、注册 en0 全部正常。
2. 冻结发生在 `ifconfig up`，不涉及启动脚本。
3. 短路驱动侧 `open`、`close`、全部 multicast 方法均无效。
4. `resetAndEnable:` 会调用 `disableAllInterrupts` → `close` → `open` →
   **`enableAllInterrupts`** → **`setRunning:`**。
5. 后两个是 **DriverKit 基类方法**，不在我们的驱动二进制里，无法通过补丁短路。

推测（尚未证实）：

- **假设 A**：`enableAllInterrupts` 在 VMware 的虚拟 PIC/IOAPIC 上注册中断时挂起。
  Rhapsody DR1 的 DriverKit 是 1997 年的实现，可能不兼容 VMware 的虚拟中断控制器
  （尤其是 IOAPIC / 电平触发中断）。
- **假设 B**：`setRunning:` 触发 DriverKit 的 IONetworkDeviceMethods 某个状态机，
  等待一个永远不会到达的中断/事件。
- **假设 C**：驱动注册的中断 handler（`getHandler:level:argument:forInterrupt:`）在
  IRQ 11 上收到 VMware 的中断后进入死循环。注意 en0 的 flags 里有 `SIMPLEX`。

---

## 七、请求帮助的具体问题

如果你熟悉 NeXTSTEP/OPENSTEP DriverKit、Mach 2.5 或 VMware 虚拟硬件，以下任一线索都有价值：

1. **`enableAllInterrupts` / `setRunning:` 在 DR1 DriverKit 里的实现细节**是什么？
   它们是否会做阻塞等待？有没有已知的 VMware 兼容性问题？
2. 有没有办法在 DR1 上**禁用某个驱动的中断注册**，但仍让它能 `ifconfig up`？
3. Rhapsody DR1 的 `IOEthernet` 子类，要做 `ifconfig up` 至少必须实现哪些方法？
   原厂 VMXNet 只实现了上面列出的那些 selector，是否缺少必要的 `setFlags`/`ioctl` 钩子？
4. 是否有工具能在这种**硬死锁**（无串口、无网络、键盘灯都熄灭）状态下拿到 EIP/调用栈？
   VMware Workstation 是否支持 GDB stub 连guest，以便冻结时附加？
5. 有没有已知成功案例：Rhapsody DR1 在 VMware 上用任何网卡实现过 `ifconfig up`？
   如果有，用的是哪款虚拟网卡、哪个驱动？
6. 是否值得尝试**修改 VMware 的 `.vmx`**（例如 `apic.xapic.enable = "FALSE"`、
   强制 `vlance` 的 IRQ 不是 11、关 IOAPIC）来规避中断注册死锁？

---

## 八、附录

### 8.1 关键文件清单（宿主机 `C:\Users\CHUA某人\Desktop\VMXNet\`）

| 文件 | 说明 |
|---|---|
| `VMXNet_driver.mach-o` | 原厂供应商二进制，39696 B，`sum=28718 39` |
| `VMXNet_v3` / `VMXNet_v3.img` | v3 补丁驱动与软盘，`sum=30563 39` |
| `VMXNet_v5` / `VMXNet_v5.img` | v5 补丁驱动与软盘，`sum=19636 39` |
| `VMXNet_final_reloc` | 早期重编译产物，49332 B，`sum=53067 49` |
| `VMXNet-1.3.I.bs/VMXNet/VMXNet_reloc.tproj/VMXNet.m` | 完整驱动源码 |
| `build_diag/` | DR1 内编译用的源码 + 头文件 + shim + `build.sh` |
| `dr1term.py` | 完整的 TELNET 客户端（处理 TERMINAL_TYPE/NAWS/LINEMODE 协商） |
| `VMXNet_*` 大量 `.img` | 各阶段驱动/源码软盘（裸 tar，1.44 MB） |

### 8.2 调试命令速查

```sh
# 版本校验（最可靠）
sum /private/Drivers/i386/VMXNet.config/VMXNet_reloc

# 加载与检查
/usr/sbin/driverLoader D=VMXNet v
ifconfig -a
dmesg | grep -i vmxnet

# 单用户模式恢复（驱目录移走）
mount -w /
cd /private/Drivers/i386
mv VMXNet.config VMXNet.config.off
sync; sync; sync
reboot

# 软盘操作（裸 tar，注意 Workspace 弹窗要点 Eject，绝不能点 Initialize）
tar -tvf /dev/rfd0b
tar -xf /dev/rfd0b

# 宿主机 FTP 服务（供 DR1 上传文件）
python -m pyftpdlib -i 127.0.0.1 -p 8022 -u dr1 -P dr1pass -w \
  -d "C:\Users\CHUA某人\Desktop\VMXNet" -n 10.0.2.2 -r 60000-60100
```

### 8.3 86Box 对照环境（已可用）

```
网卡：DEC 21140 (Tulip)，SLiRP
DR1 IP：10.0.2.15，网关：10.0.2.2
Telnet：宿主 127.0.0.1:2323 → DR1:23
FTP：宿主 127.0.0.1:2121 → DR1:21
状态：网络已通，telnet/FTP 可正常用于调试
```

---

## 九、结论

这不是一个"驱动没写好"的普通 bug。证据显示：

- 驱动能加载、能 probe、能注册接口；
- 死锁发生在 `ifconfig up` 触发的 **DriverKit 基类中断/状态机路径**；
- 这条路径不在可修改的驱动二进制内。

如果没有人对 1997 年的 DriverKit 与 VMware 虚拟中断模型有深入了解，
继续投入的边际收益已经很低。在 86Box + Tulip 上，DR1 的网络功能已完全可用。

**任何关于第 7 节六个问题的回答，都可能让 VMware 这条路重新走通。感谢任何帮助。**
