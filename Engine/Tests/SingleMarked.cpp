// Both overloads carry source annotations. Only one remains active.
namespace Meter {
__attribute__((__annotate__("sub"), noinline))
unsigned weighted(unsigned x, unsigned y);
unsigned weighted(unsigned x, unsigned y) { return (x * y) ^ 37u; }

__attribute__((__annotate__("nosub"), __annotate__("sub"), noinline))
unsigned weighted(unsigned x) { return x + 19u; }
}

extern "C" unsigned display(unsigned x, unsigned y) {
    return Meter::weighted(x, y) + Meter::weighted(x);
}
extern "C" unsigned neighbor(unsigned x, unsigned y) {
    return Meter::weighted(x ^ y);
}
