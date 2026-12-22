#include "MeterFlags.h"

__attribute__((objc_root_class))
@interface ActiveMeter
+ (unsigned)value:(unsigned)x;
@end

@implementation ActiveMeter
+ (unsigned)value:(unsigned)x {
    hikari_sub /* 旧式标记 */
        ( // no arguments
          /* ) */ );
    return (x + 19u) * (x ^ 37u) + __LINE__;
}
@end

unsigned meter_value(unsigned x) { return [ActiveMeter value:x]; }
const char *meter_path(void) { return __FILE__; }
