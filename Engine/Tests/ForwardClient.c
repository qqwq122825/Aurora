#include <stdint.h>
#include <stdio.h>

unsigned project(unsigned, unsigned);
unsigned direct(unsigned);
unsigned neighbor(unsigned, unsigned);

int main(void) {
    unsigned errors = 0;
    uint32_t sum = 0;
    for (uint32_t i = 0; i < 65536; ++i) {
        const uint32_t x = i * 65537u, y = i * 2654435761u;
        const uint32_t a = (x ^ y) + 19u;
        const uint32_t b = (y ^ (x + 3u)) + 19u;
        const uint32_t actual = project(x, y);
        errors += actual != (((a + b) * 7u) ^ 0x55u);
        errors += direct(x) != ((x * 7u) ^ 0x55u);
        errors += neighbor(x, y) != a + 7u;
        sum += actual;
    }
    printf("fw inputs=65536 mismatch=%u checksum=%08x\n", errors, sum);
    return errors != 0;
}
