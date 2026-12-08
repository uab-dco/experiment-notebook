//! enbn: numeric kernels in Rust, exported through the C ABI so that Python can call them with ctypes.
//!
//! This crate exports exactly the same functions as the C template of enb (`enb install native-c`), so the same
//! Python bindings (`fastkernels`) load either library. The rules of the interface:
//!
//! * The caller (Python) allocates all the memory, including the outputs. The library never allocates memory that
//!   the caller has to free, and never keeps a pointer after returning.
//! * Inputs are pointers to C-contiguous, aligned, native-endian buffers; `n` is the number of elements.
//! * Every function returns an `ENBN_*` code (0 is success) and writes its result through an output pointer.
//! * A panic must never unwind into Python (that is undefined behavior): every function runs its body through
//!   `guard`, which catches the panic and returns `ENBN_ERR_INTERNAL`.
//! * Functions are reentrant (no global state), so they may run in several threads at once.

use std::os::raw::{c_char, c_int};
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::slice;

const ENBN_ABI_VERSION: c_int = 1;

const ENBN_OK: c_int = 0;
const ENBN_ERR_NULL_POINTER: c_int = 1;
const ENBN_ERR_INVALID: c_int = 2;
const ENBN_ERR_INTERNAL: c_int = 3;

/// Run `body`, returning its code; a panic inside it becomes `ENBN_ERR_INTERNAL`.
fn guard<F: FnOnce() -> c_int>(body: F) -> c_int {
    catch_unwind(AssertUnwindSafe(body)).unwrap_or(ENBN_ERR_INTERNAL)
}

/// A slice over `n` elements at `ptr`, or None if `ptr` is NULL and `n > 0`. For `n == 0` the pointer is not used
/// (a NULL pointer is not a valid slice pointer in Rust), so an empty slice is returned.
unsafe fn input<'a, T>(ptr: *const T, n: usize) -> Option<&'a [T]> {
    if n == 0 {
        Some(&[])
    } else if ptr.is_null() {
        None
    } else {
        Some(slice::from_raw_parts(ptr, n))
    }
}

#[no_mangle]
pub extern "C" fn enbn_abi_version() -> c_int {
    ENBN_ABI_VERSION
}

/// Static, NUL-terminated strings: they live for the whole program, so returning pointers to them is fine.
#[no_mangle]
pub extern "C" fn enbn_backend() -> *const c_char {
    b"rust\0".as_ptr() as *const c_char
}

#[no_mangle]
pub extern "C" fn enbn_error_message(code: c_int) -> *const c_char {
    let message: &'static [u8] = match code {
        ENBN_OK => b"success\0",
        ENBN_ERR_NULL_POINTER => b"a required pointer was NULL\0",
        ENBN_ERR_INVALID => b"invalid argument\0",
        ENBN_ERR_INTERNAL => b"internal error in the native library\0",
        _ => b"unknown error code\0",
    };
    message.as_ptr() as *const c_char
}

/// Sum of squares and dot product, one pair of exported functions per element type (macro-generated).
/// Four independent accumulators let the CPU overlap the additions.
macro_rules! define_numeric {
    ($sum_squares:ident, $dot:ident, $t:ty) => {
        #[no_mangle]
        pub unsafe extern "C" fn $sum_squares(x: *const $t, n: usize, out: *mut f64) -> c_int {
            guard(|| {
                if out.is_null() {
                    return ENBN_ERR_NULL_POINTER;
                }
                let x = match input(x, n) {
                    Some(x) => x,
                    None => return ENBN_ERR_NULL_POINTER,
                };
                let mut s = [0.0f64; 4];
                let mut chunks = x.chunks_exact(4);
                for c in &mut chunks {
                    for k in 0..4 {
                        let v = c[k] as f64;
                        s[k] += v * v;
                    }
                }
                for &v in chunks.remainder() {
                    let v = v as f64;
                    s[0] += v * v;
                }
                *out = (s[0] + s[1]) + (s[2] + s[3]);
                ENBN_OK
            })
        }

        #[no_mangle]
        pub unsafe extern "C" fn $dot(x: *const $t, y: *const $t, n: usize, out: *mut f64) -> c_int {
            guard(|| {
                if out.is_null() {
                    return ENBN_ERR_NULL_POINTER;
                }
                let (x, y) = match (input(x, n), input(y, n)) {
                    (Some(x), Some(y)) => (x, y),
                    _ => return ENBN_ERR_NULL_POINTER,
                };
                let mut s = [0.0f64; 4];
                let mut xc = x.chunks_exact(4);
                let mut yc = y.chunks_exact(4);
                for (a, b) in (&mut xc).zip(&mut yc) {
                    for k in 0..4 {
                        s[k] += (a[k] as f64) * (b[k] as f64);
                    }
                }
                for (&a, &b) in xc.remainder().iter().zip(yc.remainder()) {
                    s[0] += (a as f64) * (b as f64);
                }
                *out = (s[0] + s[1]) + (s[2] + s[3]);
                ENBN_OK
            })
        }
    };
}

define_numeric!(enbn_sum_squares_u8, enbn_dot_u8, u8);
define_numeric!(enbn_sum_squares_i8, enbn_dot_i8, i8);
define_numeric!(enbn_sum_squares_u16, enbn_dot_u16, u16);
define_numeric!(enbn_sum_squares_i16, enbn_dot_i16, i16);
define_numeric!(enbn_sum_squares_u32, enbn_dot_u32, u32);
define_numeric!(enbn_sum_squares_i32, enbn_dot_i32, i32);
define_numeric!(enbn_sum_squares_f32, enbn_dot_f32, f32);
define_numeric!(enbn_sum_squares_f64, enbn_dot_f64, f64);

/// Number of differing bits between the byte strings `a[0..n)` and `b[0..n)`.
#[no_mangle]
pub unsafe extern "C" fn enbn_hamming_distance(a: *const u8, b: *const u8, n: usize, out: *mut u64) -> c_int {
    guard(|| {
        if out.is_null() {
            return ENBN_ERR_NULL_POINTER;
        }
        let (a, b) = match (input(a, n), input(b, n)) {
            (Some(a), Some(b)) => (a, b),
            _ => return ENBN_ERR_NULL_POINTER,
        };
        let mut total: u64 = 0;
        let mut ac = a.chunks_exact(8);
        let mut bc = b.chunks_exact(8);
        for (u, v) in (&mut ac).zip(&mut bc) {
            // from_ne_bytes on a copy of the 8 bytes: no alignment requirement
            let u = u64::from_ne_bytes(u.try_into().unwrap());
            let v = u64::from_ne_bytes(v.try_into().unwrap());
            total += (u ^ v).count_ones() as u64;
        }
        for (&u, &v) in ac.remainder().iter().zip(bc.remainder()) {
            total += (u ^ v).count_ones() as u64;
        }
        *out = total;
        ENBN_OK
    })
}

/// `counts[v]` = number of bytes equal to `v` in `buf[0..n)`. `counts` must point to 256 `u64`.
#[no_mangle]
pub unsafe extern "C" fn enbn_byte_histogram(buf: *const u8, n: usize, counts: *mut u64) -> c_int {
    guard(|| {
        if counts.is_null() {
            return ENBN_ERR_NULL_POINTER;
        }
        let buf = match input(buf, n) {
            Some(b) => b,
            None => return ENBN_ERR_NULL_POINTER,
        };
        let counts = slice::from_raw_parts_mut(counts, 256);
        counts.fill(0);
        for &byte in buf {
            counts[byte as usize] += 1;
        }
        ENBN_OK
    })
}

/// Shannon entropy of the byte values of `buf[0..n)`, in bits per byte (0 for `n == 0`).
#[no_mangle]
pub unsafe extern "C" fn enbn_byte_entropy(buf: *const u8, n: usize, out: *mut f64) -> c_int {
    guard(|| {
        if out.is_null() {
            return ENBN_ERR_NULL_POINTER;
        }
        let mut counts = [0u64; 256];
        let status = enbn_byte_histogram(buf, n, counts.as_mut_ptr());
        if status != ENBN_OK {
            return status;
        }
        let mut entropy = 0.0f64;
        for &count in counts.iter().filter(|&&c| c > 0) {
            let p = count as f64 / n as f64;
            entropy -= p * p.log2();
        }
        *out = entropy;
        ENBN_OK
    })
}

/// Only for testing the error path: mode 0 succeeds, mode 1 returns `ENBN_ERR_INVALID`, any other mode panics
/// inside, and the panic is caught by `guard` and returned as `ENBN_ERR_INTERNAL`.
#[no_mangle]
pub extern "C" fn enbn_debug_fail(mode: c_int) -> c_int {
    guard(|| match mode {
        0 => ENBN_OK,
        1 => ENBN_ERR_INVALID,
        _ => panic!("enbn_debug_fail: simulated internal failure"),
    })
}
