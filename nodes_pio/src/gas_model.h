/* Int8 gas / no-gas model for one node. Plain C, no libraries, no malloc.
 * Input: the last 10 s of MQ-2 readings (100 values in mV, oldest first). It looks at how
 * unsteady the signal is, not how high, so it does not need to learn the normal level. */
#ifndef GAS_MODEL_H
#define GAS_MODEL_H
#include <stdint.h>
#define GM_WINDOW 100
#ifdef __cplusplus
extern "C" {
#endif
int8_t gm_score(const uint16_t mv[GM_WINDOW]);   /* raw int8 output of the network */
float  gm_probability(int8_t score);             /* 0-1, for display only */
int    gm_update(int8_t score);                  /* once per second; 1 = gas (with a short delay rule) */
#ifdef __cplusplus
}
#endif
#endif
