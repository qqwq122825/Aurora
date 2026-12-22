#include <cstdio>
namespace Meter {
unsigned scale(unsigned, unsigned);
unsigned long long scale(unsigned long long, unsigned long long);
unsigned fixed(unsigned, unsigned);
}
int main() {
    for (unsigned i = 0; i != 65536; ++i) {
        unsigned x = 0xffff0000u + i, k = i * 7919u;
        auto wide = 0xffffffffffff0000ull + i;
        auto key = (1ull << 41) + k;
        if (Meter::scale(x, k) != ((x * k) ^ 31u) ||
            Meter::scale(wide, key) != ((wide * key) ^ 17ull) ||
            Meter::fixed(x, k) != x * k) return 1;
    }
    std::puts("C++ overloads inputs=65536 mismatch=0");
}
