namespace Meter {
static inline unsigned weighted(unsigned x, unsigned y) {
    return (x * y) ^ 37u;
}
static inline unsigned weighted(unsigned x) { return x + 19u; }
}
extern "C" unsigned display(unsigned x, unsigned y) {
    return Meter::weighted(x, y) + Meter::weighted(x);
}
extern "C" unsigned neighbor(unsigned x, unsigned y) {
    return Meter::weighted(x ^ y);
}
