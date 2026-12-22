__attribute__((annotate("sub"), annotate("split"), annotate("fla"), annotate("fw"),noinline))
unsigned marked_curve(unsigned x) {
    x &= 65535u;
    return x < 32768u ? x + 31u : (x ^ 87u);
}
__attribute__((annotate("sub"), annotate("nosub"),noinline))
unsigned original_curve(unsigned x) { return x + 2u; }
unsigned plain(unsigned x) { return x ^ 55u; }
