#!/usr/bin/env python3
"""Short keys for the plots of an experiment, to choose them in the text of a report, a paper or slides.

Every plot of the manifest (see :func:`enb._stages.report_manifest`) gets a key `<stage>:<name>`:

- `stage` is the name of the stage script that declares it (`s2_performance.py` is `performance`; its number, `2`, or
  `s2`, works too), or `files` for the plots found only on disk.
- `name` is the `name` given to the plot (`enb.analysis.Scatter(..., name="ratio_vs_time")`), written as a slug, or,
  if it has none, the kind of plot and its columns (`scatter_bpp_vs_ratio`).

A *reference* is what the user types to choose plots: `performance:ratio_vs_time`, `perf:ratio` (a unique prefix of the
stage and of the name), `perf:*` or `*:ratio*` (globs), plus optional parts: `[group=codec]` to filter by what the plot
is grouped by or its columns, and `@table` or `@figure` to take the table or the figure of the plot (the figure by
default). See :func:`parse_reference` and :func:`resolve`.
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
    get `_2`, `_3`... in their order. The `stage` of the plots (set by `collect_manifest`) is `plots` if it is missing."""
    seen: dict[str, int] = {}
    for plot in plots:
        stage = slug(plot.get("stage") or DISK_STAGE)
        key = f"{stage}:{plot_slug(plot)}"
        count = seen[key] = seen.get(key, 0) + 1
        plot["stage"] = plot.get("stage") or DISK_STAGE
        plot["key"] = key if count == 1 else f"{key}_{count}"


@dataclasses.dataclass(frozen=True)
class Reference:
    """What the user typed to choose plots: `stage` and `name` patterns (text, maybe with `*`), the `filters` (a dict of
    texts that must be part of the column or the grouping of the plot) and the `kind` (`figure` or `table`)."""
    text: str
    stage: str | None
    name: str
    filters: dict
    kind: str = "figure"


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
        filters[key.strip()] = value.strip()
    kind = match.group("kind") or "figure"
    if kind not in KINDS:
        raise ReferenceError(f"unknown kind @{kind} in {text!r}: use one of {', '.join('@' + k for k in KINDS)}")
    return Reference(text.strip(), match.group("stage") or None, match.group("name"), filters, kind)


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
    haystack = {"group": plot.get("group_by") or "", "group_by": plot.get("group_by") or "",
                "columns": plot.get("columns") or "", "column": plot.get("columns") or "",
                "analyzer": plot.get("analyzer") or "", "title": plot.get("title") or ""}
    return all(value.lower() in haystack.get(key, "").lower() for key, value in filters.items())


def is_glob(reference: str | Reference) -> bool:
    """True if the reference has a `*` or `?` in its stage or name (it chooses all the plots that match, maybe none yet)."""
    ref = parse_reference(reference) if isinstance(reference, str) else reference
    return any(c in ref.name + (ref.stage or "") for c in "*?")


def resolve(reference: str | Reference, plots: Sequence[dict[str, Any]], allow_empty: bool = False) -> list[dict[str, Any]]:
    """The plots (dicts of the manifest, with their `key`) that `reference` chooses, in the order of `plots`.

    A name or stage without `*` that is the exact name or stage wins over those that only start with it; if it is not exact,
    the prefix must choose one plot, or :class:`ReferenceError` lists them. With a `*`, all the plots that match are chosen
    (at least one unless `allow_empty`). A reference without `stage:` looks in all the stages."""
    ref = parse_reference(reference) if isinstance(reference, str) else reference
    glob = is_glob(ref)
    candidates = []
    for plot in plots:
        if ref.stage is not None and not _matches(ref.stage, _stage_names(plot)):
            continue
        name = plot["key"].split(":", 1)[1]
        if _matches(ref.name, [name, slug(plot.get("title") or "")]) and _passes(plot, ref.filters):
            candidates.append(plot)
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


def files_of(plot: dict[str, Any], kind: str = "figure") -> list[str]:
    """The files that exist of a plot of that `kind`: the PDFs of its figures or the `.tex` of its tables."""
    entries = plot.get("figures" if kind == "figure" else "tables") or []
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
        facts = [plot.get("analyzer") or "", plot.get("columns") or ""]
        if plot.get("group_by"):
            facts.append(f"by {plot['group_by']}")
        lines.append(f"{plot['key']:<{width}}  {' '.join(f for f in facts if f)}  "
                     f"[{have_figures}/{len(figures)} figures, {have_tables}/{len(tables)} tables]")
    return lines
