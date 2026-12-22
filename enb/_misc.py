#!/usr/bin/env python3
"""Miscellaneous tools for `enb`.

This module does not and should not import anything from enb, so that other
modules may use misc tools at definition time."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/07/11"

from typing import TYPE_CHECKING
import math
import re
import gc
import ctypes
import pdb
import signal
import socket
import psutil
import time
import rich
from ._console import terminal

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
    from types import FrameType
    from typing import TypeVar

    T = TypeVar("T")


def get_defining_class_name(method: Callable) -> str | None:
    """Return the name of the class of which f is a method, or None if not
    bound to any class.
    """
    try:
        return method.__qualname__.split('.<locals>', 1)[0].rsplit('.')[-2]
    except IndexError:
        return None


def remove_argparse_action(parser: argparse.ArgumentParser, action: argparse.Action) -> None:
    """Entirely remove an action from a parser, from its subparsers and
    groups if it exists. Adapted from https://stackoverflow.com/a/49753634.
    """
    # pylint: disable=protected-access,too-many-branches
    try:
        parser._remove_action(action)
    except ValueError:
        pass
    try:
        parser._actions.remove(action)
    except ValueError:
        pass

    for group in parser._action_groups:
        try:
            group._remove_action(action)
        except ValueError:
            pass
        try:
            group._actions.remove(action)
        except ValueError:
            pass
        try:
            group._group_actions.remove(action)
        except ValueError:
            pass

    old_action = action
    try:
        parser._remove_action(old_action)
    except ValueError:
        pass
    try:
        parser._actions.remove(old_action)
    except ValueError:
        pass

    for option_str in old_action.option_strings:
        try:
            del parser._option_string_actions[option_str]
        except KeyError:
            pass

    vars_action = vars(old_action)
    try:
        var_group_actions = vars_action['_group_actions']
    except KeyError:
        var_group_actions = None
    if var_group_actions is not None:
        for group_action in var_group_actions:
            if group_action.dest == action:
                var_group_actions.remove(group_action)


def split_camel_case(camel_string: str) -> str:
    """Split a camel case string like ThisIsAClass into a string like "This
    Is A Class".
    """
    return " ".join(
        re.findall(r"[A-Z](?:[a-z]+|[A-Z]*(?=[A-Z]|$))", camel_string))


def get_all_subclasses(*base_classes: type[T]) -> set[type[T]]:
    """Return a set of all subclasses of the classes in base_classes,
    which have been defined at this point.

    The base classes are never returned as subclasses.

    :param base_classes: the list of classes for which subclasses are to be found
    """

    def get_subclasses_recursive(cls: type[T]) -> set[type[T]]:
        direct_subclasses = set(cls.__subclasses__())
        recursive_subclasses = set()
        for subclass in direct_subclasses:
            recursive_subclasses = recursive_subclasses.union(
                get_subclasses_recursive(subclass))
        return direct_subclasses.union(recursive_subclasses)

    base_classes = set(base_classes)
    all_subclasses = set()

    for base_class in base_classes:
        all_subclasses = all_subclasses.union(
            get_subclasses_recursive(base_class))

    return set(cls for cls in all_subclasses if cls not in base_classes)


class Singleton(type):
    """Classes using this as metaclass will only be instantiated once.
    """
    _instances = {}

    def __call__(cls, *args, **kwargs):
        """This method replaces the regular initializer of classes with this
        as their metaclass. `*args` and `**kwargs` are passed directly to
        their initializer and do not otherwise affect the Singleton behavior.
        """
        try:
            return cls._instances[cls]
        except KeyError:
            cls._instances[cls] = super().__call__(*args, **kwargs)
            return cls._instances[cls]


class ExposedProperty:
    """This method can be used to expose object properties as public callables
    that return what requesting that property would.
    """

    # pylint: disable=too-few-public-methods
    def __init__(self, instance: object, property_name: str) -> None:
        self.property_name = property_name
        self.instance = instance

    def __call__(self, *args, **kwargs):
        return getattr(self.instance, self.property_name)


class CircularList(list):
    """A tuned list that automatically applies modulo len(self) to the given
    index, allowing for circular, index-based access to the data (whereas
    itertools.cycle does not allow accessing elements by index).
    """

    def __getitem__(self, item):
        return super().__getitem__(item % len(self))


def class_to_fqn(cls: type) -> str:
    """Given a class (type instance), return its fully qualified name (FQN).
    """
    return f"{str(cls.__module__) + '.' if cls.__module__ is not None else ''}" \
           f"{cls.__name__}"


def escape_latex(s: str) -> str:
    """Return a latex-scaped version of string s.
    """
    return s.replace("\\", "\\\\").replace("_", r"\_").replace(r"%", r"\%").replace(r"&", r"\&")


def get_node_ip() -> str:
    """Get the current IPv4 address of this node: that of the interface of the default route if there is one, else
    that of any interface that is up, else the loopback address. Only the configuration of this computer is read, so
    it works without internet access and without any network at all.
    """
    default_interface = None
    try:
        with open("/proc/net/route") as route_file:
            routes = [line.split() for line in list(route_file)[1:]]
        defaults = [r for r in routes if len(r) > 7 and r[1] == r[7] == "00000000"]
        if defaults:
            default_interface = min(defaults, key=lambda r: int(r[6]))[0]
    except (OSError, ValueError):
        pass  # not linux: any interface that is up

    stats = psutil.net_if_stats()
    candidates = [(name != default_interface, address.address)
                  for name, addresses in psutil.net_if_addrs().items()
                  if name in stats and stats[name].isup
                  for address in addresses
                  if address.family == socket.AF_INET and not address.address.startswith(("127.", "169.254."))]
    return min(candidates, key=lambda c: c[0])[1] if candidates else "127.0.0.1"


def get_node_name() -> str:
    """Get the host name of this node. Alias for `socket.gethostname`.
    """
    return socket.gethostname()


def capture_usr1() -> None:
    """Capture the reception of a USR1 signal into pdb.

    From http://blog.devork.be/2009/07/how-to-bring-running-python-program.html.
    """

    def handle_pdb(sig: int, frame: FrameType | None) -> None:
        # pylint: disable=unused-argument
        print("\n" * 2)
        print("Captured USR1 signal! Activating pdb...")
        print("\n" * 2)
        pdb.Pdb().set_trace(frame)

    try:
        signal.signal(signal.SIGUSR1, handle_pdb)
    except AttributeError:
        # Only available in unix platforms 
        pass

class BootstrapLogger:
    """Imitate enb._console.log.Logger's interface before it is loaded. This is needed to solve circular imports,
    i.e., when an error with the managed attributes decorator takes place before the full logger is available
    (within the config submodule).
    """

    def __init__(self) -> None:
        from .config.aoptions import Options
        self.options = Options()
        self.console = terminal.console(highlight=False, markup=False)

    def log(self, *args: object, style: str | None = None, **kwargs) -> None:
        self.console.print(*args, **kwargs, style=style, highlight=False, markup=False)

    def core(self, *args: object, **kwargs) -> None:
        self.log(*args, **kwargs, style="#28c9ff on #000000")

    def error(self, *args: object, **kwargs) -> None:
        self.log(*args, **kwargs, style="#ff5255 on #000000")

    def warn(self, *args: object, **kwargs) -> None:
        self.log(*args, **kwargs, style="#ffca4f on #000000")

    def message(self, *args: object, **kwargs) -> None:
        self.log(*args, **kwargs, style="#28c9ff on #000000")

    def verbose(self, *args: object, **kwargs) -> None:
        if self.options.verbose >= 1:
            self.log(*args, **kwargs, style="#c8ffc8 on #000000")

    def info(self, *args: object, **kwargs) -> None:
        if self.options.verbose >= 2:
            self.log(*args, **kwargs, style="#afffbe on #000000")

    def debug(self, *args: object, **kwargs) -> None:
        if self.options.verbose >= 3:
            self.log(*args, **kwargs, style="#909090 on #000000")


#: A worker returns its free memory to the OS (see :func:`release_free_memory`) only when its resident memory
#: is at least this many bytes and grew by this fraction since the last time
RELEASE_MIN_RSS_BYTES = 512 * 2 ** 20
RELEASE_GROWTH_FACTOR = 1.5
_rss_after_last_release = [0]


def release_free_memory(force: bool = False) -> bool:
    """Give back to the operating system the memory that this process has freed but its allocator keeps (glibc
    keeps the arenas of big numpy arrays): long-lived pool workers that processed a big row would otherwise keep
    its peak for the next ones. It is a no-op (and cheap) unless the resident memory of the process is at least
    RELEASE_MIN_RSS_BYTES and RELEASE_GROWTH_FACTOR times what it was after the previous release, or `force`.
    Return True if memory was released."""
    try:
        import psutil  # pylint: disable=import-outside-toplevel
        rss = psutil.Process().memory_info().rss
    except Exception:  # pylint: disable=broad-except
        return False
    if not force and (rss < RELEASE_MIN_RSS_BYTES or rss < RELEASE_GROWTH_FACTOR * _rss_after_last_release[0]):
        return False
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        return False
    try:
        _rss_after_last_release[0] = psutil.Process().memory_info().rss
    except Exception:  # pylint: disable=broad-except
        pass
    return True


#: Units of a memory limit given as a size (powers of 1024, like `podman run --memory`): "24GB", "512m", "1.5 GiB"
SIZE_UNITS = {"": 1, "b": 1, "k": 2 ** 10, "m": 2 ** 20, "g": 2 ** 30, "t": 2 ** 40}
_SIZE_RE = re.compile(r"^\s*([0-9]*\.?[0-9]+)\s*([kmgt]?)(?:i?b)?\s*$", re.IGNORECASE)
_NO_LIMIT_TEXTS = ("", "off", "none", "no", "false")


class _SizeNotAllowed(ValueError):
    pass


def parse_memory_limit(value: object, host_total: float | None = None, name: str = "memory_limit",
                       allow_sizes: bool = True) -> float:
    """Return the memory limit `value` as a fraction of the RAM of the machine (`host_total` bytes, by default that of
    this machine): 0 means no limit, and more than 1 means that the swap may be used too. `value` is:

    - a percentage, `"90%"` (`"120%"`: the RAM and 20% of it in swap),
    - a number: the fraction, `0.9` (as `"90%"`) or `1.2`; `0` or `"off"`: no limit,
    - a size, `"24GB"`, `"512M"`, `"1.5GiB"` (powers of 1024): that much memory, as a fraction of `host_total`.

    Sizes are refused if `allow_sizes` is False (e.g., for a limit that is that of another machine).
    ValueError says what is wrong with an invalid value."""
    text = str(value).strip().lower()
    if value is None or text in _NO_LIMIT_TEXTS:
        return 0.0
    if isinstance(value, bool):
        raise ValueError(f"Invalid {name} {value!r}: use a percentage (90%), a fraction (0.9) or a size (24GB), or 0 for no limit.")
    try:
        if text.endswith("%"):
            fraction = float(text[:-1]) / 100
        else:
            try:
                fraction = float(text)
            except ValueError:
                match = _SIZE_RE.match(text)
                if match is None or not match.group(2) and not text.endswith("b"):
                    raise
                if not allow_sizes:
                    raise _SizeNotAllowed()
                size = float(match.group(1)) * SIZE_UNITS[match.group(2)]
                fraction = size / (host_total if host_total is not None else psutil.virtual_memory().total)
    except _SizeNotAllowed:
        raise ValueError(f"Invalid {name} {value!r}: a size is not allowed here, use a percentage (90%) or a "
                         "fraction (0.9) of the RAM of the machine.") from None
    except ValueError:
        raise ValueError(f"Invalid {name} {value!r}: use a percentage (90%), a fraction (0.9) or a size (24GB), "
                         "or 0 for no limit.") from None
    if not math.isfinite(fraction):
        raise ValueError(f"Invalid {name} {value!r}: it must be a finite number.")
    if fraction < 0:
        raise ValueError(f"Invalid {name} {value!r}: it cannot be negative (0 disables the limit).")
    return fraction
