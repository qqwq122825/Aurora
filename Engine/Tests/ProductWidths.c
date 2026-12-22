#include <stdint.h>
#include <stdio.h>

typedef unsigned __int128 U128;
extern uint8_t narrow(uint8_t, uint8_t);
extern U128 wide(U128, U128);

int main(void) {
    for (unsigned a = 0; a < 256; ++a)
        for (unsigned b = 0; b < 256; ++b)
            if (narrow(a, b) != (uint8_t)(a * b)) return 1;
    U128 top = (U128)1 << 127;
    U128 values[] = {0, 1, 2, top - 1, top, top + 1, ~(U128)0, (U128)1 << 64};
    for (unsigned i = 0; i < 8; ++i)
        for (unsigned j = 0; j < 8; ++j) {
            U128 x = values[i], y = values[j], expected = 0;
            for (unsigned k = 0; k < 128; ++k)
                if ((y >> k) & 1) expected += x << k;
            if (wide(x, y) != expected) return 2;
        }
    puts("product widths: i8=65536 i128=64 mismatch=0");
}
