#include <stdint.h>
#include <stdio.h>
extern uint32_t curve(uint32_t), series(uint32_t), untouched(uint32_t);
static int check(uint32_t x) {
    uint32_t n = x & 15, y;
    switch (x & 3) {
        case 0: y = x + 123; break;
        case 1: y = x - 80; break;
        case 2: y = x ^ 85; break;
        default: y = x | 128;
    }
    return curve(x) == y && series(x) == x + n*(n+1)/2 && untouched(x) == x + 8;
}
int main(void) {
    for (uint32_t x = 0; x < 65536; ++x)
        if (!check(x) || !check(~x)) return 1;
    puts("inputs=131072 switch=ok loop=ok unsignedWrap=ok untouched=ok");
}
