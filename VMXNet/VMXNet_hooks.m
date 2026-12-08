/*
 * VMXNet_hooks.m - DriverKit naming hooks in a separate translation unit.
 * This makes cc emit a second objc_module, matching the original VMware
 * driver layout (two 16-byte modules in __module_info).
 */

#import <objc/Object.h>
#import <driverkit/IODevice.h>
#import <driverkit/kernDriver.h>

typedef struct kern_server_var	kern_server_var_t;
typedef kern_server_var_t *	kern_server_t;

extern kern_server_t VMXNet_instance;

@interface VMXNetKernelServerInstance : Object
{
}
+ (kern_server_t *)kernelServerInstance;
@end

@implementation VMXNetKernelServerInstance

+ (kern_server_t *)kernelServerInstance
{
    return &VMXNet_instance;
}

@end


@interface VMXNetVersion : IODevice
{
}
+ (int)driverKitVersionForVMXNet;
@end

@implementation VMXNetVersion

+ (int)driverKitVersionForVMXNet
{
    return IO_DRIVERKIT_VERSION;
}

@end
