// Inventory only: one old-style directive per method, plus an ordinary call.
extern void hikari_sub(void);
extern void hikari_bcf(void);
extern void hikari_fla(void);
extern void hikari_fco(void);
extern void hikari_fw(void);
extern void hikari_indibr(void);
extern void hikari_split(void);
extern void hikari_strenc(void);
extern void hikari_nosub(void);
extern void hikari_nobcf(void);
extern void hikari_nofla(void);
extern void hikari_nofco(void);
extern void hikari_nofw(void);
extern void hikari_noindibr(void);
extern void hikari_nosplit(void);
extern void hikari_nostrenc(void);
extern void hikari_real(void);
__attribute__((objc_root_class))
@interface Inventory
+ (void)sub;
+ (void)bcf;
+ (void)fla;
+ (void)fco;
+ (void)fw;
+ (void)indibr;
+ (void)split;
+ (void)strenc;
+ (void)nosub;
+ (void)nobcf;
+ (void)nofla;
+ (void)nofco;
+ (void)nofw;
+ (void)noindibr;
+ (void)nosplit;
+ (void)nostrenc;
+ (void)ordinary;
@end

@implementation Inventory
+ (void)sub { hikari_sub(); }
+ (void)bcf { hikari_bcf(); }
+ (void)fla { hikari_fla(); }
+ (void)fco { hikari_fco(); }
+ (void)fw { hikari_fw(); }
+ (void)indibr { hikari_indibr(); }
+ (void)split { hikari_split(); }
+ (void)strenc { hikari_strenc(); }
+ (void)nosub { hikari_nosub(); }
+ (void)nobcf { hikari_nobcf(); }
+ (void)nofla { hikari_nofla(); }
+ (void)nofco { hikari_nofco(); }
+ (void)nofw { hikari_nofw(); }
+ (void)noindibr { hikari_noindibr(); }
+ (void)nosplit { hikari_nosplit(); }
+ (void)nostrenc { hikari_nostrenc(); }
+ (void)ordinary { hikari_real(); }
@end
