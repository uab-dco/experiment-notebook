#!/usr/bin/env python3
"""Private: the names of the files written by the plots of :class:`enb.analysis.Analysis`.

A name is built from what the plot shows (``line_psnr_vs_bpp_by_codec``). Only when two different declarations would
write the same file, what tells them apart is added (``..._where_corpus_eq_a``), and only when that cannot be said in
words, a short hash of the declaration. Names never depend on the order of the declarations.

(The analyzers' own `get_df`/`plan` name their files differently, see
:meth:`enb.analysis.Analyzer.get_output_pdf_path`.)
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

from typing import TYPE_CHECKING
import dataclasses
import functools
import hashlib
import re
import types

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Longer names are cut, and end with a hash
MAX_LENGTH = 100
#: A condition (e.g. a `where=` string) longer than this once made readable is not written: a hash is used
MAX_PART_LENGTH = 40

_OPERATORS = (("<=", " le "), (">=", " ge "), ("==", " eq "), ("!=", " ne "), ("<", " lt "), (">", " gt "),
              ("&", " and "), ("|", " or "), ("~", " not "))


def slug(text: object) -> str:
    """`text` as a piece of a file name: letters, digits, dots, hyphens and underscores."""
    return re.sub(r"_+", "_", re.sub(r"[^\w.\-]+", "_", str(text))).strip("_.")


def condition_slug(condition: str) -> str:
    """A pandas query as a piece of a file name ("size < 5" -> "size_lt_5"), or "" if it is too long to read."""
    for operator, word in _OPERATORS:
        condition = condition.replace(operator, word)
    text = slug(condition)
    return text if len(text) <= MAX_PART_LENGTH else ""


def function_name(function: object) -> str:
    """The name of a function as a piece of a file name, or "" for lambdas and unnamed callables."""
    name = getattr(function, "__name__", "")
    return "" if name.startswith("<") else slug(name)


def fingerprint(value: object, _seen: frozenset = frozenset()) -> str:
    """A text that is equal for equal declarations, in this and in later runs: it has no memory addresses, and
    functions are described by their code and the plain values that they use."""
    if value is None or isinstance(value, (bool, int, float, complex, str, bytes)):
        return repr(value)
    if id(value) in _seen or len(_seen) > 6:
        return type(value).__name__
    seen = _seen | {id(value)}
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(fingerprint(v, seen) for v in value) + "]"
    if isinstance(value, (set, frozenset)):
        return "{" + ",".join(sorted(fingerprint(v, seen) for v in value)) + "}"
    if isinstance(value, dict):
        return "{" + ",".join(sorted(f"{fingerprint(k, seen)}:{fingerprint(v, seen)}" for k, v in value.items())) + "}"
    if isinstance(value, functools.partial):
        return f"partial({fingerprint(value.func, seen)},{fingerprint(value.args, seen)}," \
               f"{fingerprint(value.keywords, seen)})"
    if isinstance(value, types.CodeType):
        return f"code({value.co_code.hex()},{value.co_names},{fingerprint(value.co_consts, seen)})"
    if isinstance(value, types.MethodType):
        return f"method({fingerprint(value.__func__, seen)},{type(value.__self__).__name__})"
    if isinstance(value, types.FunctionType):
        used = {name: value.__globals__[name] for name in value.__code__.co_names
                if isinstance(value.__globals__.get(name), (bool, int, float, str, tuple, list))}
        cells = []
        for cell in value.__closure__ or ():
            try:
                cells.append(cell.cell_contents)
            except ValueError:
                pass
        return f"function({fingerprint(value.__code__, seen)},{fingerprint(value.__defaults__, seen)}," \
               f"{fingerprint(cells, seen)},{fingerprint(used, seen)})"
    if isinstance(value, (type, types.ModuleType, types.BuiltinFunctionType)):
        return getattr(value, "__qualname__", None) or value.__name__
    if type(value).__module__.startswith("pandas"):
        return f"pandas({getattr(value, 'shape', '')},{short_hash(str(value))})"
    if hasattr(value, "tobytes") and hasattr(value, "shape"):
        return f"array({value.shape},{hashlib.sha1(value.tobytes()).hexdigest()})"
    attributes = getattr(value, "__dict__", None)
    if attributes is not None:
        return f"{type(value).__name__}{fingerprint(dict(attributes), seen)}"
    return re.sub(r" at 0x[0-9a-fA-F]+", "", repr(value))


def short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", errors="replace")).hexdigest()[:6]


@dataclasses.dataclass
class Output:
    """One file to be named."""
    #: Folder of the figure
    folder: str
    #: The short name, from what the plot shows (or the `name=` of the user)
    base: str
    #: Equal for two declarations that write the same content
    identity: str
    #: What can tell this declaration apart from others with the same base: key -> (fingerprint of the value, words
    #: for the file name, possibly ""). Only what is set is listed.
    features: dict = dataclasses.field(default_factory=dict)
    #: True if the base is the `name=` given by the user
    named: bool = False
    #: Name of a file that was already written (it does not change), else None
    written: str | None = None
    #: The result of :func:`assign`
    stem: str = ""
    #: Folder of the analysis tables (they have the name of the figure, so they must not clash either)
    table_folder: str = ""


#: Order in which the features are added to a name; options of the plot (not listed here) come after the first ones
_FIRST_FEATURES = ("facet_by", "baseline", "transform", "where", "fit")
_LAST_FEATURES = ("x_label", "y_label", "style", "source")


def _feature_order(key: str) -> tuple[int, int, str]:
    if key in _FIRST_FEATURES:
        return 0, _FIRST_FEATURES.index(key), key
    if key in _LAST_FEATURES:
        return 2, _LAST_FEATURES.index(key), key
    return 1, 0, key


def _distinguish(members: Sequence[Output]) -> None:
    """Set the stem of outputs that have the same base."""
    base = members[0].base
    if len({m.identity for m in members}) == 1:
        for member in members:
            member.stem = base
        return
    keys = sorted({key for member in members for key in member.features}, key=_feature_order)
    differing = [key for key in keys if len({member.features.get(key, (None, ""))[0] for member in members}) > 1]
    by_stem = {}
    for member in members:
        member.stem = "_".join([base] + [member.features[key][1] for key in differing
                                         if key in member.features and member.features[key][1]])
        by_stem.setdefault(member.stem.casefold(), []).append(member)
    for same in by_stem.values():
        if len({m.identity for m in same}) == 1:
            continue
        # Words are not enough: a declaration that has nothing special keeps the name, the others add a hash
        plain = [m for m in same if not any(key in m.features for key in differing)]
        if len({m.identity for m in plain}) != 1:
            plain = []
        for member in same:
            if not any(member is p for p in plain):
                member.stem = f"{member.stem}_{short_hash(member.identity)}"


def _places(output: Output, stem: str) -> list[tuple]:
    """The files (without extension) that an output with that name writes."""
    return [(output.folder, stem.casefold())] + (
        [(output.table_folder, stem.casefold())] if output.table_folder else [])


def assign(outputs: Sequence[Output]) -> None:
    """Set the `stem` (file name without extension) of every output. Outputs of one folder never get the same name,
    except those that are the very same declaration. The result does not depend on the order of `outputs`, except for
    the files already written, which keep their names."""
    by_base = {}
    for output in outputs:
        if output.named:
            output.stem = output.base
        else:
            by_base.setdefault((output.folder, output.base.casefold()), []).append(output)
    for members in by_base.values():
        _distinguish(members)
    for output in outputs:
        if len(output.stem) > MAX_LENGTH:
            output.stem = f"{output.stem[:MAX_LENGTH - 7]}_{short_hash(output.identity)}"
    taken = {}
    for output in outputs:
        if output.written is not None:
            output.stem = output.written
            taken.update(dict.fromkeys(_places(output, output.stem), output.identity))
    pending = sorted((o for o in outputs if o.written is None),
                     key=lambda o: (not o.named, o.stem, short_hash(o.identity)))
    for output in pending:
        stem = output.stem
        if any(taken.get(place, output.identity) != output.identity for place in _places(output, stem)):
            stem = f"{stem}_{short_hash(output.identity)}"
        output.stem = stem
        taken.update(dict.fromkeys(_places(output, stem), output.identity))
