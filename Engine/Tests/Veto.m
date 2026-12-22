// Negative markers are compiler directives, not runtime conditions.
#define AURORA_LEGACY_METHOD_SYNTAX
#include "AuroraMarkers.h"

__attribute__((objc_root_class))
@interface Guarded
+ (unsigned)count:(unsigned)x;
+ (unsigned)other:(unsigned)x;
@end

@implementation Guarded
+ (unsigned)count:(unsigned)x {
    hikari_sub();
    if ((x & 7u) > 9u) hikari_nosub();
    return x + 19u;
}
+ (unsigned)other:(unsigned)x {
    hikari_sub();
    return x + 5u;
}
@end

unsigned count(unsigned x) { return [Guarded count:x]; }
unsigned other(unsigned x) { return [Guarded other:x]; }
