#!/usr/bin/env python3
"""One screen for a whole `enb run`: `enb run` takes the alternate screen of the terminal before its first stage and gives
it back when everything ended (see :class:`HostScreen`), and the stages that run meanwhile draw on it without taking or
giving it (see :func:`begin_stage`), so that the terminal never goes back and forth between them.

What a stage would leave in the terminal when it ends (its log, its summary and what is printed after them) would be
drawn over by the next one, so it goes to a file of the project, the transcript, that `enb run` writes to the terminal
once it has given the screen back.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/21"

import atexit
import codecs
import os
import re
import subprocess
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Any, TextIO

#: Environment variable that `enb run` sets in the stages that draw on its screen: the path of the transcript
VARIABLE = "ENB_HOSTED_SCREEN"
#: The file of the transcript, in the `.enb` folder of the project
TRANSCRIPT_NAME = "screen.log"

_ENTER, _LEAVE, _CLEAR = "\x1b[?1049h", "\x1b[?1049l", "\x1b[H\x1b[2J"


class _Stage:
    """The transcript of this stage, if `enb run` owns the screen (in an attribute of a class, not of the module, so that
    it is not part of what is sent to the workers)."""
    transcript: str | None = None
    stream: TextIO | None = None


def transcript_path() -> str | None:
    """The path of the transcript if this stage draws on the screen of `enb run`, else None."""
    return _Stage.transcript


def transcript_stream() -> TextIO | None:
    """The transcript of this stage, open to add to it, or None if it does not draw on the screen of `enb run`."""
    if _Stage.transcript is None:
        return None
    if _Stage.stream is None:
        try:
            _Stage.stream = open(_Stage.transcript, "a", encoding="utf-8",  # pylint: disable=consider-using-with
                                 buffering=1)
        except OSError:
            _Stage.transcript = None
    return _Stage.stream


class _AlsoTranscript:
    """A standard stream of a stage that does not take the screen: what it writes is shown, and also kept in the
    transcript (the next stage draws over it)."""

    def __init__(self, stream: TextIO, transcript: TextIO) -> None:
        self._stream, self._transcript = stream, transcript

    def write(self, text: str) -> int:
        self._transcript.write(text)
        return self._stream.write(text)

    def flush(self) -> None:
        self._transcript.flush()
        self._stream.flush()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def begin_stage() -> None:
    """In a stage, once enb is imported: if `enb run` owns the screen, draw on it from now on, so that nothing that the
    stage writes is drawn over without having been kept. The variable is removed: the processes that the stage starts
    are not part of the screen."""
    path = os.environ.pop(VARIABLE, None)
    if not path or not sys.__stdout__.isatty():
        return
    _Stage.transcript = path
    stream = transcript_stream()
    if stream is None:
        return
    from enb._console import screen  # pylint: disable=import-outside-toplevel
    if screen.Screen.wanted():
        screen.current().start()
    else:
        sys.stdout, sys.stderr = _AlsoTranscript(sys.stdout, stream), _AlsoTranscript(sys.stderr, stream)


def imports_enb(script: str) -> bool:
    """True if the script imports enb, and so draws on the screen and keeps what it writes by itself (see
    :func:`begin_stage`)."""
    try:
        with open(script, encoding="utf-8", errors="replace") as file:
            return re.search(r"^[ \t]*(import[ \t]+([\w.]+[ \t]*,[ \t]*)*enb\b|from[ \t]+enb\b)",
                             file.read(), re.MULTILINE) is not None
    except OSError:
        return True


class HostScreen:
    """The screen of `enb run`: :meth:`enter` it before the first stage and :meth:`leave` it at the end, which writes the
    transcript to the terminal. Between them, the standard streams of `enb run` go to the transcript too."""

    def __init__(self, folder: str) -> None:
        """`folder`: where the transcript is kept (the `.enb` folder of the project)."""
        self.path = os.path.join(folder, TRANSCRIPT_NAME)
        self.active = False
        self._saved: tuple[TextIO, TextIO] | None = None
        self._stream: TextIO | None = None

    @staticmethod
    def wanted() -> bool:
        """True if `enb run` is to own the screen: a terminal, and a verbosity at which the stages draw theirs."""
        try:
            import enb  # pylint: disable=import-outside-toplevel
            from enb._console.progress import is_progress_enabled  # pylint: disable=import-outside-toplevel
            return bool(sys.stdin.isatty() and sys.__stdout__.isatty() and enb.config.options.live_screen
                        and enb.logger.is_wanted(enb.logger.level_verbose) and is_progress_enabled())
        except Exception:  # pylint: disable=broad-except
            return False

    def enter(self) -> bool:
        """Take the screen. False (and nothing changes) if the transcript cannot be written."""
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8"):
                pass  # empty, and then opened to add: the stages write to it too
            self._stream = open(self.path, "a", encoding="utf-8", buffering=1)  # pylint: disable=consider-using-with
        except OSError:
            return False
        sys.__stdout__.write(_ENTER + _CLEAR)
        sys.__stdout__.flush()
        self._saved = (sys.stdout, sys.stderr)
        sys.stdout = sys.stderr = self._stream
        self.active = True
        atexit.register(self.leave)
        return True

    def clear(self) -> None:
        """Empty the screen, to draw from its top."""
        if self.active:
            sys.__stdout__.write(_CLEAR)
            sys.__stdout__.flush()

    def run(self, command: Sequence[str], cwd: str) -> int:
        """Run a stage that does not import enb: show what it writes and keep it in the transcript too, else the next
        stage would draw over it. The command of the container is given no terminal (`-t`), so that its output comes
        through here. Return its exit status."""
        command = [argument for argument in command if argument != "-t"]
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            while chunk := os.read(process.stdout.fileno(), 65536):
                text = decoder.decode(chunk)
                sys.__stdout__.write(text)
                sys.__stdout__.flush()
                self._stream.write(text)
            return process.wait()

    def leave(self) -> None:
        """Give the screen back and write the transcript to the terminal. Does nothing the second time."""
        if not self.active:
            return
        self.active = False
        sys.stdout, sys.stderr = self._saved
        self._stream.close()
        sys.__stdout__.write(_LEAVE + "\x1b[?25h")
        try:
            with open(self.path, encoding="utf-8", errors="replace") as transcript:
                sys.__stdout__.write(transcript.read())
            os.remove(self.path)
        except OSError:
            pass
        sys.__stdout__.flush()
        atexit.unregister(self.leave)
