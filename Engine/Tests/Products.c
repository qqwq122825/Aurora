#include "AuroraMarkers.h"
typedef unsigned Quad __attribute__((ext_vector_type(4)));

__attribute__((noinline, annotate("sub"))) AURORA_FUNCTION(sub_ops=mul)
unsigned product(unsigned x, unsigned y) { return x * y; }

__attribute__((noinline)) AURORA_FUNCTION(sub) AURORA_FUNCTION(sub_ops=mul+xor)
unsigned weighted(unsigned x, unsigned y) { return x * y + (x ^ y); }

__attribute__((noinline)) AURORA_FUNCTION(sub) AURORA_FUNCTION(sub_ops=mul)
Quad lanes(Quad x, Quad y) { return x * y; }

__attribute__((noinline)) AURORA_FUNCTION(sub) AURORA_FUNCTION(sub_ops=mul)
void update(unsigned *value, unsigned factor) { *value *= factor; }

__attribute__((noinline)) AURORA_FUNCTION(sub) AURORA_FUNCTION(nosub)
unsigned stable(unsigned x, unsigned y) { return x * y + 1u; }

unsigned neighbor(unsigned x, unsigned y) { return x * y - 17u; }
