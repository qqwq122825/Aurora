#import <Foundation/Foundation.h>
#if !__has_feature(objc_arc)
#error ArcMeter requires Objective-C ARC
#endif

#ifdef __cplusplus
extern "C" {
#endif
extern void hikari_sub(void);
extern void hikari_nosplit(void);
static __weak id lastMeter;
static unsigned released;

unsigned meter_releases(void) { return released; }
int meter_alive(void) { return lastMeter != nil; }
#ifdef __cplusplus
}
#endif

@interface ArcMeter : NSObject
- (unsigned)read:(unsigned)value;
- (unsigned)offset:(unsigned)value;
@end

@implementation ArcMeter
- (instancetype)init {
    self = [super init];
    if (self) lastMeter = self;
    return self;
}

- (void)dealloc {
    ++released;
}

- (unsigned)read:(unsigned)value {
    hikari_nosplit();
    hikari_sub();
    return (value + 19u) ^ 37u;
}

- (unsigned)offset:(unsigned)value {
    hikari_sub();
    return value + 5u;
}
@end
