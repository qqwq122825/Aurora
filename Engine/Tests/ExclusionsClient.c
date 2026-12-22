#include <stdio.h>
unsigned gauge_read(unsigned);
unsigned gauge_fixed(unsigned);
unsigned gauge_idle(unsigned);

#ifdef REFERENCE
// Original source uses inert external stubs in the reference build only.
void hikari_sub(void) {}
void hikari_nosub(void) {}
void hikari_split(void) {}
void hikari_nosplit(void) {}
void hikari_nofla(void) {}
void hikari_nofw(void) {}
void hikari_nobcf(void) {}
void hikari_nofco(void) {}
void hikari_noindibr(void) {}
void hikari_nostrenc(void) {}
#endif

int main(void) {
    for (unsigned i = 0; i < 65536; ++i) {
        unsigned x = i * 65537u;
        if (gauge_read(x) != ((x + 19u) ^ 37u)) return 1;
        if (gauge_fixed(x) != x + 1u) return 2;
        if (gauge_idle(x) != (x ^ 83u)) return 3;
    }
    puts("exclusions inputs=65536 mismatch=0 fixed=ok idle=ok");
    return 0;
}
