// Legacy Objective-C: no Aurora header or macros.
// Non-ASCII characters (方法) before the calls exercise byte offsets.
#ifdef __cplusplus
extern "C" {
#endif
extern void hikari_sub(void);
extern void hikari_split(void);
extern void hikari_nosplit(void);
extern void hikari_fla(void);
extern void hikari_nosub(void);
extern void hikari_fw(void);
// Unreserved, real external functions. Both must still run.
extern void hikari_nofw(void);
extern unsigned hikari_other(unsigned);

__attribute__((objc_root_class))
@interface LegacySensor
+ (unsigned)level:(unsigned)value;
+ (unsigned)offset:(unsigned)value;
+ (unsigned)original:(unsigned)value;
+ (unsigned)business:(unsigned)value;
@end

@implementation LegacySensor
+ (unsigned)level:(unsigned)value {
    hikari_sub();
    hikari_split();
    hikari_fla();
    return (value + 13u) ^ 17u;
}
+ (unsigned)offset:(unsigned)value {
    hikari_split();
    hikari_nosplit();
    hikari_sub();
    hikari_fw();
    return value + 5u;
}
+ (unsigned)original:(unsigned)value {
    hikari_sub();
    hikari_nosub();
    return value + 7u;
}
+ (unsigned)business:(unsigned)value {
    hikari_nofw();
    return hikari_other(value);
}
@end
unsigned legacy_level(unsigned x) { return [LegacySensor level:x]; }
unsigned legacy_offset(unsigned x) { return [LegacySensor offset:x]; }
unsigned legacy_original(unsigned x) { return [LegacySensor original:x]; }
unsigned legacy_business(unsigned x) { return [LegacySensor business:x]; }
#ifdef __cplusplus
}
#endif
