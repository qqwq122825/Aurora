#include <stdint.h>
#include <stdio.h>

uint32_t series(uint32_t);
uint32_t curve(uint32_t);
uint32_t untouched(uint32_t);
uint32_t memory(const uint32_t *);

static int matches(uint32_t x) {
    uint32_t n = x & 15u;
    uint32_t expected[] = {x + 123u, x - 80u, x ^ 85u, x | 128u};
    return series(x) == x + n * (n + 1u) / 2u &&
           curve(x) == expected[x & 3u] &&
           untouched(x) == x + 8u && memory(&x) == x;
}

int main(void) {
    const uint32_t edges[] = {0, 1, INT32_MAX, 0x80000000u, UINT32_MAX - 1, UINT32_MAX};
    for (uint32_t i = 0; i < 65536; ++i) {
        if (!matches((i << 16) | (65535u - i))) return 1;
    }
    for (size_t i = 0; i < sizeof edges / sizeof *edges; ++i) {
        if (!matches(edges[i])) return 2;
    }
    puts("integer inputs=65536 edges=6 mismatch=0");
    return 0;
}
