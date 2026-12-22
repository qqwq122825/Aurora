// Attach independent options to declarations before the shared definitions.
#include "AuroraMarkers.h"
AURORA_FUNCTION(fw_times=2) AURORA_FUNCTION(fw_prob=100)
unsigned project(unsigned, unsigned);

AURORA_FUNCTION(fw) AURORA_FUNCTION(fw_times=1)
unsigned neighbor(unsigned, unsigned);

#include "Forward.c"
