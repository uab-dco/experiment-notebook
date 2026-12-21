#!/usr/bin/env python3
"""Handling of Ctrl-C (SIGINT) for the local (pathos) parallel engine.

Rules:

- The main process keeps Python's default behavior: Ctrl-C raises KeyboardInterrupt, which propagates
  normally (finally blocks and atexit hooks run), and the process exits with the conventional status.
  The only change is that an uncaught KeyboardInterrupt is reported with one line instead of a traceback.
- Worker processes ignore SIGINT: the terminal sends it to the whole foreground process group, and a worker
  that raised KeyboardInterrupt in the middle of reading the task queue died holding the queue lock, which made
  the shutdown of the pool in the main process wait forever (so that a second and a third Ctrl-C were needed).
  Workers are stopped by the main process (see enb.parallel.shutdown_pool), and when a worker is terminated it
  first kills the external commands it was running (enb.tools).
- A second Ctrl-C during the shutdown skips the grace period and kills the workers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
import os
import signal
import sys
import threading
from enb import _platform

if TYPE_CHECKING:
    from types import FrameType, TracebackType
    from pathos.multiprocessing import ProcessPool

#: Seconds that the orderly shutdown of the pool may take before the workers are killed
POOL_TERMINATE_GRACE_SECONDS = 5


def worker_init() -> None:
    """Initializer of the worker processes of the pool."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, _worker_sigterm)


def _worker_sigterm(signum: int, frame: FrameType | None) -> None:
    # pylint: disable=unused-argument,import-outside-toplevel
    from enb import tools
    tools.kill_running_calls()
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTERM)


def shutdown_pool(pathos_pool: ProcessPool) -> None:
    """Stop the workers of a pathos ProcessPool right away, discarding queued and running tasks, without
    ever blocking indefinitely: if the orderly termination takes more than POOL_TERMINATE_GRACE_SECONDS
    or is interrupted by another Ctrl-C, the workers are killed.
    """
    # pylint: disable=protected-access
    inner_pool = type(pathos_pool).__state__.get(pathos_pool._id)
    if inner_pool is None:
        return
    workers = list(getattr(inner_pool, "_pool", []))
    terminator = threading.Thread(target=inner_pool.terminate, daemon=True)
    terminator.start()
    try:
        terminator.join(POOL_TERMINATE_GRACE_SECONDS)
    except KeyboardInterrupt:
        pass
    if terminator.is_alive():
        for worker in workers:
            try:
                _platform.kill_now(worker.pid)
            except (OSError, TypeError, AttributeError):
                pass
        try:
            # The orderly shutdown (also registered by multiprocess to run at exit) would wait for the workers
            inner_pool._terminate.cancel()
        except AttributeError:
            pass
    type(pathos_pool).__state__.pop(pathos_pool._id, None)


def install_excepthook() -> None:
    """Report an uncaught KeyboardInterrupt with a single line (the traceback of Ctrl-C is just noise).
    Other exceptions are handled as before. Calling this more than once has no effect."""
    if getattr(sys.excepthook, "_enb_interrupt_hook", False):
        return
    previous_excepthook = sys.excepthook

    def excepthook(exc_type: type[BaseException], exc_value: BaseException,
                   exc_traceback: TracebackType | None) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.stderr.write("enb: interrupted (Ctrl-C), stopping.\n")
            sys.stderr.flush()
            import enb  # pylint: disable=import-outside-toplevel
            enb._end_by_sigint()  # pylint: disable=protected-access
            return
        previous_excepthook(exc_type, exc_value, exc_traceback)

    excepthook._enb_interrupt_hook = True  # pylint: disable=protected-access
    sys.excepthook = excepthook
