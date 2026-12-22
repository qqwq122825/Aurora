#include <stdio.h>
unsigned updateLoop(unsigned *, unsigned);
unsigned classify(unsigned *);
int main(void) {
    for (unsigned n = 0; n < 65536; n++) {
        unsigned items[8], expected[8], sum = 0;
        for (unsigned i = 0; i < 8; i++) {
            items[i] = n * (i + 65535u);
            if (i <= (n & 7u)) sum += items[i];
            expected[i] = i <= (n & 7u) ? sum : items[i];
        }
        if (updateLoop(items, n) != sum) return 1;
        for (unsigned i = 0; i < 8; i++) if (items[i] != expected[i]) return 2;
        unsigned x = n, result = (n & 3u) < 2 ? n : n ^ 13u;
        if (classify(&x) != result || x != result) return 3;
    }
    puts("local loop inputs=65536 phi=ok switch=ok mismatch=0");
    return 0;
}
