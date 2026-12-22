// The two declarations carry opposite directives in both orders.
// The opted-out function must not become a second active selection.
#ifdef __cplusplus
extern "C" {
#endif
__attribute__((annotate("bcf"), annotate("nofco"), annotate("indibr"),
               annotate("nostrenc"), annotate("sub")))
unsigned opted_out(unsigned x);
__attribute__((noinline, annotate("nobcf"), annotate("fco"), annotate("noindibr"),
               annotate("strenc"), annotate("nosub")))
unsigned opted_out(unsigned x) { return x + 19u; }

__attribute__((noinline, annotate("sub")))
unsigned selected(unsigned x) { return x ^ 37u; }
#ifdef __cplusplus
}
#endif
