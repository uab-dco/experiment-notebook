#!/usr/bin/env python3
"""Helpers for test_persistence_db.py (kept in an importable module so that their
instances can be pickled in object columns when the test is run as a script).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/03/01"


class Obj:
    """Comparable object stored in a column with object values."""

    def __init__(self, v):
        self.v = v

    def __eq__(self, other):
        return isinstance(other, Obj) and other.v == self.v
