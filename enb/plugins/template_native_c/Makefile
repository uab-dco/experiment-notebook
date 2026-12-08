# Builds the shared library build/libenbn.so (build/libenbn.dylib on macOS, build/enbn.dll on Windows).
#
#   make            build it
#   make clean      remove build/
#   make check      build and run the self-check of the Python bindings
#
# Override the usual variables as needed, e.g. `make CC=clang` or `make CFLAGS="-O2 -fPIC -mpopcnt"`.
# The default flags avoid -march=native on purpose: the library may be copied to another machine of a cluster.

CC      ?= cc
CFLAGS  ?= -O3 -fPIC -std=c11 -Wall -Wextra -Werror -fvisibility=hidden
LDLIBS  ?= -lm

UNAME := $(shell uname -s 2>/dev/null)
ifeq ($(UNAME),Darwin)
  LIBRARY := build/libenbn.dylib
  SHARED  := -dynamiclib
else ifneq (,$(findstring MINGW,$(UNAME))$(findstring MSYS,$(UNAME)))
  LIBRARY := build/enbn.dll
  SHARED  := -shared
else
  LIBRARY := build/libenbn.so
  SHARED  := -shared
endif

all: $(LIBRARY)

$(LIBRARY): src/enbn.c src/enbn.h
	mkdir -p build
	$(CC) $(CFLAGS) $(SHARED) -o $@ src/enbn.c $(LDLIBS)

check: all
	python3 test_fastkernels.py

clean:
	rm -rf build

.PHONY: all check clean
