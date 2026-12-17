/*
 * VMXNet kernel-server instance stub (DR1 native build).
 * kern_server_types.h needs kern/queue.h, absent from the DR1 CD; the
 * two typedefs it provides are repeated here (layout is a plain pointer).
 * NOTE: VMXNet_instance must be DEFINED here, not declared extern -
 * an undefined symbol makes kern_loader skip the driver silently.
 */
#import <driverkit/IODevice.h>

typedef struct kern_server_var	kern_server_var_t;
typedef kern_server_var_t *	kern_server_t;

kern_server_t VMXNet_instance;

@interface VMXNetKernelServerInstance : Object
{}
+ (kern_server_t *)kernelServerInstance;
@end

@implementation VMXNetKernelServerInstance
+ (kern_server_t *)kernelServerInstance
{
        return &VMXNet_instance;
}
@end

@interface VMXNetVersion : IODevice
{}
+ (int)driverKitVersionForVMXNet;
@end

@implementation VMXNetVersion
+ (int)driverKitVersionForVMXNet
{
        return IO_DRIVERKIT_VERSION;
}
@end
