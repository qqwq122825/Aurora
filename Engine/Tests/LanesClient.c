#include <stdint.h>
#include <stdio.h>

typedef uint32_t Quad __attribute__((ext_vector_type(4)));
typedef uint16_t Octet __attribute__((ext_vector_type(8)));
extern Quad pixel(Quad, Quad);
extern Octet mirror(Octet, Octet);
extern Quad untouched(Quad, Quad);
extern Quad offsetSaturated(Quad, Quad);

int main(void) {
    uint64_t checksum = 0;
    for (uint32_t i = 0; i < 65536; ++i) {
        uint32_t a = i * 65537u, b = i * 0x9e3779b9u;
        Quad x = {a, b, UINT32_MAX, 0x80000000u};
        Quad y = {b, a, i, ~b};
        Quad p = pixel(x, y), q = untouched(x, y), s = offsetSaturated(x, y);
        for (unsigned j = 0; j < 4; ++j) {
            uint32_t u = x[j], v = y[j];
            uint32_t sat = v > UINT32_MAX - u ? UINT32_MAX : u + v;
            if (p[j] != ((u + v) ^ ((u - v) & (u | v)))) return 1;
            if (q[j] != (u ^ v) || s[j] != (sat ^ v)) return 2;
            checksum += (uint64_t)p[j] + q[j] + s[j];
        }
        Octet src, deltas;
        for (unsigned j = 0; j < 8; ++j) {
            src[j] = (uint16_t)(a + j * 8191u);
            deltas[j] = (uint16_t)(b >> j);
        }
        Octet out = mirror(src, deltas);
        for (unsigned j = 0; j < 8; ++j) {
            if (out[j] != (uint16_t)(src[7-j] + deltas[j])) return 3;
            checksum += out[j];
        }
    }
    printf("c-simd samples=65536 shuffle=ok saturation=ok neighbor=ok mismatch=0 checksum=%llu\n",
           (unsigned long long)checksum);
    return 0;
}
