// Numeric migration fixture. Use the original declarations with --hikari-methods,
// or compile a copy with USE_AURORA_MACROS to check the opt-in header spelling.
#ifdef __cplusplus
extern "C" {
#endif
#ifdef USE_AURORA_MACROS
#define AURORA_LEGACY_METHOD_SYNTAX
#include "AuroraMarkers.h"
#else
extern void hikari_sub(void);
extern void hikari_nosub(void);
extern void hikari_split(void);
extern void hikari_nosplit(void);
extern void hikari_nofla(void);
extern void hikari_nofw(void);
extern void hikari_nobcf(void);
extern void hikari_nofco(void);
extern void hikari_noindibr(void);
extern void hikari_nostrenc(void);
#endif

__attribute__((objc_root_class))
@interface Gauge
+ (unsigned)read:(unsigned)x;
+ (unsigned)fixed:(unsigned)x;
+ (unsigned)idle:(unsigned)x;
@end

@implementation Gauge
+ (unsigned)read:(unsigned)x {
    hikari_nosplit();
    hikari_split();
    hikari_sub();
    hikari_nofla();
    hikari_nofw();
    hikari_nostrenc();
    hikari_nofco();
    hikari_nobcf();
    hikari_noindibr();
    return (x + 19u) ^ 37u;
}
+ (unsigned)fixed:(unsigned)x {
    hikari_sub();
    hikari_nosub();
    return x + 1u;
}
+ (unsigned)idle:(unsigned)x {
    hikari_nobcf();
    return x ^ 83u;
}
@end

unsigned gauge_read(unsigned x) { return [Gauge read:x]; }
unsigned gauge_fixed(unsigned x) { return [Gauge fixed:x]; }
unsigned gauge_idle(unsigned x) { return [Gauge idle:x]; }
#ifdef __cplusplus
}
#endif
