#include "MeterFlags.h"

__attribute__((objc_root_class))
@interface FixedMeter
+ (unsigned)value:(unsigned)x;
@end

@implementation FixedMeter
+ (unsigned)value:(unsigned)x {
    hikari_sub();
    hikari_nosub(
        /* This method must remain unchanged. */
    );
    hikari_other();
    return x + 5u;
}
@end

unsigned meter_fixed(unsigned x) { return [FixedMeter value:x]; }
