/*
 * SPDX-License-Identifier: BSD-2-Clause
 * Copyright (c) 2026 Klaus Matthias Marx
 */
/*
 * NE2000.m - DriverKit driver for NE2000-compatible Ethernet adapters (DP8390 core, programmed I/O).
 *
 * References: NeXT DriverKit SMC16 example (driver structure), NS DP8390D datasheet, Linux drivers/net/ethernet/8390
 * (ne.c, lib8390.c, pcmcia/pcnet_cs.c: DL10019/DL10022 station address and MII handling).
 *
 * HISTORY
 * 2026-11-08  created (OPENSTEP 4.2, ThinkPad 570, D-Link DFE-650 / AboCom FE1500).
 */

#define MACH_USER_API	1

#import <driverkit/generalFuncs.h>
#import <driverkit/IONetbufQueue.h>
#import <driverkit/i386/ioPorts.h>
#import <driverkit/i386/IOPCMCIADeviceDescription.h>
#import <driverkit/i386/IOPCMCIATuple.h>
#import <kernserv/kern_server_types.h>
#import <kernserv/prototypes.h>
#import <driverkit/IOConfigTable.h>

#import "NE2000.h"

#define DRV		"NE2000"
#define CISTPL_VERS_1	0x15
#define TX_TIMEOUT_MS	3000

/* ------------------------------------------------------------------------------------------------------------
 * Low-level helpers (static so the class stays small)
 */

static __inline__ void
ne_out(IOEISAPortAddress base, int reg, unsigned char val)
{
    outb(base + reg, val);
}

static __inline__ unsigned char
ne_in(IOEISAPortAddress base, int reg)
{
    return inb(base + reg);
}

/* Reset the card through its reset port and wait for the NIC to report the reset state. */
static BOOL
ne_hw_reset(IOEISAPortAddress base)
{
    int i;

    outb(base + NE_RESET, inb(base + NE_RESET));
    for (i = 0; i < 2000; i++) {		/* up to ~20 ms */
	if (ne_in(base, NE_ISR) & ISR_RST)
	    break;
	IODelay(10);
    }
    ne_out(base, NE_ISR, 0xff);
    return (i < 2000);
}

/* Start a remote DMA transfer of 'count' bytes at card address 'addr'. */
static void
ne_rdma_setup(IOEISAPortAddress base, unsigned addr, unsigned count, unsigned char dir)
{
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STA);
    ne_out(base, NE_ISR, ISR_RDC);
    ne_out(base, NE_RBCR0, count & 0xff);
    ne_out(base, NE_RBCR1, (count >> 8) & 0xff);
    ne_out(base, NE_RSAR0, addr & 0xff);
    ne_out(base, NE_RSAR1, (addr >> 8) & 0xff);
    ne_out(base, NE_CMD, dir | CR_PAGE0 | CR_STA);
}

/* Wait for remote DMA completion (RDC). Returns NO on timeout. */
static BOOL
ne_rdma_wait(IOEISAPortAddress base)
{
    int i;

    for (i = 0; i < 2000; i++) {
	if (ne_in(base, NE_ISR) & ISR_RDC) {
	    ne_out(base, NE_ISR, ISR_RDC);
	    return YES;
	}
	IODelay(5);
    }
    ne_out(base, NE_ISR, ISR_RDC);
    return NO;
}

/* Copy 'count' bytes from card memory at 'addr' into 'buf'. */
static void
ne_block_in(IOEISAPortAddress base, BOOL word, unsigned addr, unsigned char *buf, unsigned count)
{
    unsigned i;

    if (count == 0)
	return;
    ne_rdma_setup(base, addr, count, CR_RREAD);
    if (word) {
	unsigned short w;
	for (i = 0; i + 1 < count; i += 2) {
	    w = inw(base + NE_DATA);
	    buf[i] = w & 0xff;
	    buf[i + 1] = w >> 8;
	}
	if (count & 1)
	    buf[count - 1] = inb(base + NE_DATA);
    } else {
	for (i = 0; i < count; i++)
	    buf[i] = inb(base + NE_DATA);
    }
    ne_out(base, NE_ISR, ISR_RDC);
}

/* Copy 'count' bytes (even in word mode) from 'buf' to card memory at 'addr'. */
static BOOL
ne_block_out(IOEISAPortAddress base, BOOL word, unsigned addr, const unsigned char *buf, unsigned count)
{
    unsigned i;

    if (word && (count & 1))
	count++;			/* caller's buffer has a spare byte */
    ne_rdma_setup(base, addr, count, CR_RWRITE);
    if (word) {
	for (i = 0; i < count; i += 2)
	    outw(base + NE_DATA, buf[i] | (buf[i + 1] << 8));
    } else {
	for (i = 0; i < count; i++)
	    outb(base + NE_DATA, buf[i]);
    }
    return ne_rdma_wait(base);
}

/* Read the 32-byte station address PROM in byte mode. Returns YES and sets *word if it looks like NE1000/NE2000. */
static BOOL
ne_read_prom(IOEISAPortAddress base, unsigned char *mac, BOOL *word)
{
    unsigned char prom[32];
    int i;
    BOOL doubled = YES;

    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STP);
    ne_out(base, NE_DCR, DCR_FT8 | DCR_LS);		/* byte mode for the PROM read */
    ne_out(base, NE_RBCR0, 0);
    ne_out(base, NE_RBCR1, 0);
    ne_out(base, NE_IMR, 0);
    ne_out(base, NE_ISR, 0xff);
    ne_out(base, NE_RCR, RCR_MON);
    ne_out(base, NE_TCR, TCR_LOOP_INT);

    ne_rdma_setup(base, 0, 32, CR_RREAD);
    for (i = 0; i < 32; i++)
	prom[i] = inb(base + NE_DATA);
    ne_out(base, NE_ISR, ISR_RDC);

    for (i = 0; i < 32; i += 2)
	if (prom[i] != prom[i + 1])
	    doubled = NO;

    if (doubled) {
	/* 16-bit card: every byte appears twice */
	for (i = 0; i < 6; i++)
	    mac[i] = prom[i * 2];
	*word = YES;
	return (prom[28] == 0x57 && prom[30] == 0x57);
    }
    for (i = 0; i < 6; i++)
	mac[i] = prom[i];
    *word = NO;
    return (prom[14] == 0x57 && prom[15] == 0x57);
}

/* D-Link DL10019/DL10022: station address at 0x14..0x19, checksum over 0x14..0x1b is 0xff. */
static BOOL
dl_read_addr(IOEISAPortAddress base, unsigned char *mac)
{
    int i;
    unsigned char sum = 0;

    for (i = DL_ADDR; i < DL_ADDR + 8; i++)
	sum += inb(base + i);
    if (sum != 0xff)
	return NO;
    for (i = 0; i < 6; i++)
	mac[i] = inb(base + DL_ADDR + i);
    return YES;
}

static BOOL
mac_valid(const unsigned char *mac)
{
    int i, zero = 1, ones = 1;

    for (i = 0; i < 6; i++) {
	if (mac[i] != 0x00) zero = 0;
	if (mac[i] != 0xff) ones = 0;
    }
    return !(zero || ones || (mac[0] & 1));
}

/* --- MII management on the DL10022 (bit-banged through DL_GPIO), after Linux pcnet_cs --- */

static void
mdio_sync(IOEISAPortAddress addr)
{
    int bits, mask = inb(addr) & MDIO_MASK;

    for (bits = 0; bits < 32; bits++) {
	outb(addr, mask | MDIO_DATA_WRITE1);
	outb(addr, mask | MDIO_DATA_WRITE1 | MDIO_SHIFT_CLK);
    }
}

static int
mdio_read(IOEISAPortAddress addr, int phy, int loc)
{
    unsigned cmd = (0x06 << 10) | (phy << 5) | loc;
    int i, retval = 0, mask = inb(addr) & MDIO_MASK;

    mdio_sync(addr);
    for (i = 13; i >= 0; i--) {
	int dat = (cmd & (1 << i)) ? MDIO_DATA_WRITE1 : MDIO_DATA_WRITE0;
	outb(addr, mask | dat);
	outb(addr, mask | dat | MDIO_SHIFT_CLK);
    }
    for (i = 19; i > 0; i--) {
	outb(addr, mask);
	retval = (retval << 1) | ((inb(addr) & MDIO_DATA_READ) != 0);
	outb(addr, mask | MDIO_SHIFT_CLK);
    }
    return (retval >> 1) & 0xffff;
}

static void
mdio_write(IOEISAPortAddress addr, int phy, int loc, int value)
{
    unsigned cmd = (0x05 << 28) | (phy << 23) | (loc << 18) | (1 << 17) | value;
    int i, mask = inb(addr) & MDIO_MASK;

    mdio_sync(addr);
    for (i = 31; i >= 0; i--) {
	int dat = (cmd & (1 << i)) ? MDIO_DATA_WRITE1 : MDIO_DATA_WRITE0;
	outb(addr, mask | dat);
	outb(addr, mask | dat | MDIO_SHIFT_CLK);
    }
    for (i = 1; i >= 0; i--) {
	outb(addr, mask);
	outb(addr, mask | MDIO_SHIFT_CLK);
    }
}

/* Probe the hardware at 'base'. Fills mac/word/dl. */
static BOOL
ne_identify(IOEISAPortAddress base, BOOL tryDL, unsigned char *mac, BOOL *word, BOOL *dl)
{
    unsigned char cmd, chipid;
    BOOL promOK;

    *dl = NO;
    cmd = inb(base + NE_CMD);
    if (cmd == 0xff) {
	IOLog("%s: nothing at port 0x%x (reads 0xff)\n", DRV, base);
	return NO;
    }

    /* DL10019/22 first (PC Cards only: on an ISA NE2000 0x18..0x1f is the reset port): reading the reset
       port returns the chip ID (and resets the card) */
    if (tryDL && dl_read_addr(base, mac)) {
	chipid = inb(base + NE_RESET);
	*dl = (chipid == 0x91 || chipid == 0x99);
	IOLog("%s: D-Link DL100%s (id 0x%02x) station address PROM ok\n", DRV, *dl ? "22" : "19", chipid);
	IODelay(2000);
    }
    if (!ne_hw_reset(base))
	IOLog("%s: warning: reset bit did not come up at 0x%x\n", DRV, base);

    if (*dl) {
	*word = YES;
	ne_read_prom(base, mac + 0, word);	/* programs the NIC into a sane stopped state */
	*word = YES;
	return dl_read_addr(base, mac);
    }

    promOK = ne_read_prom(base, mac, word);
    if (!promOK) {
	IOLog("%s: no NE2000 PROM signature at 0x%x (%02x:%02x:%02x:%02x:%02x:%02x)\n", DRV, base,
	      mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
	if (!mac_valid(mac))
	    return NO;
	*word = YES;			/* many PC Card clones lack the signature but are 16-bit */
    }
    return YES;
}

/* Log the CIS version-1 strings (manufacturer, product, ...) of a PC Card. */
static void
log_cis(id devDesc)
{
    unsigned n, i, len, k;
    id *tuples;
    unsigned char *d;
    char line[200];
    int p;

    if (![devDesc respondsTo:@selector(numTuples)])
	return;
    n = [devDesc numTuples];
    tuples = [devDesc tupleList];
    IOLog("%s: PC Card with %u CIS tuples\n", DRV, n);
    for (i = 0; i < n; i++) {
	if ([tuples[i] code] != CISTPL_VERS_1)
	    continue;
	len = [tuples[i] length];
	d = [tuples[i] data];
	p = 0;
	for (k = 2; k < len && d[k] != 0xff && p < (int)sizeof(line) - 2; k++)
	    line[p++] = d[k] ? d[k] : '|';
	line[p] = 0;
	IOLog("%s: CIS VERS_1 %d.%d \"%s\"\n", DRV, len > 0 ? d[0] : 0, len > 1 ? d[1] : 0, line);
    }
}

/* ------------------------------------------------------------------------------------------------------------ */

@interface NE2000(Private)
- (void)_setupLink;
- (void)_initChip;
- (void)_startChip;
- (unsigned char)_currentPage;
- (void)_receive;
- (void)_transmitDone:(unsigned char)isr;
- (void)_setRCR:(unsigned char)val;
@end

@implementation NE2000

+ (BOOL)probe:(IODeviceDescription *)devDesc
{
    NE2000 *dev = [self alloc];
    IOEISADeviceDescription *dd = (IOEISADeviceDescription *)devDesc;

    if (dev == nil)
	return NO;

    log_cis(devDesc);			/* no-op unless it is a PC Card description */

    if ([dd numPortRanges] < 1 || [dd numInterrupts] < 1) {
	IOLog("%s: configuration needs an I/O port range and an IRQ\n", DRV);
	[dev free];
	return NO;
    }
    if ([dd portRangeList]->size < NE_IO_EXTENT) {
	IOLog("%s: I/O port range must be 0x%x ports wide\n", DRV, NE_IO_EXTENT);
	[dev free];
	return NO;
    }
    return [dev initFromDeviceDescription:devDesc] != nil;
}

- initFromDeviceDescription:(IODeviceDescription *)devDesc
{
    IOEISADeviceDescription *dd = (IOEISADeviceDescription *)devDesc;
    const char *s;
    BOOL word = YES, dl = NO;
    unsigned char *mac = (unsigned char *)&myAddress;

    if ([super initFromDeviceDescription:devDesc] == nil)
	return nil;

    base = [dd portRangeList]->start;
    irq = [dd interrupt];
    isPCMCIA = [devDesc respondsTo:@selector(numTuples)];

    if (!ne_identify(base, isPCMCIA, mac, &word, &dl)) {
	IOLog("%s: no NE2000-compatible adapter at port 0x%x\n", DRV, base);
	base = 0;
	[super free];
	return nil;
    }
    isDL10022 = dl;
    wordMode = word;

    s = [[dd configTable] valueForStringKey:"Word Mode"];
    if (s && strcmp(s, "NO") == 0)
	wordMode = NO;
    if (s) [IOConfigTable freeString:s];

    duplexSetting = 0;
    s = [[dd configTable] valueForStringKey:"Duplex"];
    if (s) {
	if (strcmp(s, "Half") == 0) duplexSetting = 1;
	else if (strcmp(s, "Full") == 0) duplexSetting = 2;
	[IOConfigTable freeString:s];
    }

    if (wordMode) {
	txStart = NE2K_START_PG;
	rxStop = NE2K_STOP_PG;
    } else {
	txStart = NE1K_START_PG;
	rxStop = NE1K_STOP_PG;
    }
    rxStart = txStart + NE_TX_PAGES;

    phyID = -1;
    if (isDL10022) {
	int i, v;
	for (i = 0; i < 32; i++) {
	    v = mdio_read(base + DL_GPIO, i, 1);
	    if (v != 0 && v != 0xffff)
		break;
	}
	if (i < 32) {
	    phyID = i;
	    IOLog("%s: MII PHY %d, id %04x:%04x\n", DRV, phyID,
		  mdio_read(base + DL_GPIO, phyID, 2), mdio_read(base + DL_GPIO, phyID, 3));
	}
    }

    rcr = RCR_AB;

    IOLog("%s: %s at port 0x%x irq %d, %s, address %02x:%02x:%02x:%02x:%02x:%02x\n", DRV,
	  isDL10022 ? "DL10022 PC Card" : (isPCMCIA ? "PC Card" : "ISA adapter"),
	  base, irq, wordMode ? "16-bit" : "8-bit",
	  mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);

    [self _setupLink];
    [self resetAndEnable:NO];

    transmitQueue = [[IONetbufQueue alloc] initWithMaxCount:32];
    network = [super attachToNetworkWithAddress:myAddress];
    return self;
}

- free
{
    if (base)
	ne_out(base, NE_IMR, 0);
    if (transmitQueue)
	[transmitQueue free];
    return [super free];
}

/* --- hardware setup --- */

/* Negotiate (or force) the link on the DL10022 and set the MAC's duplex to match. */
- (void)_setupLink
{
    IOEISAPortAddress mii = base + DL_GPIO;
    int i, bmsr = 0, lpa, adv;

    fullDuplex = NO;
    if (!isDL10022)
	return;
    if (phyID < 0) {
	if (duplexSetting == 2) fullDuplex = YES;
	ne_out(base, DL_DIAG, fullDuplex ? DL_DIAG_FDX : 0);
	return;
    }

    adv = (duplexSetting == 1) ? 0x00a1 : 0x01e1;	/* 100H+10H only, or all of 10/100 H/F */
    mdio_write(mii, phyID, 4, adv);
    mdio_write(mii, phyID, 0, 0x0000);
    mdio_write(mii, phyID, 0, 0x1200);			/* autoneg enable + restart */

    for (i = 0; i < 35; i++) {				/* up to 3.5 s */
	IOSleep(100);
	bmsr = mdio_read(mii, phyID, 1);
	if (bmsr & 0x0020)				/* autoneg complete */
	    break;
    }
    lpa = mdio_read(mii, phyID, 5);
    if (duplexSetting == 2)
	fullDuplex = YES;
    else if (duplexSetting == 0 && (bmsr & 0x0020))
	fullDuplex = (lpa & adv & 0x0140) ? YES : NO;	/* 100FD or 10FD in common */
    ne_out(base, DL_DIAG, fullDuplex ? DL_DIAG_FDX : 0);

    IOLog("%s: link %s, partner %04x, %s duplex\n", DRV,
	  (bmsr & 0x0004) ? "up" : "down", lpa, fullDuplex ? "full" : "half");
}

- (void)_initChip
{
    int i;
    unsigned char *mac = (unsigned char *)&myAddress;

    ne_hw_reset(base);

    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STP);
    ne_out(base, NE_DCR, DCR_FT8 | DCR_LS | (wordMode ? DCR_WTS : 0));
    ne_out(base, NE_RBCR0, 0);
    ne_out(base, NE_RBCR1, 0);
    ne_out(base, NE_RCR, RCR_MON);
    ne_out(base, NE_TCR, TCR_LOOP_INT);
    ne_out(base, NE_TPSR, txStart);
    ne_out(base, NE_PSTART, rxStart);
    ne_out(base, NE_PSTOP, rxStop);
    ne_out(base, NE_BNRY, rxStart);
    ne_out(base, NE_ISR, 0xff);
    ne_out(base, NE_IMR, 0);

    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE1 | CR_STP);
    for (i = 0; i < 6; i++)
	ne_out(base, NE_PAR0 + i, mac[i]);
    for (i = 0; i < 8; i++)
	ne_out(base, NE_MAR0 + i, (rcr & (RCR_AM | RCR_PRO)) ? 0xff : 0x00);
    rxNext = rxStart + 1;
    ne_out(base, NE_CURR, rxNext);
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STP);

    if (isDL10022)
	ne_out(base, DL_DIAG, fullDuplex ? DL_DIAG_FDX : 0);	/* keep the negotiated duplex across resets */
}

- (void)_startChip
{
    ne_out(base, NE_ISR, 0xff);
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STA);
    ne_out(base, NE_TCR, 0);
    ne_out(base, NE_RCR, rcr);
}

- (IOReturn)enableAllInterrupts
{
    ne_out(base, NE_ISR, 0xff);
    ne_out(base, NE_IMR, IMR_ALL);
    return [super enableAllInterrupts];
}

- (void)disableAllInterrupts
{
    ne_out(base, NE_IMR, 0);
    [super disableAllInterrupts];
}

- (BOOL)resetAndEnable:(BOOL)enable
{
    [self disableAllInterrupts];
    [self clearTimeout];
    transmitActive = NO;

    [self _initChip];
    [self _startChip];

    if (enable && [self enableAllInterrupts] != IO_R_SUCCESS) {
	[self setRunning:NO];
	return NO;
    }
    [self setRunning:enable];
    return YES;
}

- (void)timeoutOccurred
{
    netbuf_t pkt;

    if ([self isRunning]) {
	IOLog("%s: transmit timeout, resetting (isr %02x)\n", DRV, ne_in(base, NE_ISR));
	[network incrementOutputErrors];
	[self _setupLink];
	if ([self resetAndEnable:YES]) {
	    if ((pkt = [transmitQueue dequeue]))
		[self transmit:pkt];
	}
    }
    if (![self isRunning]) {
	transmitActive = NO;
	while ((pkt = [transmitQueue dequeue]))
	    nb_free(pkt);
    }
}

/* --- receive --- */

- (unsigned char)_currentPage
{
    unsigned char curr;

    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE1 | CR_STA);
    curr = ne_in(base, NE_CURR);
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STA);
    return curr;
}

- (void)_receive
{
    ne_rx_hdr_t hdr;
    unsigned char hb[4];
    unsigned addr, len, ringEnd, first;
    netbuf_t pkt;
    unsigned char *data;
    int budget = 64;

    while (budget-- > 0 && rxNext != [self _currentPage]) {
	addr = rxNext * NE_PAGE_SIZE;
	ne_block_in(base, wordMode, addr, hb, 4);
	hdr.status = hb[0];
	hdr.next = hb[1];
	hdr.count = hb[2] | (hb[3] << 8);

	if (hdr.next < rxStart || hdr.next >= rxStop || hdr.count < 4) {
	    IOLog("%s: bad receive header at page %02x (status %02x next %02x count %u), resetting\n", DRV,
		  rxNext, hdr.status, hdr.next, hdr.count);
	    [network incrementInputErrors];
	    [self resetAndEnable:YES];
	    return;
	}

	len = hdr.count - 4;			/* frame without CRC */
	pkt = 0;
	if ((hdr.status & RSR_PRX) && len >= ETHERMINPACKET - ETHERCRC && len <= ETHERMAXPACKET) {
	    pkt = nb_alloc(len);
	    if (pkt) {
		data = (unsigned char *)nb_map(pkt);
		addr += 4;
		ringEnd = rxStop * NE_PAGE_SIZE;
		if (addr + len > ringEnd) {
		    first = ringEnd - addr;
		    ne_block_in(base, wordMode, addr, data, first);
		    ne_block_in(base, wordMode, rxStart * NE_PAGE_SIZE, data + first, len - first);
		} else
		    ne_block_in(base, wordMode, addr, data, len);
	    }
	} else
	    [network incrementInputErrors];

	rxNext = hdr.next;
	ne_out(base, NE_BNRY, (rxNext - 1 < rxStart) ? rxStop - 1 : rxNext - 1);

	if (pkt) {
	    if (!(rcr & RCR_PRO) && [super isUnwantedMulticastPacket:(ether_header_t *)nb_map(pkt)])
		nb_free(pkt);
	    else
		[network handleInputPacket:pkt extra:0];
	}
    }
}

/* --- transmit --- */

- (void)_transmitDone:(unsigned char)isr
{
    unsigned char tsr = ne_in(base, NE_TSR);
    netbuf_t pkt;

    if (!transmitActive)
	return;
    if ((isr & ISR_PTX) && (tsr & TSR_PTX))
	[network incrementOutputPackets];
    else
	[network incrementOutputErrors];
    if (tsr & (TSR_COL | TSR_ABT))
	[network incrementCollisions];

    [self clearTimeout];
    transmitActive = NO;
    if ((pkt = [transmitQueue dequeue]))
	[self transmit:pkt];
}

- (void)transmit:(netbuf_t)pkt
{
    unsigned len;

    if (transmitActive) {
	[transmitQueue enqueue:pkt];
	return;
    }

    [self performLoopback:pkt];

    len = nb_size(pkt);
    if (len > ETHERMAXPACKET)
	len = ETHERMAXPACKET;
    nb_read(pkt, 0, len, txBuf);
    nb_free(pkt);
    if (len < ETHERMINPACKET - ETHERCRC) {
	bzero(txBuf + len, ETHERMINPACKET - ETHERCRC - len);
	len = ETHERMINPACKET - ETHERCRC;
    }
    txBuf[len] = 0;

    if (!ne_block_out(base, wordMode, txStart * NE_PAGE_SIZE, txBuf, len)) {
	IOLog("%s: remote DMA write timed out\n", DRV);
	[network incrementOutputErrors];
	[self resetAndEnable:YES];
	return;
    }

    ne_out(base, NE_TPSR, txStart);
    ne_out(base, NE_TBCR0, len & 0xff);
    ne_out(base, NE_TBCR1, (len >> 8) & 0xff);
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_TXP | CR_STA);

    [self setRelativeTimeout:TX_TIMEOUT_MS];
    transmitActive = YES;
}

/* --- interrupts --- */

- (void)interruptOccurred
{
    unsigned char isr;
    int loops = 16;

    while (loops-- > 0) {
	isr = ne_in(base, NE_ISR) & (IMR_ALL);
	if (!isr)
	    break;
	ne_out(base, NE_ISR, isr);

	if (isr & ISR_OVW) {
	    /* ring overrun: the DP8390 needs a stop/restart; simplest correct recovery is a full reset */
	    [network incrementInputErrors];
	    [self resetAndEnable:YES];
	    return;
	}
	if (isr & (ISR_PRX | ISR_RXE))
	    [self _receive];
	if (isr & (ISR_PTX | ISR_TXE))
	    [self _transmitDone:isr];
	if (isr & ISR_CNT) {
	    (void)ne_in(base, NE_CNTR0);
	    (void)ne_in(base, NE_CNTR1);
	    [network incrementInputErrorsBy:ne_in(base, NE_CNTR2)];
	}
    }
}

/* --- receive filter --- */

- (void)_setRCR:(unsigned char)val
{
    int i;

    rcr = val;
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE1 | CR_STA);
    for (i = 0; i < 8; i++)
	ne_out(base, NE_MAR0 + i, (rcr & (RCR_AM | RCR_PRO)) ? 0xff : 0x00);
    ne_out(base, NE_CMD, CR_NODMA | CR_PAGE0 | CR_STA);
    ne_out(base, NE_RCR, rcr);
}

- (BOOL)enablePromiscuousMode
{
    [self _setRCR:rcr | RCR_PRO | RCR_AM];
    return YES;
}

- (void)disablePromiscuousMode
{
    [self _setRCR:rcr & ~RCR_PRO];
}

- (BOOL)enableMulticastMode
{
    [self _setRCR:rcr | RCR_AM];
    return YES;
}

- (void)disableMulticastMode
{
    [self _setRCR:rcr & ~RCR_AM];
}

@end

/*
 * The PC Card bundle is NE2000PCMCIA.config (Server Name NE2000PCMCIA) but the reloc is built as NE2000_reloc, so
 * Makefile.main_driver only generates NE2000Version/NE2000KernelServerInstance. The kernel asks
 * +driverKitVersionForDriverNamed:"NE2000PCMCIA", finds no NE2000PCMCIAVersion and assumes DriverKit 310
 * ("uses incompatible DriverKit version 310"). Provide the PCMCIA-named classes as well.
 */
extern kern_server_t NE2000_instance;

@interface NE2000PCMCIAKernelServerInstance : Object
{}
+ (kern_server_t *)kernelServerInstance;
@end

@implementation NE2000PCMCIAKernelServerInstance
+ (kern_server_t *)kernelServerInstance
{
    return &NE2000_instance;
}
@end

@interface NE2000PCMCIAVersion : IODevice
{}
+ (int)driverKitVersionForNE2000PCMCIA;
@end

@implementation NE2000PCMCIAVersion
+ (int)driverKitVersionForNE2000PCMCIA
{
    return IO_DRIVERKIT_VERSION;
}
@end
