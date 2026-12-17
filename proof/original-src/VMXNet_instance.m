/* Standard DriverKit kernel-server instance stub (makefile-generated form). */
#import <driverkit/IODevice.h>
typedef struct kern_server_var kern_server_var_t;
typedef kern_server_var_t * kern_server_t;
kern_server_t VMXNet_instance;
@interface VMXNetKernelServerInstance : Object
{}
+ (kern_server_t *)kernelServerInstance;
@end
@implementation VMXNetKernelServerInstance
+ (kern_server_t *)kernelServerInstance { return &VMXNet_instance; }
@end
@interface VMXNetVersion : IODevice
{}
+ (int)driverKitVersionForVMXNet;
@end
@implementation VMXNetVersion
+ (int)driverKitVersionForVMXNet { return IO_DRIVERKIT_VERSION; }
@end
