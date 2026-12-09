# Rhapsody DR1 (x86) Network Driver Reverse-Engineering Notes

# The whole aid is[here](./VMXNet/Rhapsody_DR1_VMXNet驱动改造_完整求助文档.md)

> ## ⚠️ STATUS: WORK IN PROGRESS — NOT FUNCTIONAL
>
> **This project did not succeed.** If you are looking for a driver that makes Rhapsody DR1
> network under VMware, **there is nothing usable here — stop, do not waste your time**.
> This repository is only a debugging archive of a failed attempt, so future readers can avoid
> the same dead ends. Tested conclusion: **VMware VMXNet cannot network on DR1** (ABI incompatibility).
> The working solution is **86Box + DEC 21140 (Tulip)** (see Conclusion).
>
> The patch disks `VMXNet_v*.img` are all experimental; **none of them can actually transmit packets**.
> Do not download them as a working driver.

> A complete debugging record: an attempt to make Apple Rhapsody DR1 (x86, Mach 2.5 / DriverKit, 1997)
> achieve stable networking through the VMware VMXNet adapter in VMware Workstation.
>
> **Final verdict: this path is a dead end.** The driver can register `en0` and bring the interface up,
> but the moment a real packet is transmitted it triggers a kernel-mode
> `Failed instruction exception (2, d.0)`. The crash occurs inside a DriverKit / kernel network-stack
> Objective-C vtable call — **not in the driver code itself** — and is unreachable by binary patching.
> The working networking solution is **86Box + DEC 21140 (Tulip)** (see Conclusion).

---

## 1. Goal and Environment

| Item | Value |
|---|---|
| Goal | DR1 x86 recognizes `en0`, `ifconfig up` does not deadlock, ping works |
| Host | Windows |
| Guest | Apple Rhapsody DR1 (x86), Mach 2.5 kernel + early DriverKit |
| VMware NIC | `vmxnet` (`0x15AD:0x0720`) / `vlance` = AMD PCnet32 (`0x1022:0x2000`) |
| Network | VMware NAT `192.168.200.0/24`, DR1 `192.168.200.15`, gateway `192.168.200.2` |
| Reference setup | 86Box + `[PCI] DEC 21140 (Tulip)` + SLiRP, DR1 `10.0.2.15` |

**Hard constraint**: Rhapsody DR1 is a half-finished system based on Mach 2.5 and early DriverKit.
**Never apply modern Linux or macOS (Darwin / IOKit) driver models.** Analysis must follow
NeXTSTEP / OPENSTEP legacy APIs (`vm_allocate`, low-level IODKit interfaces).

---

## 2. Driver Source

- `VMXNet-1.3.I.bs.tar`: complete source package (**kept**), unpacked into `VMXNet-1.3.I.bs/`.
- Main implementation: `VMXNet-1.3.I.bs/VMXNet/VMXNet_reloc.tproj/VMXNet.m`, ~1260 lines,
  labeled version 1.4, by Jens Heise (2005–2007), ported from the Linux `vmxnet2` driver, GPLv2+.
- The author's README states plainly: this is a **third-party port for NeXT / OPENSTEP**,
  "never intended for public release, sparsely documented".
- **No PCnet32 / VMXNet driver was ever compiled specifically for Rhapsody DR1.** DR1 and DR2 share
  the same binary.
- `VMXNet-1.1.tar` (**kept**) unpacks to a `VMXNet_reloc` **byte-for-byte identical** to the
  original binary in use (`sum 28718 39`, 0 diff bytes) — so the "1.1 is the compatible one"
  hypothesis is disproved; the community-validated 1.1 build was in use all along.

---

## 3. Full Timeline

### Phase 1 — VMware + VMXNet, repeated kernel panics
- Configuring the network immediately trapped: `Failed instruction exception (2, d.0)` (x86 invalid opcode).
- Crash stage: while configuring the interface, reading/writing PCI config space, enabling bus mastering.
- Early clues: OPENSTEP PCnet32 driver has a known issue of temporarily disabling PCI bus mastering
  before chip init; DR1 has very low tolerance for memory boundaries (>192MB) and DMA allocation.

### Phase 2 — Debug and file-transfer channels
- **Telnet (primary debug channel)**: `telnet 127.0.0.1 2323` → DR1 terminal, for live printf/IOLog.
- **FTP export**: DR1 acts as FTP client connecting out to the host. Host runs pyftpdlib:
  ```
  python -m pyftpdlib -i 127.0.0.1 -p 8022 -u dr1 -P dr1pass -w \
    -d "C:\Users\CHUA某人\Desktop\VMXNet" -n 10.0.2.2 -r 60000-60100
  ```
  Key flag `-n 10.0.2.2`: forces PASV replies to advertise a guest-visible address, otherwise DR1
  connects back to itself. DR1 must use `passive` mode (across SLiRP NAT). Old port-8021 service had
  this bug and was abandoned.
- **Parallel-port debug abandoned**: `/dev/pp0` returned "Operation not supported by device".
- **86Box as build/reference chain**: VMware and QEMU were dropped for insufficient hardware emulation
  compatibility.

### Phase 3 — Binary patch iterations (v1 → v11)
All `sum` values below are from the **`sum` command run inside DR1** (different algorithm from host).

| Version | Key change | Result |
|---|---|---|
| stock | — | panic on network config |
| v1 | short-circuit `setMulticastList` (`0x197c:55→C3`) | `en0` appears, but `ifconfig up` deadlocks |
| v6 | short-circuit `doTransmit` | interface UP + IP, but ping fully lost |
| v7/v8 | keep TX, NOP the 19-byte TX lock | `unexpected kernel trap` |
| v9 | v1 + short-circuit `close` (`0x209c:55→C3`) | still deadlocks |
| v10 | v9 + NOP `0x16d0–0x16e2` all 19 bytes | kernel trap (**caused by patch itself**: destroyed eax/flags) |
| **v11** | v9 + NOP only the two simple_lock back-edges (4 bytes) | panic gone, but real TX still kernel-traps |

v11 lock bytes (file offset `0x16d0`, patch confirmed applied):
```
83 3a 00 90 90 b8 01 00 00 00 87 02 83 f0 01 85 c0 90 90
```

### Phase 4 — GDB stub debugging (key findings and traps)
- `.vmx`: `debugStub.listen.guest32 = "TRUE"`, `debugStub.hideBreakpoints = "TRUE"`, port 8832.
- Fixed the custom RSP client's ACK handling, packet desync, and the need to sync with `g` first
  (scripts kept).
- **Trap 1**: after panic the guest enters the mini-monitor (`0xc025edf5` keyboard-wait loop);
  the real trap scene is overwritten, and `?` returns the monitor's EIP, not the faulting instruction.
- **Trap 2**: hardware breakpoint `Z0` returns `OK`, but `z0` deletion is unreliable;
  a leftover breakpoint makes the guest halt every time it executes that address, the stub stops
  answering, and the VM must be force-killed. The "set a hardware breakpoint on `call eax` to catch
  eax" approach was therefore abandoned.
- **Valid data**: mini-monitor backtrace (`called by` return addresses):
  ```
  v10: 1750bf / 1ccaaf / 1c1c1e / 1c1884
  v11: 1e3605 / 11b7c0 / 12087f
  ```
  With the `c0` prefix these all fall in `0xc01xxxxx–0xc01cxxxx` (kernel code segment),
  **none in the driver's code region `0xd1exxxxx`**.

### Phase 5 — Replacement-driver research (Phase B, exhausted)
- Systematic research confirmed: no driver was ever compiled specifically for DR1; community guides
  even recommend selecting "No Internet" during DR2 install and not configuring a NIC — this driver
  has never worked for networking in the community either.
- Compared the `VMXNet-1.1.tar` build with the binary in use: byte-identical, version hypothesis rejected.
- Conclusion: nothing left to find.

---

## 4. Decisive Conclusion

Disassembly near the crash point (kernel `0xc0120870`):

```
8b 55 ec    mov  edx, [ebp-0x14]
52          push edx
57          push edi
8b 55 08    mov  edx, [ebp+0x8]
8b 42 68    mov  eax, [edx+0x68]    ; fetch function pointer from object +0x68
ff d0       call eax                ; Objective-C / DriverKit vtable call
```

This is the classic Objective-C message-dispatch / DriverKit vtable-call pattern: fetch a function
pointer from the object structure, then call it indirectly. The driver was compiled against a newer
OPENSTEP ObjC ABI (`__class` structure size 0x78), inconsistent with what DR1's DriverKit base classes
expect, producing an invalid vtable pointer → invalid instruction.

**This is an ABI / DriverKit version incompatibility in the kernel base classes — unreachable by
binary patching.**

---

## 5. Working Solution (adopted)

**86Box + DEC 21140 (Tulip)**: networking works; Telnet/FTP debug channels are all available.
- DR1 IP `10.0.2.15`, SLiRP gateway `10.0.2.2`
- Telnet forward `127.0.0.1:2323 → 23`, FTP `127.0.0.1:2121 → 21`
- See the kept `86box_*` files for serial passthrough source and config.

VMware VMXNet is archived as "pursued to exhaustion, limited by driver ABI".

---

## 6. File Index (kept files)

| File | Purpose |
|---|---|
| `VMXNet-1.3.I.bs.tar` / `VMXNet-1.3.I.bs/` | Complete driver source |
| `VMXNet-1.1.tar` | Community 1.1 build, for version comparison |
| `VMXNet_driver.mach-o` | Stock baseline binary (`sum 28718 39`) |
| `VMXNet_final_src.m` / `VMXNet_hooks.m` / `VMXNet_instance_append.m` | Source-level modification attempts |
| `VMXNet_v*.img` | Patch-version floppy disks (v1/v6/v8/v9/v10/v11 etc.) |
| `VMXNet_DR1_setMulticastList.patch` | Key patch text |
| `Rhapsody_DR1_VMXNet_驱动改造_完整求助文档.md` | More detailed technical help document (Chinese) |
| `DR1_PATCH_BUNDLE_MANIFEST.txt` | Patch bundle manifest |
| `gdbstub.py` / `gdbstack.py` / `gdbprobe.py` / `strict_mem.py` / `gdbstub_watch.py` / `gdbstub_capture.py` / `grab_now.py` / `eip_monitor.py` / `dr1term.py` | Custom GDB RSP / Telnet debug scripts |
| `86box_*.c/.h/.cfg/.json` | 86Box serial passthrough and configs |

---

## 7. Key Reproduction Commands

```sh
# Install driver disk in DR1 single-user mode
mount -w /
cd /private/Drivers/i386
tar -xf /dev/rfd0b
sum VMXNet.config/VMXNet_reloc        # verify version

# Avoid auto-load at boot
mv VMXNet.config VMXNet.config.off
sync; sync; sync
reboot

# Manually load in GUI
cd /private/Drivers/i386
mv VMXNet.config.off VMXNet.config
/usr/sbin/driverLoader D=VMXNet v
ifconfig -a
ifconfig en0 192.168.200.15 netmask 0xffffff00 up
```

---

## 8. License and Acknowledgments

This repository is licensed under **GPL v3** (full text in `LICENSE`). Licensing is layered:

- **Driver source** (NeXT/OpenStep port): © Jens Heise, originally licensed
  "GPL v2 **or any later version**", which permits GPL v3; this repository uses GPL v3.
- **`VMXNet-1.3.I.bs/VMXNet/vmxnet-only.tar.gz`**: the original VMware Linux driver source,
  **not GPL-licensed**, distributed under its own license; kept unmodified here for reference only,
  not represented as GPL.
- **This document, debug scripts, and patch analysis**: © repository contributors, GPL v3.

The upstream Jens Heise README with its original copyright and license notice is preserved verbatim
at `VMXNet-1.3.I.bs/VMXNet/README`.

This document is a debugging record for future readers ("waiting for the worthy one"),
to avoid repeating the same dead ends.

**Core lessons**: (1) Never read a crash scene with GDB after panic — the mini-monitor overwrites it;
(2) Hardware breakpoints are unreliable on this VMware stub and will lock the guest;
(3) When facing a kernel-mode vtable-call crash, check for ABI mismatch first — binary patches
cannot save an ABI.

---

## 9. AI-Assistance Disclosure

**The documentation and debug scripts in this repository show traces of AI assistance.**
Readers should be aware of the following:

- This README (both language versions), the licensing notes, and the warning banner were written
  and organized with AI assistance.
- The GDB RSP debug scripts (`gdbstub.py`, `gdbstack.py`, `gdbprobe.py`, `strict_mem.py`,
  `grab_now.py`, `eip_monitor.py`, etc.), some binary patches (v10/v11), and the disassembly
  analysis were drafted and derived with AI assistance.
- **All empirical results — addresses, checksums, crash behavior — were verified by a human in a real
  Rhapsody DR1 environment**, not inferred by AI from nothing. However, the prose and analysis may
  still contain AI-introduced errors or overstatements. Please treat key numbers and conclusions
  with independent verification and rely on actual reproduction.
- The upstream driver source by Jens Heise is unmodified and was not rewritten by AI.

This disclosure is provided for transparency, so readers do not assume every line is first-hand
human authorship.
