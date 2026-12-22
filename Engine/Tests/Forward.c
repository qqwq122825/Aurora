#include "AuroraMarkers.h"

__attribute__((noinline))
unsigned adjust(unsigned a, unsigned b) { return (a ^ b) + 19u; }

__attribute__((noinline))
unsigned tone(unsigned x) { return (x * 7u) ^ 0x55u; }

__attribute__((annotate("fw"),noinline))
unsigned project(unsigned x, unsigned y) {
    const unsigned a = adjust(x, y);
    const unsigned b = adjust(y, x + 3u);
    return tone(a + b);
}

AURORA_FUNCTION(fw) AURORA_FUNCTION(nofw) __attribute__((noinline))
unsigned direct(unsigned x) { return tone(x); }

unsigned neighbor(unsigned x, unsigned y) { return adjust(x, y) + 7u; }
