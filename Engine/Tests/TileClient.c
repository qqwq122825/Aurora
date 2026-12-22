#include <stdio.h>
#include <stdint.h>

typedef unsigned U4 __attribute__((ext_vector_type(4)));
typedef int I4 __attribute__((ext_vector_type(4)));
unsigned tile_score(U4, unsigned);
unsigned totals(U4);
unsigned extrema(U4, I4);
unsigned flags(unsigned);
unsigned record_tile(const U4 *, unsigned *, unsigned);
unsigned untouched(unsigned);

static unsigned ones(unsigned x) {
    unsigned n = 0;
    for (; x; x >>= 1) n += x & 1u;
    return n;
}

static int check(unsigned x, unsigned y) {
    U4 v = {x, y, x >> 1, y ^ 0x80000000u};
    I4 s = {(int)x, (int)y, (int)~y, (int)~x};
    unsigned lo = v[0], hi = v[0], sum = 0, product = 1, all = ~0u, any = 0, parity = 0;
    int min = s[0], max = s[0];
    for (unsigned i = 0; i < 4; ++i) {
        unsigned n = v[i];
        if (n < lo) lo = n;
        if (n > hi) hi = n;
        if (s[i] < min) min = s[i];
        if (s[i] > max) max = s[i];
        sum += n;
        product *= n;
        all &= n;
        any |= n;
        parity ^= n;
    }
    if (tile_score(v, y) != ((sum * y) ^ ones(sum))) return 1;
    if (totals(v) != (product ^ all ^ any ^ parity)) return 2;
    if (extrema(v, s) != hi - lo + (unsigned)max - (unsigned)min) return 3;
    unsigned leading = 32, trailing = 32, reversed = 0, swapped = 0;
    for (unsigned i = 0; i < 32; ++i) {
        unsigned bit = (x >> i) & 1u;
        reversed = (reversed << 1) | bit;
        if (bit) {
            if (trailing == 32) trailing = i;
            leading = 31 - i;
        }
    }
    for (unsigned i = 0; i < 4; ++i)
        swapped = (swapped << 8) | ((x >> (8 * i)) & 255u);
    if (flags(x) != ((leading + trailing) ^ reversed ^ swapped)) return 4;
    unsigned record = 0;
    if (record_tile(&v, &record, y) != sum || record != sum * y + ones(sum)) return 5;
    if (untouched(x) != x + 7u) return 6;
    return 0;
}

int main(void) {
    const uint32_t edges[] = {0, 1, 2, 0x7fffffffu, 0x80000000u, 0xfffffffeu, ~0u};
    for (unsigned i = 0; i < 7; i++)
        for (unsigned j = 0; j < 7; j++)
            if (check(edges[i], edges[j])) return 1;
    for (unsigned x = 0; x < 65536; ++x)
        if (check(x * 65537u, x * 7919u)) return 2;
    puts("C tiles samples=65536 edges=49 mismatch=0");
    return 0;
}
