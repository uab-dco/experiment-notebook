#!/usr/bin/env bash
# Run `enb install --list` and remove ANSI color sequences from the output.
enb install --list | sed -r $'s/\x1B\\[[0-9;]*[mK]//g'