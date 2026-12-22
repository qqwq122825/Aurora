#define AURORA_LEGACY_METHOD_SYNTAX
#include "AuroraMarkers.h"

__attribute__((objc_root_class))
@interface Sensor
+ (unsigned)level:(unsigned)value;
+ (unsigned)offset:(unsigned)value;
@end

@implementation Sensor
+ (unsigned)level:(unsigned)value {
    hikari_sub();
    hikari_split();
    hikari_nosplit();
    return (value + 13u) ^ 17u;
}
+ (unsigned)offset:(unsigned)value {
    AURORA_METHOD(sub);
    return value + 5u;
}
@end
unsigned sensor_method(unsigned v) { return [Sensor level:v]; }
unsigned sensor_offset(unsigned v) { return [Sensor offset:v]; }
