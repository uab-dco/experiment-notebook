#!/usr/bin/env python3
"""The guard that the scripts written by the tests need on Windows."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import ast
import os
import textwrap


def guard(text: str) -> str:
    """The dedented script `text`. On Windows, its statements other than imports and definitions are put under
    `if __name__ == "__main__":`, as users have to do there (the processes of the pool import the script again). Elsewhere
    the script stays without it, as most scripts are written."""
    text = textwrap.dedent(text)
    if os.name != "nt":
        return text
    lines = text.split("\n")
    definitions = (ast.Import, ast.ImportFrom, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    guarded = False
    # From the last statement to the first, so that the line numbers of those before stay valid
    for node in reversed(ast.parse(text).body):
        first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
        if isinstance(node, definitions):
            continue
        block = ["    " + line for line in lines[first:node.end_lineno]]
        lines[first:node.end_lineno] = ['if __name__ == "__main__":'] + block
        guarded = True
    return "\n".join(lines) if guarded else text
