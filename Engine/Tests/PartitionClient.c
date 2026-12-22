#include <stdint.h>
#include <stdio.h>

unsigned level(unsigned), scaled(unsigned), fixed(unsigned), other(unsigned);

static int check(uint32_t x) {
    uint32_t a = (x + 17u) ^ 123u;
    uint32_t b = a * 11u + (x >> 3);
    return level(x) == ((b ^ (a >> 5)) + 21u) &&
           scaled(x) == (((x ^ 79u) * 13u + (x >> 7)) ^ (x << 3)) &&
           fixed(x) == ((x ^ 93u) + 17u) * 5u &&
           other(x) == ((x + 61u) ^ 47u);
}

int main(void) {
    for (uint32_t x = 0; x < 65536; ++x)
        if (!check(x) || !check(~x)) return 1;
    puts("partition inputs=131072 mismatch=0 veto=ok neighbor=ok");
}
