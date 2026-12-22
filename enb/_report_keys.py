#!/usr/bin/env python3
"""Short keys for the plots of an experiment, to choose them in the text of a report, a paper or slides.

Every plot of the manifest (see :func:`enb._stages.report_manifest`) gets a key `<stage>:<name>`:

- `stage` is the name of the stage script that declares it (`s2_performance.py` is `performance`; its number, `2`, or
  `s2`, works too), or `files` for the plots found only on disk.
- `name` is the `name` given to the plot (`enb.analysis.Scatter(..., name="ratio_vs_time")`), written as a slug, or,
  if it has none, the kind of plot and its columns (`scatter_bpp_vs_ratio`).

A *reference* is what the user types to choose plots: `performance:ratio_vs_time`, `perf:ratio` (a unique prefix of the
stage and of the name), `perf:*` or `*:ratio*` (globs), plus optional parts: `[group=codec]` to filter by what the plot
is grouped by, its columns or its `type` (`[type=scatter]`: the class of the plot, to pick among plots of the same data drawn
in different ways), `/variant` after the name to take one figure of a plot that draws several (one per column; the variant is
the column, a unique prefix of it, or its position `1`, `2`...: `perf:ratio_vs_time/ratio`), and `@table` or `@figure` to take
the table or the figure of the plot (the figure by default). See :func:`parse_reference` and :func:`resolve`.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import dataclasses
import fnmatch
import os
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import Any

#: Stage that the plots have when they are found only on disk (no stage script declares them)
DISK_STAGE = "files"
#: What a reference can ask of a plot
KINDS = ("figure", "table")
#: The keys that a filter `[key=value]` of a reference can have; the old names of three of them (`group_by`, `column`, `plot_type`)
#: are still read, so that the documents that use them keep working
FILTER_KEYS = ("group", "columns", "type", "analyzer", "title")
_FILTER_ALIASES = {"group_by": "group", "column": "columns", "plot_type": "type"}
_STAGE_FILE_RE = re.compile(r"^(?:s|stage)(\d+(?:\.\d+)?)_(.+)\.py$")
_REFERENCE_RE = re.compile(r"^(?:(?P<stage>[^:\[\]@]*):)?(?P<name>[^:\[\]@]*)(?:\[(?P<filters>[^\]]*)\])?(?:@(?P<kind>\w+))?$")


class ReferenceError(ValueError):  # pylint: disable=redefined-builtin
    """A reference that does not choose any plot, or is ambiguous, or is badly written. Its text lists what exists."""


def slug(text: object) -> str:
    """`text` in lowercase with a single `_` for each run of characters that are not letters or digits."""
    return re.sub(r"[^0-9a-z]+", "_", str(text).lower()).strip("_") or "plot"


def stage_of_script(script: str) -> tuple[str, str]:
    """`(number, name)` of the stage of a stage script file (`s2.1_performance.py` is `("2.1", "performance")`); a script
    that is not named like a stage has no number and its file name (without `.py`) as its name."""
    base = os.path.basename(script)
    match = _STAGE_FILE_RE.match(base)
    if match:
        return match.group(1), match.group(2)
    return "", base[:-3] if base.endswith(".py") else base


def plot_slug(plot: dict[str, Any]) -> str:
    """The name part of the key of a plot (a dict of the manifest): its `name` if it was given one, else its analyzer and
    columns (and the column that it is grouped by)."""
    if plot.get("name"):
        return slug(plot["name"])
    parts = [plot.get("plot_type") or plot.get("analyzer") or "", plot.get("columns") or ""]
    if plot.get("group_by"):
        parts += ["by", plot["group_by"]]
    if not any(parts[:2]):
        parts = [plot.get("title") or ""]
    return slug("_".join(str(p) for p in parts if p))


def assign_keys(plots: Iterable[dict[str, Any]]) -> None:
    """Set `key` on each plot of the manifest: `<stage>:<name>` (see the module); the plots that would have the same key
    get `_2`, `_3`... in their order, and `by_position` set to True (their key changes if the script declares them in
    another order: a `name=` makes it stable). The `stage` of the plots (set by `collect_manifest`) is `files` if it is missing."""
    seen: dict[str, list] = {}
    for plot in plots:
        stage = slug(plot.get("stage") or DISK_STAGE)
        key = f"{stage}:{plot_slug(plot)}"
        same = seen.setdefault(key, [])
        same.append(plot)
        plot["stage"] = plot.get("stage") or DISK_STAGE
        plot["key"] = key if len(same) == 1 else f"{key}_{len(same)}"
        plot.pop("by_position", None)
    for same in seen.values():
        if len(same) > 1:
            for plot in same:
                plot["by_position"] = True


@dataclasses.dataclass(frozen=True)
class Reference:
    """What the user typed to choose plots: `stage` and `name` patterns (text, maybe with `*`), the `filters` (a dict of
    texts that must be part of the column, the grouping or the type of the plot), the `kind` (`figure` or `table`) and the
    `variant` (None: all the figures or tables of the plot; else which one, see :func:`select_variant`)."""
    text: str
    stage: str | None
    name: str
    filters: dict
    kind: str = "figure"
    variant: str | None = None


def parse_reference(text: str) -> Reference:
    """Parse `[stage:]name[[k=v,...]][@figure|@table]`. Raise :class:`ReferenceError` if it is not written like that."""
    match = _REFERENCE_RE.match(text.strip())
    if not match or not match.group("name") or match.group("stage") == "":
        raise ReferenceError(f"not a plot reference: {text!r}; write [stage:]name[[group=codec]][@table], "
                             f"e.g. performance:ratio_vs_time or perf:ratio@table")
    filters = {}
    for item in filter(None, (match.group("filters") or "").split(",")):
        key, separator, value = item.partition("=")
        if not separator or not key.strip() or not value.strip():
            raise ReferenceError(f"bad filter {item!r} in {text!r}: write [name=value, ...]")
        key = key.strip().lower()
        if key not in FILTER_KEYS and key not in _FILTER_ALIASES:
            raise ReferenceError(f"unknown filter key {key!r} in {text!r}: the keys are {', '.join(FILTER_KEYS)}")
        filters[key] = value.strip()
    kind = match.group("kind") or "figure"
    if kind not in KINDS:
        raise ReferenceError(f"unknown kind @{kind} in {text!r}: use one of {', '.join('@' + k for k in KINDS)}")
    name, separator, variant = match.group("name").partition("/")
    if not name or (separator and (not variant or "/" in variant)):
        raise ReferenceError(f"bad variant in {text!r}: write [stage:]name/variant, e.g. performance:ratio_vs_time/ratio")
    return Reference(text.strip(), match.group("stage") or None, name, filters, kind, variant if separator else None)


def _stage_names(plot: dict[str, Any]) -> list[str]:
    names = [slug(plot.get("stage") or DISK_STAGE)]
    number = plot.get("stage_number")
    return names + ([number, f"s{number}"] if number else [])


def _matches(pattern: str, candidates: Sequence[str]) -> int:
    """0: no match; 1: matches by prefix (or a glob); 2: is exactly one of the candidates."""
    pattern = pattern.lower()
    if any(pattern == c for c in candidates):
        return 2
    if "*" in pattern or "?" in pattern:
        return 1 if any(fnmatch.fnmatchcase(c, pattern) for c in candidates) else 0
    return 1 if any(c.startswith(pattern) for c in candidates) else 0


def _passes(plot: dict[str, Any], filters: dict) -> bool:
    haystack = {"group": plot.get("group_by") or "", "columns": plot.get("columns") or "",
                "analyzer": plot.get("analyzer") or "", "title": plot.get("title") or "",
                "type": plot.get("plot_type") or ""}
    return all(value.lower() in haystack.get(_FILTER_ALIASES.get(key, key), "").lower() for key, value in filters.items())


def _file_names(plot: dict[str, Any]) -> list[str]:
    """The names of the figure files of a plot, as slugs: what a user who looks at the output folder would type (the file of a
    plot without `name` is `scatter_<y>_vs_<x>`, while its key has the columns in the order that they were given)."""
    return [slug(os.path.splitext(os.path.basename(f["pdf"]))[0]) for f in plot.get("figures") or [] if f.get("pdf")]


def is_glob(reference: str | Reference) -> bool:
    """True if the reference has a `*` or `?` in its stage or name (it chooses all the plots that match, maybe none yet)."""
    ref = parse_reference(reference) if isinstance(reference, str) else reference
    return any(c in ref.name + (ref.stage or "") for c in "*?")


def resolve(reference: str | Reference, plots: Sequence[dict[str, Any]], allow_empty: bool = False) -> list[dict[str, Any]]:
    """The plots (dicts of the manifest, with their `key`) that `reference` chooses, in the order of `plots`.

    A name or stage without `*` that is the exact name or stage wins over those that only start with it; if it is not exact,
    the prefix must choose one plot, or :class:`ReferenceError` lists them. With a `*`, all the plots that match are chosen
    (at least one unless `allow_empty`). A reference without `stage:` looks in all the stages. If no key nor title matches,
    the name is looked for among the names of the figure files of the plots (`perf:scatter_ratio_vs_bpp` for the file
    `scatter_ratio_vs_bpp.pdf`, whose key is `scatter_bpp_vs_ratio`)."""
    ref = parse_reference(reference) if isinstance(reference, str) else reference
    glob = is_glob(ref)
    candidates = []
    for names_of in (lambda plot: [plot["key"].split(":", 1)[1], slug(plot.get("title") or "")], _file_names):
        for plot in plots:
            if ref.stage is not None and not _matches(ref.stage, _stage_names(plot)):
                continue
            if _matches(ref.name, names_of(plot)) and _passes(plot, ref.filters):
                candidates.append(plot)
        if candidates:
            break  # the names of the files are tried only when no key nor title matches
    if not candidates and allow_empty and glob:
        return []
    if not candidates:
        raise ReferenceError(f"no plot matches {ref.text!r}; available: {_listing(plots)}")
    if glob:
        return candidates
    exact = [p for p in candidates if _matches(ref.name, [p["key"].split(":", 1)[1]]) == 2
             and (ref.stage is None or _matches(ref.stage, _stage_names(p)) == 2)]
    chosen = exact or candidates
    if len(chosen) > 1:
        raise ReferenceError(f"{ref.text!r} is ambiguous: {_listing(chosen)}; make it longer, add a filter or use a `*`")
    return chosen


def _listing(plots: Sequence[dict[str, Any]], limit: int = 8) -> str:
    keys = [p["key"] for p in plots]
    return ", ".join(keys[:limit]) + (f", ... ({len(keys)} in all)" if len(keys) > limit else "") if keys else "none"


def variants_of(plot: dict[str, Any], kind: str = "figure") -> list[str]:
    """The variants of a plot, the names that `/variant` of a reference can pick: the `id` of each of its figures or tables
    (the slug of its column) if the plot has several, none if it has one."""
    entries = plot.get("figures" if kind == "figure" else "tables") or []
    return [e["id"] for e in entries if e.get("id")] if len(entries) > 1 else []


def select_variant(plot: dict[str, Any], entries: Sequence[dict[str, Any]], variant: str | None) -> list[dict[str, Any]]:
    """The `entries` (the figures or the tables of `plot`) that `variant` picks: all of them if it is None; else the one
    whose `id` is that (or starts with it, if only one does), or the one at that position (`1` is the first). A plot with a single
    figure has no variants: `/variant` is then an error, to catch the reference that was meant for another plot."""
    if variant is None:
        return list(entries)
    ids = [e.get("id") or "" for e in entries]
    wanted = variant.lower()
    chosen = [i for i, name in enumerate(ids) if name == wanted] or [i for i, name in enumerate(ids) if name.startswith(wanted)]
    if not chosen and wanted.isdigit() and 1 <= int(wanted) <= len(entries):
        chosen = [int(wanted) - 1]
    if len(chosen) != 1 or len(entries) < 2:
        have = ", ".join(f"{n}={i or '?'}" for n, i in enumerate(ids, start=1)) if len(entries) > 1 else "none: it has one figure"
        raise ReferenceError(f"{plot['key']} has no single variant {variant!r}; its variants are {have}")
    return [entries[chosen[0]]]


def files_of(plot: dict[str, Any], kind: str = "figure", variant: str | None = None) -> list[str]:
    """The files that exist of a plot of that `kind`: the PDFs of its figures or the `.tex` of its tables (only the `variant`
    that is picked, if any)."""
    entries = select_variant(plot, plot.get("figures" if kind == "figure" else "tables") or [], variant)
    field = "pdf" if kind == "figure" else "tex"
    return [e[field] for e in entries if os.path.isfile(e[field])]


def listing_lines(plots: Sequence[dict[str, Any]], pattern: str | None = None) -> list[str]:
    """The lines that `enb report list [pattern]` prints: one per plot, with its key, analyzer, columns, grouping and the
    number of figures and tables that exist (of those that the plot should write)."""
    chosen = resolve(pattern, plots) if pattern else list(plots)
    width = max((len(p["key"]) for p in chosen), default=0)
    lines = []
    for plot in chosen:
        figures, tables = plot.get("figures") or [], plot.get("tables") or []
        have_figures = sum(os.path.isfile(f["pdf"]) for f in figures)
        have_tables = sum(os.path.isfile(t["tex"]) for t in tables)
        facts = [plot.get("plot_type") or plot.get("analyzer") or "", plot.get("columns") or ""]
        if plot.get("group_by"):
            facts.append(f"by {plot['group_by']}")
        if variants_of(plot):
            facts.append("(variants: " + ", ".join(variants_of(plot)) + ")")
        if plot.get("by_position"):
            facts.append("(told apart from another plot only by their order: give it a name=)")
        lines.append(f"{plot['key']:<{width}}  {' '.join(f for f in facts if f)}  "
                     f"[{have_figures}/{len(figures)} figures, {have_tables}/{len(tables)} tables]")
    return lines
