

/*
 * DriverKit naming hook.
 *
 * The kernel asks +driverKitVersionForDriverNamed:"VMXNet" (the Server Name in
 * Default.table) and looks up a class named "VMXNetVersion" implementing
 * +driverKitVersionForVMXNet.  It then looks up "VMXNetKernelServerInstance"
 * to obtain the server instance variable.  Because the project is called
 * VMXNet_reloc, Makefile.main_driver would only generate VMXNet_relocVersion /
 * VMXNet_relocKernelServerInstance, which do not match the bundle name; the
 * kernel then assumes DriverKit 310 and silently refuses to load the driver.
 *
 * Provide the correctly named classes here.  <kernserv/kern_server_types.h>
 * is not usable in this build (it needs kern/queue.h, which the CD lacks), so
 * the two typedefs it defines are repeated here; the layout is a plain pointer.
 */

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
