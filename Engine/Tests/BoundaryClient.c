#include <stdio.h>
unsigned display(unsigned, unsigned);
unsigned neighbor(unsigned, unsigned);

int main(void) {
    for (unsigned i = 0; i < 65536; ++i) {
        unsigned x = (i << 16) ^ (65535u - i), y = i * 7919u;
        if (display(x, y) != ((x * y) ^ 37u) + (x + 19u)) return 1;
        if (neighbor(x, y) != (x ^ y) + 19u) return 2;
    }
    puts("boundary inputs=65536 mismatch=0 neighbor=ok");
    return 0;
}
