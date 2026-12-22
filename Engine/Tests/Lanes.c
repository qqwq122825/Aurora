#include "AuroraMarkers.h"
typedef unsigned int Quad __attribute__((ext_vector_type(4)));
typedef unsigned short Octet __attribute__((ext_vector_type(8)));
AURORA_FUNCTION(sub) __attribute__((noinline))
Quad pixel(Quad x, Quad y) {
    return (x + y) ^ ((x - y) & (x | y));
}
AURORA_FUNCTION(sub) __attribute__((noinline))
Octet mirror(Octet x, Octet y) {
    return x.s76543210 + y;
}
__attribute__((noinline))
Quad untouched(Quad x, Quad y) { return x ^ y; }
AURORA_FUNCTION(sub) __attribute__((noinline))
Quad offsetSaturated(Quad x, Quad y) {
    return __builtin_elementwise_add_sat(x, y) ^ y;
}
