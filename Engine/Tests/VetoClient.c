#include <stdio.h>
unsigned count(unsigned);
unsigned other(unsigned);

int main(void) {
    for (unsigned i = 0; i < 65536; ++i) {
        unsigned x = i * 65537u;
        if (count(x) != x + 19u || other(x) != x + 5u) return 1;
    }
    puts("veto inputs=65536 mismatch=0");
    return 0;
}
