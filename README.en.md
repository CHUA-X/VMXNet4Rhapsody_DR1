# VMware VMXNet Driver — Rhapsody DR1 (x86)

[中文](README.md) · English

> ✅ Verified on a real Apple Rhapsody DR1 (x86): the VMware VMXNet NIC is detected, and after
> assigning an IP, `ping` (including public 8.8.8.8) runs at 0% packet loss with working DNS.
> The deliverable is ready to install.

This repository provides a complete driver for using the **VMware VMXNet** virtual NIC under
**Rhapsody DR1**: an installable `.config` bundle, source, a DR1-native build script, a floppy
image, and evidence proving "the source logic needs no changes".

## Layout

```
VMXNet.config/           Installable driver bundle (deliverable)
  VMXNet_reloc           kernel loadable module  sum 28891 49
  VMXNet                 bundle executable
  Default.table
  English.lproj/Localizable.strings
src/                     Build source + headers + two DR1 environment shims
  kern/lock.h            shim for the header missing from the DR1 CD
  sys/kernel.h           comments out the `time` declaration conflicting with time.h
build.sh                 One-shot build script
build/kld_dr1.sh         Patched kl_ld
DR1_VMXNet.img           1.44MB floppy image containing VMXNet.config/
proof/                   Evidence: pure-upstream rebuild (see below)
tools/                   Tools to talk to / transfer files with DR1
```

## Install

Attach `DR1_VMXNet.img` to the virtual floppy, or copy `VMXNet.config/` into the driver directory:

```sh
cd /private/Devices            # real path /private/Drivers/i386
cp -r <floppy>/VMXNet.config .
sync
reboot
```

After boot (interface is `en0`):

```sh
ifconfig en0 192.168.200.15 netmask 0xffffff00 up
route add default 192.168.200.2
ping 192.168.200.2
```

> If you see `Server is not responding. Continue without network?` at boot, answer `y` and run
> the `ifconfig` above manually — that is a startup network-config timeout, unrelated to the driver.

Hardware: VMware VMXNet (`0x15AD:0x0720`), NAT `192.168.200.0/24`.

## Build from source

You need a **Rhapsody DR1 installation CD** (native toolchain + correct-ABI headers):

```
/Rhapsody_Dev/bin/{cc, ld, strip, otool, ...}
/Rhapsody_Dev/lib/i386/{cc1obj, cpp-precomp, specs}
/Rhapsody_Dev/NextLibrary/Frameworks/System.framework/Versions/B/Headers/
```

On a machine with the DR1 CD mounted:

```sh
csh build.sh      # produces a complete VMXNet.config/ and prints its sum
```

The upstream source has two DR1-CD environment gaps, handled automatically by the shims in
`src/kern/` and `src/sys/` (see "proof" below).

## Why it failed early on (root cause)

Same root cause as the E1000 driver: early builds used **OPENSTEP 4.2 headers** and panicked on
network config under DR1 (`Failed instruction exception (2, d.0)`). DR1's `IOEthernet` has one
extra `struct arpcom en_arpcom` instance variable, so subclass field offsets shift and a kernel
vtable call jumps to garbage. The toolchain was on the DR1 CD all along; the early "no Developer
Tools" judgement was wrong.

## Proof: the source logic needs no changes

`proof/original-src/` is the upstream Jens Heise VMXNet 1.4 source. Only two **non-logical**
treatments were needed to build it:

1. CRLF → LF line-ending normalization (the original uses CRLF; `\` line continuations trigger `stray '\'`)
2. Two DR1-CD header environment patches: `kern/lock.h` (missing from the CD) and the `time`
   conflict in `sys/kernel.h`

```
original source (zero logic changes) → sum 28891 49 → verified working on DR1
```

This sum is identical to the reloc in the final `VMXNet.config/`, showing that the earlier
"modifications" produced the same binary as the original — they were unnecessary. **The problem
was never the driver code; it was the toolchain/header ABI.**

## Build environment

Theoretically buildable on NEXTSTEP 3.3+ x86 NeXTSTEP / OPENSTEP / Rhapsody;
recommended: OPENSTEP 4.2, Rhapsody DR1/DR2. You must use the DR1 CD headers, not the host's
4.2-layout headers.

## Credits and License

Driver source © Jens Heise (2005–2007), ported from Linux `vmxnet2`, originally GPL v2-or-later;
used here under GPL v3. Upstream copyright notice preserved. Build scripts and documentation
© repository contributors, GPL v3.
See [LICENSE](LICENSE) for the full terms and [NOTICE](NOTICE) for component-specific licensing.
