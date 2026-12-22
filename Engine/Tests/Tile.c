// Small tile statistics. Keep each reduction and each zero-count contract intact.
typedef unsigned U4 __attribute__((ext_vector_type(4)));
typedef int I4 __attribute__((ext_vector_type(4)));

__attribute__((noinline, annotate("sub")))
unsigned tile_score(U4 v, unsigned gain) {
    unsigned sum = __builtin_reduce_add(v);
    return (sum * gain) ^ (unsigned)__builtin_popcount(sum);
}

__attribute__((noinline))
unsigned totals(U4 v) {
    return __builtin_reduce_mul(v) ^ __builtin_reduce_and(v) ^
           __builtin_reduce_or(v) ^ __builtin_reduce_xor(v);
}

__attribute__((noinline))
unsigned extrema(U4 u, I4 s) {
    return (__builtin_reduce_max(u) - __builtin_reduce_min(u)) +
           ((unsigned)__builtin_reduce_max(s) - (unsigned)__builtin_reduce_min(s));
}

__attribute__((noinline))
unsigned flags(unsigned x) {
    unsigned leading = x ? (unsigned)__builtin_clz(x) : 32u;
    unsigned trailing = x ? (unsigned)__builtin_ctz(x) : 32u;
    return (leading + trailing) ^ __builtin_bswap32(x) ^ __builtin_bitreverse32(x);
}

__attribute__((noinline))
unsigned record_tile(const U4 *tile, unsigned *out, unsigned weight) {
    unsigned n = __builtin_reduce_add(*tile);
    unsigned sample = n * weight + (unsigned)__builtin_popcount(n);
    *out = sample;
    return n;
}

__attribute__((noinline))
unsigned untouched(unsigned x) { return x + 7u; }
