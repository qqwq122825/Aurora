#include <stdio.h>
#include <limits.h>

unsigned mixPair(unsigned *, unsigned *, unsigned);
int shifted(const int *);
double average(const double *);
unsigned fixed(const unsigned *);
unsigned neighbor(unsigned);

int main(void) {
    int edges[] = {INT_MIN, INT_MIN + 1, -1, 0, 1, INT_MAX - 3};
    for (unsigned j = 0; j < sizeof(edges) / sizeof(edges[0]); ++j)
        if (shifted(&edges[j]) != edges[j] + 3) return 1;
    for (unsigned i = 0; i < 65536; ++i) {
        unsigned x = (i << 16) | (65535u - i), y = i * 7919u, k = i + 71u;
        unsigned a = x, b = y;
        if (mixPair(&a, &b, k) != (y ^ x) || a != x + k || b != (y ^ x)) return 2;
        a = x;
        unsigned expected = (x + k) ^ x;
        if (mixPair(&a, &a, k) != expected || a != expected) return 3;
        int s = (int)i - 32768;
        double pair[] = {(double)s, (double)x};
        if (average(pair) != (pair[0] + pair[1]) * 0.5 || shifted(&s) != s + 3) return 4;
        if (fixed(&x) != (x ^ 51u) || neighbor(x) != x + 17u) return 5;
    }
    puts("local buffers inputs=65536 edges=6 alias=ok separate=ok float=ok mismatch=0");
    return 0;
}
