#import <Foundation/Foundation.h>
#include <stdio.h>
#if !__has_feature(objc_arc)
#error ArcClient requires Objective-C ARC
#endif

#ifdef __cplusplus
extern "C" {
#endif
#ifdef REFERENCE
void hikari_sub(void) {}
void hikari_nosplit(void) {}
#endif
unsigned meter_releases(void);
int meter_alive(void);
#ifdef __cplusplus
}
#endif

@interface ArcMeter : NSObject
- (unsigned)read:(unsigned)value;
- (unsigned)offset:(unsigned)value;
@end

int main(void) {
    __weak ArcMeter *observer;
    for (unsigned round = 0; round < 16; ++round) {
        @autoreleasepool {
            __attribute__((objc_precise_lifetime)) ArcMeter *meter = [[ArcMeter alloc] init];
            NSString *label = [NSString stringWithFormat:@"reading.%u", round];
            if (label.length != (round < 10 ? 9 : 10)) return 5;
            observer = meter;
            if (!meter || observer != meter || !meter_alive()) return 1;
            for (unsigned i = 0; i < 4096; ++i) {
                unsigned x = (round * 4096u + i) * 65537u;
                if ([meter read:x] != ((x + 19u) ^ 37u)) return 2;
                if ([meter offset:x] != x + 5u) return 3;
            }
        }
        if (observer || meter_alive() || meter_releases() != round + 1u) return 4;
    }
    puts("arc inputs=65536 mismatch=0 neighbor=ok weak=nil releases=16");
    return 0;
}
