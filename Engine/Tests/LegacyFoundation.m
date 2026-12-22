#import <Foundation/Foundation.h>
#include <stdio.h>
#include <string.h>

extern void hikari_sub(void);
extern void hikari_fla(void);
extern void hikari_nofla(void);
extern void hikari_fw(void);
extern void hikari_nofw(void);

@interface DeviceReading : NSObject
- (unsigned)read:(unsigned)value;
@end

@implementation DeviceReading
- (unsigned)read:(unsigned)value {
    hikari_nofw();
    hikari_fla();
    hikari_sub();
    hikari_nofla();
    hikari_fw();
    return value + 19u;
}
@end

int main(void) {
    @autoreleasepool {
        if (!strstr(__FILE__, "LegacyFoundation.m")) return 1;
        DeviceReading *meter = [[DeviceReading alloc] init];
        for (unsigned i = 0; i < 65536; ++i) {
            unsigned value = i | (i << 16);
            if ([meter read:value] != value + 19u) return 2;
        }
        [meter release];
        puts("legacy foundation inputs=65536 mismatch=0 filename=ok instance=ok");
    }
    return 0;
}
