/* Copyright (c) 1995 NeXT Computer, Inc. All Rights Reserved */
/*-
 * Copyright (c) 1990, 1993
 *	The Regents of the University of California.  All rights reserved.
 * (c) UNIX System Laboratories, Inc.
 *
 * The NEXTSTEP Software License Agreement specifies the terms
 * and conditions for redistribution.
 *
 *	@(#)kernel.h	8.3 (Berkeley) 1/21/94
 */
#ifndef	_SYS_KERNEL_H_
#define _SYS_KERNEL_H_

#ifdef	KERNEL

#include <sys/param.h>

/* Global variables for the kernel. */

/* 1.1 */
extern long hostid;
extern char hostname[MAXHOSTNAMELEN];
extern int hostnamelen;
extern char domainname[MAXHOSTNAMELEN];
extern int domainnamelen;

/* 1.2 */
// extern volatile struct timeval mono_time;
extern struct timeval boottime;
extern struct timeval runtime;
/* vmx DR1: removed - conflicts with time() in bsd/time.h */
extern struct timezone tz;			/* XXX */

extern int tick;		/* usec per tick (1000000 / hz) */
extern int tickfix;		/* periodic tick adj. tick not integral */
extern int tickfixinterval;	/* interval at which to apply adjustment */
extern int tickadj;		/* "standard" clock skew, us./tick */
extern int hz;			/* system clock's frequency */
extern int stathz;		/* statistics clock's frequency */
extern int profhz;		/* profiling clock's frequency */
extern int lbolt;		/* once a second sleep address */
#endif	/* KERNEL */
#endif	/* !_SYS_KERNEL_H_ */

