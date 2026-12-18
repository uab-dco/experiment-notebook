#!/usr/bin/env python3
"""What the user changes while the run is going, with the keys of the screen (see :mod:`enb._console.screen`): the time
that each character of the plots of the speed stands for (F7). The state is in the attribute of a class, not of the module,
so that it is not part of what a table sends to its workers."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

#: The seconds that a character of the plots of the speed stands for, to choose from: the plot has the same scale all the
#: experiment, begins with one character and grows to the left up to the width that it has, then shows the last part
SPEED_RESOLUTIONS = (1.0, 5.0, 10.0, 30.0, 60.0, 300.0, 900.0, 3600.0)
DEFAULT_SPEED_RESOLUTION = 10.0


class Controls:
    """The values that the keys change."""
    speed_resolution = DEFAULT_SPEED_RESOLUTION


def speed_resolution() -> float:
    """Seconds that a character of the plots of the speed stands for."""
    return Controls.speed_resolution


def next_speed_resolution() -> float:
    """Change the resolution of the plots to the next of `SPEED_RESOLUTIONS` (the first one after the last) and return it."""
    options = SPEED_RESOLUTIONS
    position = next((index for index, value in enumerate(options) if value > Controls.speed_resolution), 0)
    Controls.speed_resolution = options[position]
    return Controls.speed_resolution


#: The keys of the controls, from F5 on, with what they do (the screen writes them in its bottom border): the time that
#: each character of the plots of the speed stands for
SPEED_SCALE_KEY = "f7"


def shortcuts() -> list[tuple[str, str]]:
    """The keys that change something while the run goes on, as (key, what it does), in the order that they are written."""
    return [("F5", "CPU limit"), ("F6", "mem limit"), ("F7", "plot time scale")]


def handle_key(name: str) -> bool:
    """The key handler of the screen: True if it used the key."""
    if name == SPEED_SCALE_KEY:
        next_speed_resolution()
        return True
    return False
