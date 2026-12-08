/* enbn: numeric kernels in C. See enbn.h for the rules of the interface. */
#include "enbn.h"

#include <math.h>
#include <string.h>

int enbn_abi_version(void) { return ENBN_ABI_VERSION; }

const char *enbn_backend(void) { return "c"; }

const char *enbn_error_message(int code) {
    switch (code) {
        case ENBN_OK: return "success";
        case ENBN_ERR_NULL_POINTER: return "a required pointer was NULL";
        case ENBN_ERR_INVALID: return "invalid argument";
        case ENBN_ERR_INTERNAL: return "internal error in the native library";
        default: return "unknown error code";
    }
}

/* ---- sum of squares and dot product, one definition per element type (macros keep it short) ---- */

/* Four independent accumulators let the CPU overlap the additions (a single running sum would be
 * limited by the latency of one addition). The summation order therefore differs from a plain loop:
 * results can differ from numpy's in the last bits for floating point input. */
#define ENBN_DEFINE_NUMERIC(SUFFIX, T)                                                           \
    int enbn_sum_squares_##SUFFIX(const T *x, size_t n, double *out) {                           \
        if (out == NULL || (x == NULL && n > 0)) return ENBN_ERR_NULL_POINTER;                   \
        double s0 = 0, s1 = 0, s2 = 0, s3 = 0;                                                   \
        size_t i = 0;                                                                            \
        for (; i + 4 <= n; i += 4) {                                                             \
            s0 += (double)x[i] * (double)x[i];                                                   \
            s1 += (double)x[i + 1] * (double)x[i + 1];                                           \
            s2 += (double)x[i + 2] * (double)x[i + 2];                                           \
            s3 += (double)x[i + 3] * (double)x[i + 3];                                           \
        }                                                                                        \
        for (; i < n; i++) s0 += (double)x[i] * (double)x[i];                                    \
        *out = (s0 + s1) + (s2 + s3);                                                            \
        return ENBN_OK;                                                                          \
    }                                                                                            \
    int enbn_dot_##SUFFIX(const T *x, const T *y, size_t n, double *out) {                       \
        if (out == NULL || (n > 0 && (x == NULL || y == NULL))) return ENBN_ERR_NULL_POINTER;    \
        double s0 = 0, s1 = 0, s2 = 0, s3 = 0;                                                   \
        size_t i = 0;                                                                            \
        for (; i + 4 <= n; i += 4) {                                                             \
            s0 += (double)x[i] * (double)y[i];                                                   \
            s1 += (double)x[i + 1] * (double)y[i + 1];                                           \
            s2 += (double)x[i + 2] * (double)y[i + 2];                                           \
            s3 += (double)x[i + 3] * (double)y[i + 3];                                           \
        }                                                                                        \
        for (; i < n; i++) s0 += (double)x[i] * (double)y[i];                                    \
        *out = (s0 + s1) + (s2 + s3);                                                            \
        return ENBN_OK;                                                                          \
    }

ENBN_DEFINE_NUMERIC(u8, uint8_t)
ENBN_DEFINE_NUMERIC(i8, int8_t)
ENBN_DEFINE_NUMERIC(u16, uint16_t)
ENBN_DEFINE_NUMERIC(i16, int16_t)
ENBN_DEFINE_NUMERIC(u32, uint32_t)
ENBN_DEFINE_NUMERIC(i32, int32_t)
ENBN_DEFINE_NUMERIC(f32, float)
ENBN_DEFINE_NUMERIC(f64, double)

/* ---- Hamming distance ---- */

/* Portable population count of a 64-bit word. Written out (instead of __builtin_popcountll) because without
 * -mpopcnt gcc calls a slow library routine, while this compiles to a few inline instructions everywhere. */
static inline uint64_t popcount64(uint64_t v) {
    v = v - ((v >> 1) & 0x5555555555555555ULL);
    v = (v & 0x3333333333333333ULL) + ((v >> 2) & 0x3333333333333333ULL);
    v = (v + (v >> 4)) & 0x0F0F0F0F0F0F0F0FULL;
    return (v * 0x0101010101010101ULL) >> 56;
}

int enbn_hamming_distance(const uint8_t *a, const uint8_t *b, size_t n, uint64_t *out) {
    if (out == NULL || (n > 0 && (a == NULL || b == NULL))) return ENBN_ERR_NULL_POINTER;
    uint64_t total = 0;
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        uint64_t u, v;
        memcpy(&u, a + i, 8); /* memcpy: no alignment assumption, compiles to a plain load */
        memcpy(&v, b + i, 8);
        total += popcount64(u ^ v);
    }
    for (; i < n; i++) total += popcount64((uint64_t)(a[i] ^ b[i]));
    *out = total;
    return ENBN_OK;
}

/* ---- byte histogram and entropy ---- */

int enbn_byte_histogram(const uint8_t *buf, size_t n, uint64_t *counts) {
    if (counts == NULL || (n > 0 && buf == NULL)) return ENBN_ERR_NULL_POINTER;
    memset(counts, 0, 256 * sizeof(uint64_t));
    for (size_t i = 0; i < n; i++) counts[buf[i]]++;
    return ENBN_OK;
}

int enbn_byte_entropy(const uint8_t *buf, size_t n, double *out) {
    if (out == NULL || (n > 0 && buf == NULL)) return ENBN_ERR_NULL_POINTER;
    uint64_t counts[256];
    int status = enbn_byte_histogram(buf, n, counts);
    if (status != ENBN_OK) return status;
    double entropy = 0;
    for (int v = 0; v < 256; v++) {
        if (counts[v] > 0) {
            double p = (double)counts[v] / (double)n;
            entropy -= p * log2(p);
        }
    }
    *out = entropy;
    return ENBN_OK;
}

int enbn_debug_fail(int mode) {
    switch (mode) {
        case 0: return ENBN_OK;
        case 1: return ENBN_ERR_INVALID;
        default: return ENBN_ERR_INTERNAL;
    }
}
