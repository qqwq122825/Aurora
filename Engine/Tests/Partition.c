#include "AuroraMarkers.h"

__attribute__((annotate("split"), noinline))
AURORA_FUNCTION(split_num=3)
unsigned level(unsigned x) {
    unsigned a = (x + 17u) ^ 123u;
    unsigned b = a * 11u + (x >> 3);
    return (b ^ (a >> 5)) + 21u;
}

AURORA_FUNCTION(split) AURORA_FUNCTION(split_num=1)
__attribute__((noinline))
unsigned scaled(unsigned x) {
    return ((x ^ 79u) * 13u + (x >> 7)) ^ (x << 3);
}

AURORA_FUNCTION(split) AURORA_FUNCTION(nosplit)
__attribute__((noinline))
unsigned fixed(unsigned x) { return ((x ^ 93u) + 17u) * 5u; }

unsigned other(unsigned x) { return (x + 61u) ^ 47u; }
