#!/usr/bin/env python3
"""For the tests of what the terminal shows: `from full_glyphs import setUpModule` makes them see the full set of
characters, as in most terminals (the plain Windows console would get the basic one, see enb._console.terminal)."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import os
import unittest
from unittest import mock


def setUpModule():
    patcher = mock.patch.dict(os.environ, {"ENB_GLYPHS": "full"})
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)
