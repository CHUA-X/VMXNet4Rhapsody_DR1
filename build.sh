#!/bin/csh
#
# Build the DR1-native VMware VMXNet kernel driver.
# Run on an OPENSTEP/Rhapsody machine with the DR1 installation CD mounted.
# NEXT_ROOT may point at the CD root; defaults to /Rhapsody_Dev.
#   csh build.sh
# Output: complete installable bundle VMXNet.config/
#
set ROOT = `dirname "$0"`
cd "$ROOT"
set ROOT = `pwd`

if ( ! $?NEXT_ROOT ) setenv NEXT_ROOT /Rhapsody_Dev
setenv PATH ${NEXT_ROOT}/lib/i386:${NEXT_ROOT}/bin:${NEXT_ROOT}/usr/bin:/usr/bin:/bin
set HDR = ${NEXT_ROOT}/NextLibrary/Frameworks/System.framework/Versions/B/Headers

# cc looks for /lib/i386/specs with an absolute path.
if ( ! -e /lib/i386 ) then
    ln -s ${NEXT_ROOT}/lib/i386 /lib/i386
endif

# -I. picks up the local shims in src/sys/kernel.h and src/kern/lock.h,
# which work around DR1 CD header gaps (time redeclaration / missing kern/lock.h).
set CFLAGS = "-static -pipe -Wno-format -nostdinc -I. -I.. -I$HDR -I$HDR/bsd -I$HDR/i386 -DKERNEL -DMACH_USER_API -DKERNEL_SERVER_INSTANCE=VMXNet_instance -static -g -Wall -O -arch i386"

mkdir -p VMXNet.config/English.lproj build

cd src
${NEXT_ROOT}/bin/cc $CFLAGS -c VMXNet.m -o ../build/VMXNet.o >& ../build/build.log
${NEXT_ROOT}/bin/cc $CFLAGS -c VMXNet_instance.m -o ../build/VMXNet_instance.o >>& ../build/build.log
cd ..

sh build/kld_dr1.sh -ObjC -o VMXNet.config/VMXNet_reloc \
    build/VMXNet.o build/VMXNet_instance.o \
    -n VMXNet -l src/Load_Commands.sect -i VMXNet_instance >>& build/build.log

${NEXT_ROOT}/bin/strip -S VMXNet.config/VMXNet_reloc >>& build/build.log

cp src/VMXNet VMXNet.config/VMXNet
cp src/Default.table VMXNet.config/Default.table
cp src/English.lproj/Localizable.strings VMXNet.config/English.lproj/Localizable.strings

echo "Built complete bundle VMXNet.config/"
sum VMXNet.config/VMXNet_reloc
