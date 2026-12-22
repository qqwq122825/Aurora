#include "MeterFlags.h"
#include <stdio.h>
#include <string.h>

static unsigned ordinary;
void hikari_other(void) { ++ordinary; }
#ifdef REFERENCE
void hikari_sub(void) {}
void hikari_nosub(void) {}
#endif

int main(int argc, char **argv) {
    if (argc != 2 || strcmp(meter_path(), argv[1])) return 1;
    for (unsigned i = 0; i < 65536u; ++i) {
        unsigned x = i * 65537u;
        if (meter_value(x) != (x + 19u) * (x ^ 37u) + 13u) return 2;
        if (meter_fixed(x) != x + 5u) return 3;
    }
    if (ordinary != 65536u) return 4;
    puts("meter inputs=65536 mismatch=0 ordinary=65536 line=13 file=ok");
    return 0;
}
