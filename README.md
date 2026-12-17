# VMware VMXNet 驱动 — Rhapsody DR1 (x86)

[English](README.en.md) · 中文

> ✅ 已在真实 Apple Rhapsody DR1 (x86) 上验证：VMware VMXNet 网卡识别、配 IP 后
> `ping`（含公网 8.8.8.8）0% 丢包、DNS 正常。成品可直接安装。

本仓库提供让 **Rhapsody DR1** 在 VMware 下使用 **VMXNet** 虚拟网卡联网的完整驱动：
可安装的 `.config` bundle、源码、DR1 原生构建脚本、软盘镜像，以及证明"源码逻辑无需改动"
的原始编译证据。

## 目录

```
VMXNet.config/           可直接安装的驱动 bundle（成品）
  VMXNet_reloc           内核可加载模块  sum 28891 49
  VMXNet                 bundle 可执行文件
  Default.table
  English.lproj/Localizable.strings
src/                     构建用源码 + 头文件 + 两个 DR1 环境 shim
  kern/lock.h             DR1 光盘缺该头文件的补丁
  sys/kernel.h            注释掉与 time.h 冲突的 time 声明
build.sh                 一键构建脚本
build/kld_dr1.sh         修正版 kl_ld
DR1_VMXNet.img           1.44MB 软盘镜像，含 VMXNet.config/
proof/                   原汁原味上游源码直编的证据（见下）
tools/                   与 DR1 通信/传文件的工具
```

## 安装

把 `DR1_VMXNet.img` 挂到虚拟机软驱，或把 `VMXNet.config/` 拷进驱动目录：

```sh
cd /private/Devices            # 真实路径 /private/Drivers/i386
cp -r <软盘>/VMXNet.config .
sync
reboot
```

开机后（接口名 `en0`）：

```sh
ifconfig en0 192.168.200.15 netmask 0xffffff00 up
route add default 192.168.200.2
ping 192.168.200.2
```

> 若开机出现 `Server is not responding. Continue without network?`，输入 `y` 继续，
> 再手动 `ifconfig` —— 启动网络配置脚本超时，与驱动无关。

硬件：VMware VMXNet（`0x15AD:0x0720`），NAT `192.168.200.0/24`。

## 从源码构建

需要一张 **Rhapsody DR1 安装光盘**（原生工具链 + 正确 ABI 头文件）：

```
/Rhapsody_Dev/bin/{cc, ld, strip, otool, ...}
/Rhapsody_Dev/lib/i386/{cc1obj, cpp-precomp, specs}
/Rhapsody_Dev/NextLibrary/Frameworks/System.framework/Versions/B/Headers/
```

在挂了 DR1 光盘的机器上：

```sh
csh build.sh      # 产出完整 VMXNet.config/，并打印 sum
```

VMXNet 上游源码有两处 DR1 光盘的环境缺口，`build.sh` 靠 `src/kern/`、`src/sys/` 里的 shim
自动解决（见下"源码无需改动"）。

## 为什么早期会失败（根因）

与 E1000 驱动同源：早期用 **OPENSTEP 4.2 头文件**编译，跑在 DR1 上一配网络就 panic
（`Failed instruction exception (2, d.0)`）。DR1 的 `IOEthernet` 比 4.2 多一个
`struct arpcom en_arpcom` 实例变量，子类字段偏移错位，内核虚表调用跳到垃圾地址。
工具链其实一直在 DR1 安装光盘上，早期"缺 Developer Tools"的判断是错的。

## 证明：源码逻辑无需改动

`proof/original-src/` 是上游 Jens Heise VMXNet 1.4 的源码。只做了两类**非逻辑**处理就编译成功：

1. CRLF → LF 行尾规范化（原始源码是 CRLF，`\` 续行符会触发 `stray '\'`）
2. 两个 DR1 光盘头文件环境补丁：`kern/lock.h`（光盘缺失）、`sys/kernel.h` 的 `time` 冲突

```
原版源码（逻辑零改动）→ sum 28891 49 → 在 DR1 上验证正常工作
```

这个 sum 与成品 `VMXNet.config/` 中的 reloc 完全相同——说明早期对 VMXNet 做的各种
"改造"最终产物与原版一致，确实是多余的。**问题从来不在驱动代码，而在编译工具链/头文件 ABI。**

## 构建环境

理论可编译平台：NEXTSTEP 3.3 及以上 x86 NeXTSTEP / OPENSTEP / Rhapsody 系列；
推荐 OPENSTEP 4.2、Rhapsody DR1/DR2。必须用 DR1 光盘头文件，不能用宿主的 4.2 布局头文件。

## 致谢与许可

驱动源码 © Jens Heise (2005–2007)，基于 Linux `vmxnet2` 移植，原授权 GPL v2 或更新版本，
本仓库按 GPL v3 使用。上游版权声明保留。构建脚本与文档 © 本仓库贡献者，GPL v3。
完整条款见 [LICENSE](LICENSE)，分层许可说明见 [NOTICE](NOTICE)。
