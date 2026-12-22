namespace AuroraTest {
__attribute__((annotate("sub"), annotate("split"), annotate("nosplit"), noinline))
unsigned mix(unsigned v, unsigned k) noexcept { return (v ^ k) + 19u; }
}
extern "C" unsigned pair_sum(unsigned a, unsigned b) {
    return AuroraTest::mix(a, b);
}
