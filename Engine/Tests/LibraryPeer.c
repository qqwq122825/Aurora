// A vetoed annotation does not consume the library's single selection.
__attribute__((annotate("sub"), annotate("nosub")))
unsigned library_peer(unsigned x) { return x * 3u; }
