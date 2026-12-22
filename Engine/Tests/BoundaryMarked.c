// Only the first helper is selected. The public entry point is the client ABI.
static inline unsigned weighted(unsigned, unsigned) __attribute__((__annotate__("sub")));
static inline unsigned weighted(unsigned value, unsigned gain) {
    return (value * gain) ^ 37u;
}
static inline unsigned bias(unsigned value) { return value + 19u; }

unsigned display(unsigned value, unsigned gain) {
    return weighted(value, gain) + bias(value);
}
unsigned neighbor(unsigned value, unsigned gain) {
    return bias(value ^ gain);
}
