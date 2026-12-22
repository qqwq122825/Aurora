#ifndef AURORA_MARKERS_H
#define AURORA_MARKERS_H
#if !defined(__clang__)
#error Aurora source markers require Clang
#endif
/* Place AURORA_FUNCTION on C and C++ definitions, once per requested step. */
#define AURORA_FUNCTION(step) __attribute__((annotate("aurora:" #step)))
/* Use a statement inside an Objective-C method, not a method attribute. */
#define AURORA_METHOD(step) ((void)__builtin_annotation(0, "aurora:" #step))

/* Explicit compatibility mode replaces legacy marker declarations. Do not
   define it in a unit that declares functions with these names. */
#if defined(__OBJC__) && defined(AURORA_LEGACY_METHOD_SYNTAX)
#define hikari_sub()     AURORA_METHOD(sub)
#define hikari_split()   AURORA_METHOD(split)
#define hikari_fla()     AURORA_METHOD(fla)
#define hikari_fw()      AURORA_METHOD(fw)
#define hikari_nosub()   AURORA_METHOD(nosub)
#define hikari_nosplit() AURORA_METHOD(nosplit)
#define hikari_nofla()   AURORA_METHOD(nofla)
#define hikari_nofw()    AURORA_METHOD(nofw)
/* Exclusions only: none of these steps is implemented by Aurora. */
#define hikari_nobcf()    AURORA_METHOD(nobcf)
#define hikari_nofco()    AURORA_METHOD(nofco)
#define hikari_noindibr() AURORA_METHOD(noindibr)
#define hikari_nostrenc() AURORA_METHOD(nostrenc)
#endif
#endif
