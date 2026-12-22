#!/usr/bin/env python3
"""For the tests of what the terminal shows: `from full_glyphs import setUpModule` makes them see the full set of
characters, as in most terminals (the plain Windows console would get the basic one, see enb._console.terminal), and a
width of the consoles that rich makes that is the one of the terminals of Linux (rich takes one column from what it
believes to be the legacy console of Windows, which is what a pipe of CI looks like)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import os
import unittest
from unittest import mock


def setUpModule():
    for patcher in (mock.patch.dict(os.environ, {"ENB_GLYPHS": "full"}),
                    mock.patch("rich.console.detect_legacy_windows", return_value=False)):
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)
