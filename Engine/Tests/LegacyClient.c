#include <stdio.h>

unsigned legacy_level(unsigned);
unsigned legacy_offset(unsigned);
unsigned legacy_original(unsigned);
unsigned legacy_business(unsigned);

static unsigned businessCalls;
void hikari_nofw(void) { ++businessCalls; }
unsigned hikari_other(unsigned value) { return value + 43u; }

#ifdef REFERENCE
// Link the unmodified source with inert external stubs, independent of Aurora.
void hikari_sub(void) {}
void hikari_split(void) {}
void hikari_nosplit(void) {}
void hikari_fla(void) {}
void hikari_fw(void) {}
void hikari_nosub(void) {}
#endif

int main(void) {
    for (unsigned i=0; i<65536; ++i) {
        unsigned x = i | (i << 16);
        if (legacy_level(x) != ((x + 13u) ^ 17u)) return 1;
        if (legacy_offset(x) != x + 5u) return 2;
        if (legacy_original(x) != x + 7u) return 3;
        if (legacy_business(x) != x + 43u || businessCalls != i + 1) return 4;
    }
    printf("legacy inputs=65536 mismatch=0 ordinaryCalls=%u\n", businessCalls);
    return 0;
}
