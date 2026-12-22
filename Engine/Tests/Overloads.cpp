namespace Meter {
__attribute__((noinline)) unsigned scale(unsigned x, unsigned k) {
    return (x * k) ^ 31u;
}
__attribute__((noinline)) unsigned long long scale(unsigned long long x, unsigned long long k) {
    return (x * k) ^ 17ull;
}
__attribute__((noinline, annotate("nosub"))) unsigned fixed(unsigned x, unsigned k) {
    return x * k;
}
}
