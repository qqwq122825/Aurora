#pragma once
#ifdef __cplusplus
extern "C" {
#endif
extern void hikari_sub(void);
extern void hikari_nosub(void);
extern void hikari_other(void); // Ordinary function: never a reserved marker.
unsigned meter_value(unsigned);
unsigned meter_fixed(unsigned);
const char *meter_path(void);
#ifdef __cplusplus
}
#endif
