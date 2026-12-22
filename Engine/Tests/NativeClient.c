#include <stdio.h>

unsigned marked_curve(unsigned);
unsigned original_curve(unsigned);
unsigned plain(unsigned);
unsigned pair_sum(unsigned, unsigned);
unsigned sensor_method(unsigned);
unsigned sensor_offset(unsigned);

int main(void) {
    unsigned long long total = 0;
    for (unsigned i = 0; i < 65536u; i++) {
        const unsigned x = i | (i << 16);
        const unsigned y = 0xffffffffu - i;
        unsigned a = marked_curve(x), b = pair_sum(x, y), c = sensor_method(x);
        if (a != (i < 32768u ? i + 31u : (i ^ 87u))) return 1;
        if (b != ((x ^ y) + 19u)) return 2;
        if (c != ((x + 13u) ^ 17u)) return 3;
        if (sensor_offset(x) != x + 5u) return 4;
        if (original_curve(x) != x + 2u || plain(x) != (x ^ 55u)) return 5;
        total += (unsigned long long)a + b + c;
    }
    printf("clang inputs=65536 mismatch=0 c=ok cpp=ok objc=ok negative=ok plain=ok total=%llu\n", total);
    return 0;
}
