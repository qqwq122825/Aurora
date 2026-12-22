// Two ABI symbols have the same readable spelling. Only the local one inlines.
// This C-linkage fixture supplies the second ABI name without another C++ declaration.
extern "C" __attribute__((noinline)) unsigned _ZN5Meter5scaleEjj(unsigned x, unsigned y) {
    return x * y + 3u;
}

namespace Meter {
static inline unsigned scale(unsigned x, unsigned y) { return x + y; }
}

extern "C" unsigned value(unsigned x, unsigned y) {
    return Meter::scale(x, y);
}
