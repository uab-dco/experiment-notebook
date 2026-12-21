/* enbn: a few numeric kernels written in C, meant to be called from Python (see ../fastkernels/).
 *
 * The C ABI declared here is the contract with the Python bindings. The Rust template of enb
 * (`enb install native-rust`) exports exactly the same functions, so the same Python code binds either.
 *
 * Rules that every function follows (they are what makes the library safe to call from Python):
 *   - The caller (Python) allocates all the memory, including the outputs. The library never allocates,
 *     never frees and never keeps a pointer after returning.
 *   - Inputs are const pointers to C-contiguous, aligned, native-endian buffers; `n` is the number of elements.
 *   - Every function returns an ENBN_* code (0 means success) and writes its result through an output pointer.
 *     Nothing is printed, nothing calls exit() or abort(), and errors never crash the process.
 *   - Functions are reentrant: they do not touch global state, so they can run in several threads at once.
 */
#ifndef ENBN_H
#define ENBN_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  define ENBN_API __declspec(dllexport)
#else
#  define ENBN_API __attribute__((visibility("default")))
#endif

/* Bump this when a signature changes: the Python bindings refuse a library with a different version. */
#define ENBN_ABI_VERSION 1

/* Return codes */
#define ENBN_OK 0
#define ENBN_ERR_NULL_POINTER 1  /* a required pointer was NULL (a NULL data pointer is accepted only if n == 0) */
#define ENBN_ERR_INVALID 2       /* an argument has an invalid value */
#define ENBN_ERR_INTERNAL 3      /* unexpected failure inside the library (in Rust, a caught panic) */

ENBN_API int enbn_abi_version(void);
/* Short name of the implementation language: "c" here, "rust" in the Rust template. Static string. */
ENBN_API const char *enbn_backend(void);
/* Static, human-readable text of a return code. Never NULL. */
ENBN_API const char *enbn_error_message(int code);

/* Sum of the squares of x[0..n), accumulated in double precision. One function per element type:
 * u8 i8 u16 i16 u32 i32 f32 f64. */
#define ENBN_DECLARE_NUMERIC(SUFFIX, T) \
    ENBN_API int enbn_sum_squares_##SUFFIX(const T *x, size_t n, double *out); \
    ENBN_API int enbn_dot_##SUFFIX(const T *x, const T *y, size_t n, double *out);

ENBN_DECLARE_NUMERIC(u8, uint8_t)
ENBN_DECLARE_NUMERIC(i8, int8_t)
ENBN_DECLARE_NUMERIC(u16, uint16_t)
ENBN_DECLARE_NUMERIC(i16, int16_t)
ENBN_DECLARE_NUMERIC(u32, uint32_t)
ENBN_DECLARE_NUMERIC(i32, int32_t)
ENBN_DECLARE_NUMERIC(f32, float)
ENBN_DECLARE_NUMERIC(f64, double)

/* Number of differing bits between the byte strings a[0..n) and b[0..n). */
ENBN_API int enbn_hamming_distance(const uint8_t *a, const uint8_t *b, size_t n, uint64_t *out);

/* counts[v] = number of bytes equal to v in buf[0..n). `counts` must point to 256 uint64_t. */
ENBN_API int enbn_byte_histogram(const uint8_t *buf, size_t n, uint64_t *counts);

/* Shannon entropy of the byte values of buf[0..n), in bits per byte (0 for n == 0). */
ENBN_API int enbn_byte_entropy(const uint8_t *buf, size_t n, double *out);

/* Only for testing the error path: mode 0 succeeds, mode 1 returns ENBN_ERR_INVALID, mode 2 simulates an
 * internal failure (the Rust implementation really panics inside, and the panic is caught). */
ENBN_API int enbn_debug_fail(int mode);

#ifdef __cplusplus
}
#endif

#endif /* ENBN_H */
