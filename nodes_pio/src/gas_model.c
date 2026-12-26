#include "gas_model.h"
#include "gas_model_data.h"
#include <math.h>

/* 4 features, after removing the straight-line trend: spread, range, mean step between
 * readings, mean step between 1 s averages. Same as tinyml/windows.py. */
static void features(const uint16_t *mv, float f[4]) {
    float mean = 0, slope = 0, var = 0, lo = 1e9f, hi = -1e9f, step = 0, slow = 0, prev = 0, sec = 0, prev_sec = 0;
    for (int i = 0; i < GM_WINDOW; i++) { mean += mv[i]; slope += mv[i] * (i - 49.5f); }
    mean /= GM_WINDOW;
    slope /= 83325.0f;                                   /* sum of (i - 49.5)^2 */
    for (int i = 0; i < GM_WINDOW; i++) {
        float d = mv[i] - mean - slope * (i - 49.5f);
        var += d * d;
        if (d < lo) lo = d;
        if (d > hi) hi = d;
        if (i) step += fabsf(d - prev);
        prev = d;
        sec += d / 10;
        if (i % 10 == 9) {
            if (i > 9) slow += fabsf(sec - prev_sec);
            prev_sec = sec; sec = 0;
        }
    }
    f[0] = sqrtf(var / GM_WINDOW); f[1] = hi - lo; f[2] = step / 99; f[3] = slow / 9;
}

static int32_t clampi(int32_t v, int32_t lo, int32_t hi) { return v < lo ? lo : v > hi ? hi : v; }

/* round(acc * mult * 2^shift / 2^31), integers only (same rule as TensorFlow Lite) */
static int32_t requantize(int32_t acc, int32_t mult, int shift) {
    int total = 31 - shift;
    return (int32_t)(((int64_t)acc * mult + ((int64_t)1 << (total - 1))) >> total);
}

int8_t gm_score(const uint16_t mv[GM_WINDOW]) {
    float f[4];
    int8_t a[8], b[8];
    features(mv, f);
    for (int k = 0; k < 4; k++) {
        float x = (logf(f[k] < 1e-3f ? 1e-3f : f[k]) - gm_mu[k]) / gm_sd[k] / GM_IN_SCALE;
        x = floorf(x + 0.5f) + GM_IN_ZP;
        a[k] = (int8_t)(x < -128.0f ? -128.0f : x > 127.0f ? 127.0f : x);
    }
    for (int l = 0; l < GM_N_LAYERS; l++) {
        const gm_layer *L = &gm_layers[l];
        for (int o = 0; o < L->n_out; o++) {
            int32_t acc = L->b[o];
            for (int i = 0; i < L->n_in; i++) acc += (a[i] - L->in_zp) * L->w[o * L->n_in + i];
            b[o] = (int8_t)clampi(requantize(acc, L->mult[o], L->shift[o]) + L->out_zp, L->relu ? L->out_zp : -128, 127);
        }
        for (int o = 0; o < L->n_out; o++) a[o] = b[o];
    }
    return a[0];
}

float gm_probability(int8_t s) { return 1.0f / (1.0f + expf(-(s - GM_OUT_ZP) * GM_OUT_SCALE)); }

int gm_update(int8_t score) {
    static int on = 0, run = 0;
    run = (score >= GM_THRESHOLD) != on ? run + 1 : 0;
    if (run >= (on ? GM_OFF_S : GM_ON_S)) { on = !on; run = 0; }
    return on;
}
