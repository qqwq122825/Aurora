#include <stdint.h>
#include <stdio.h>
typedef unsigned Quad __attribute__((ext_vector_type(4)));

unsigned product(unsigned, unsigned);
unsigned weighted(unsigned, unsigned);
Quad lanes(Quad, Quad);
void update(unsigned *, unsigned);
unsigned stable(unsigned, unsigned);
unsigned neighbor(unsigned, unsigned);

static int check(unsigned x, unsigned y) {
    unsigned expected = (unsigned)((uint64_t)x * y);
    unsigned value = x;
    update(&value, y);
    if (product(x, y) != expected || value != expected ||
        weighted(x, y) != expected + (x ^ y) ||
        stable(x, y) != expected + 1u ||
        neighbor(x, y) != expected - 17u) return 1;
    Quad a = {x, y, ~x, 0x80000000u}, b = {y, ~x, ~y, x};
    Quad out = lanes(a, b);
    for (unsigned k = 0; k < 4; ++k)
        if (out[k] != (unsigned)((uint64_t)a[k] * b[k])) return 2;
    return 0;
}

int main(void) {
    const unsigned edge[] = {0, 1, 2, 0x7fffffffu, 0x80000000u, 0xfffffffeu, 0xffffffffu};
    for (unsigned i = 0; i < 7; ++i)
        for (unsigned j = 0; j < 7; ++j)
            if (check(edge[i], edge[j])) return 1;
    for (unsigned i = 0; i < 65536; ++i)
        if (check(i * 65537u, i * 2654435761u)) return 2;
    puts("products samples=65536 edges=49 lanes=4 store=ok veto=ok neighbor=ok mismatch=0");
    return 0;
}
