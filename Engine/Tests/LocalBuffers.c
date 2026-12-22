#include "AuroraMarkers.h"

// The second read must see the first write if the two pointers alias.
__attribute__((noinline, annotate("split"), annotate("sub")))
AURORA_FUNCTION(split_num=3)
unsigned mixPair(unsigned *first, unsigned *second, unsigned amount) {
    unsigned start = *first;
    *first = start + amount;
    unsigned next = *second ^ start;
    *second = next;
    return next;
}

AURORA_FUNCTION(split) AURORA_FUNCTION(split_num=2)
__attribute__((noinline))
int shifted(const int *x) { return *x + 3; }

AURORA_FUNCTION(split) AURORA_FUNCTION(split_num=2)
__attribute__((noinline))
double average(const double *pair) { return (pair[0] + pair[1]) * 0.5; }

AURORA_FUNCTION(split) AURORA_FUNCTION(nosplit)
__attribute__((noinline))
unsigned fixed(const unsigned *x) { return *x ^ 51u; }

unsigned neighbor(unsigned x) { return x + 17u; }
