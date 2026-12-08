# Builds the Rust crate with cargo and copies the shared library to build/, where the Python bindings look for it.
#
#   make            build it (cargo build --release; no network needed, the crate has no dependencies)
#   make clean      remove build/ and target/
#   make check      build and run the self-check of the Python bindings
#
# Override as needed, e.g. `make CARGO=~/.cargo/bin/cargo` or `make RUSTFLAGS="-C target-cpu=native"`
# (the default avoids target-cpu=native on purpose: the library may be copied to another machine of a cluster).

CARGO ?= cargo

UNAME := $(shell uname -s 2>/dev/null)
ifeq ($(UNAME),Darwin)
  CARGO_LIBRARY := libenbn.dylib
  LIBRARY := build/libenbn.dylib
else ifneq (,$(findstring MINGW,$(UNAME))$(findstring MSYS,$(UNAME)))
  CARGO_LIBRARY := enbn.dll
  LIBRARY := build/enbn.dll
else
  CARGO_LIBRARY := libenbn.so
  LIBRARY := build/libenbn.so
endif

all: $(LIBRARY)

$(LIBRARY): src/lib.rs Cargo.toml
	$(CARGO) build --release
	mkdir -p build
	cp target/release/$(CARGO_LIBRARY) $@

check: all
	python3 test_fastkernels.py

clean:
	rm -rf build target Cargo.lock

.PHONY: all check clean
