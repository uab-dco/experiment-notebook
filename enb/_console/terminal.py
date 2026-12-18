#!/usr/bin/env python3
"""Private: what the terminal that shows the live screen can draw, as far as the environment says."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import os
from typing import Mapping


def color_system(environ: Mapping[str, str] | None = None) -> str:
    """The `color_system` for the consoles that draw the live screen: `rich` takes a terminal for one of 16 colors unless its
    TERM says that it has more, and that is what happens in tmux (TERM `screen`, `tmux`) and in containers, where the
    purple becomes blue and the yellow and green are the bright ones of the palette of the terminal. A terminal that says
    that it has true color (COLORTERM) gets it, and tmux or kitty (or a 256 color TERM) at least 256 colors."""
    environ = os.environ if environ is None else environ
    if environ.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "truecolor"
    term = environ.get("TERM", "").lower()
    if "256color" in term or "kitty" in term or term.endswith("-direct"):
        return "auto"  # rich knows these
    if environ.get("TMUX") or term.startswith(("screen", "tmux")) or environ.get("KITTY_WINDOW_ID"):
        return "256"
    return "auto"
