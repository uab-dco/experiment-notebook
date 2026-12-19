#!/usr/bin/env python3
"""The matplotlib side of the plots: the elements that can be drawn (:class:`Element` and its subclasses) and
:func:`render_plds_by_group`, which renders groups of them into figures.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/10"

from typing import TYPE_CHECKING
import collections
import collections.abc
import copy
import dataclasses
import difflib
import glob
import itertools
import math
import numbers
import os
import types
import warnings
import matplotlib
import matplotlib.axis
import matplotlib.category
import matplotlib.cm
import matplotlib.lines
import matplotlib.patches
import matplotlib.path
import matplotlib.patheffects
import matplotlib.ticker
import matplotlib.transforms
from matplotlib import pyplot as plt
import natsort
import numpy as np
import enb
from enb._misc import CircularList
from enb.config import options

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from types import ModuleType
    from typing import Any
    import pandas as pd
    from matplotlib.artist import Artist
    from matplotlib.axes import Axes
    from matplotlib.colorbar import Colorbar
    from matplotlib.colors import Colormap, Normalize
    from matplotlib.figure import Figure
    from matplotlib.tri import Triangulation
    from matplotlib.typing import ColorType, LineStyleType, MarkerType
    from enb.tables import ColumnProperties
    _Axes: TypeAlias = Axes | ModuleType
    _Values: TypeAlias = Sequence | np.ndarray | pd.Series
    _PdsByGroup: TypeAlias = Mapping[str, Sequence[Element]]


class Element:
    """Base class of everything that is drawn in a plot. Subclasses are instantiated by the analyzers to define
    sequences of plotting actions (with pyplot) that result in the desired figure, and by users who add their own
    elements to a plot with `extra=`.
    """
    # pylint: disable=too-many-instance-attributes

    alpha = 0.75
    legend_column_count = 1
    color = None
    marker = None
    # If "title", it is shown outside the plot, above it and centered.
    # Otherwise, it must be a matplotlib-recognized string
    legend_position = "title"
    #: True if the element is drawn after all the others (see :meth:`finish`)
    after_all = False

    def __init__(self, data=None, axis_labels: Sequence[str | None] | None = None, label: str | None = None,
                 extra_kwargs: dict[str, Any] | None = None, alpha: float | None = None,
                 legend_column_count: int | None = None, legend_position: str | None = None,
                 marker: MarkerType | None = None, color: ColorType | None = None,
                 marker_size: float | None = None) -> None:
        # pylint: disable=too-many-arguments
        self.data = data
        self.axis_labels = axis_labels
        self.label = label
        self.extra_kwargs = extra_kwargs if extra_kwargs is not None else {}
        self.alpha = alpha if alpha is not None else self.alpha
        self.legend_column_count = legend_column_count \
            if legend_column_count is not None else self.legend_column_count
        self.legend_position = legend_position \
            if legend_position is not None else self.legend_position
        self.marker = marker
        self.marker_size = marker_size
        self.color = color if color is not None else self.color

    def render(self, axes: _Axes | None = None) -> None:
        """Render data in current figure.

        :param axes: if not None, those axes are used for plotting instead of
          plt
        """
        raise NotImplementedError

    def finish(self, axes: Axes, drawn: Sequence[tuple[str, Element]]) -> None:
        """Called by the renderers once the figure is complete (all elements drawn, limits, ticks and titles set), for
        the elements that need the final state of the axes or what else is drawn in them.

        :param axes: the axes of one subplot.
        :param drawn: (group name, element) for the elements of the data drawn in those axes.
        """

    def _plot_kwargs(self, **defaults) -> dict[str, Any]:
        """The extra_kwargs of the element, with its color and the other given defaults (those that are not None)
        for the keys that they do not have."""
        kwargs = dict(self.extra_kwargs or {})
        for name, value in dict(color=self.color, **defaults).items():
            if value is not None and name not in kwargs:
                kwargs[name] = value
        return kwargs

    def render_axis_labels(self, axes: _Axes | None = None) -> None:
        """Add axis labels in current figure - don't show or write the result

        :param axes: if not None, those axes are used for plotting instead of
          plt
        """
        raise NotImplementedError

    def render_legend(self, axes: _Axes | None = None) -> None:
        """Tell numpy to render the legend based on self.legend_position.
        In addition to numpy's legend positions, 'title' is available for
        top center outside the grid.
        """
        axes = plt if axes is None else axes
        if self.legend_position == "title":
            legend = axes.legend(loc="lower center", bbox_to_anchor=(0.5, 1),
                                 ncol=self.legend_column_count,
                                 edgecolor=(0, 0, 0, 0.2))
            facecolor = (1, 1, 1, 0)
        else:
            legend = axes.legend(
                loc=self.legend_position
                if self.legend_position is not None else "best",
                ncol=self.legend_column_count, edgecolor=(0, 0, 0, 0.2))
            facecolor = (1, 1, 1, 1)

        legend.get_frame().set_alpha(None)
        legend.get_frame().set_facecolor(facecolor)

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(color={repr(self.color)})"


class PlottableData2D(Element):
    """Base class for 2D plottable data.
    """

    # pylint: disable=abstract-method

    #: Whether x_values[i] and y_values[i] are the two coordinates of one point, so there must be as many of each
    _paired_values = True

    def __init__(self, x_values: _Values, y_values: _Values,
                 x_label: str | None = None, y_label: str | None = None,
                 label: str | None = None, extra_kwargs: dict[str, Any] | None = None,
                 remove_duplicates: bool = False,
                 alpha: float | None = None, legend_column_count: int | None = None,
                 marker: MarkerType | None = None, color: ColorType | None = None,
                 marker_size: float | None = None) -> None:
        """
        :param x_values, y_values: values to be plotted (only a reference is
          kept)
        :param x_label, y_label: axis labels
        :param label: line legend label
        :param extra_kwargs: extra arguments to be passed to plt.plot
        """
        # pylint: disable=too-many-arguments,too-many-locals
        assert not self._paired_values or len(x_values) == len(y_values), \
            f"Invalid lengths of x_values and y_values ({len(x_values), len(y_values)}"
        if remove_duplicates:
            found_pairs = collections.OrderedDict()
            for x_val, y_val in zip(x_values, y_values):
                found_pairs[(x_val, y_val)] = (x_val, y_val)
            if found_pairs:
                x_values, y_values = zip(*found_pairs.values())
            else:
                x_values = []
                y_values = []

        super().__init__(data=(x_values, y_values),
                         axis_labels=(x_label, y_label),
                         label=label, extra_kwargs=extra_kwargs, alpha=alpha,
                         legend_column_count=legend_column_count,
                         marker_size=marker_size, color=color,
                         marker=marker)
        self.x_values = x_values
        self.y_values = y_values
        self.x_label = x_label
        self.y_label = y_label

    def render_axis_labels(self, axes: _Axes | None = None) -> None:
        """Show the labels in label list (if not None) or in
        self.axis_label_list (if label_list None) in the current figure.

        :param axes: if not None, those axes are used for plotting instead of
          plt
        """
        axes = plt if axes is None else axes
        if self.x_label is not None:
            axes.set_xlabel(self.x_label)
        if self.y_label is not None:
            axes.set_ylabel(self.y_label)

    def diff(self, other: PlottableData2D, ylabel_suffix: str = "_difference") -> PlottableData2D:
        """Calculate the difference with another PlattableData2D instance.
        The x values are maintained and other's y values are subtracted
        from self's.
        """
        assert len(self.x_values) == len(other.x_values)
        assert len(self.y_values) == len(other.y_values)
        assert all(s == o for s, o in zip(self.x_values, other.x_values))
        return PlottableData2D(
            x_values=self.x_values,
            y_values=[s - o for s, o in zip(self.y_values, other.y_values)],
            x_label=self.x_label,
            y_label=f"{self.y_label}{ylabel_suffix}",
            legend_column_count=self.legend_column_count)

    def shift_x(self, constant: float) -> None:
        """Add a constant to all x values.
        """
        self.x_values = [x + constant for x in self.x_values]

    def shift_y(self, constant: float) -> None:
        """Add a constant to all y values.
        """
        self.y_values = [y + constant for y in self.y_values]


class LineData(PlottableData2D):
    """Straight lines linking the defined x,y pairs.
    """

    def __init__(self, marker: MarkerType | None = "o", marker_size: float | None = 5, line_width: float = 1.5,
                 line_style: LineStyleType | None = None, **kwargs) -> None:
        super().__init__(marker=marker, marker_size=marker_size, **kwargs)
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        extra_kwargs = self._plot_kwargs(linestyle=None if "ls" in (self.extra_kwargs or {}) else self.line_style)
        marker_size = extra_kwargs.pop("ms", self.marker_size)

        axes.plot(self.x_values, self.y_values, label=self.label,
                  alpha=self.alpha,
                  marker=self.marker, ms=marker_size,
                  linewidth=self.line_width,
                  **extra_kwargs)
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class ScatterData(PlottableData2D):
    """Individual markers at the specified x,y positions.
    """

    def __init__(self, marker: MarkerType | None = "o", alpha: float | None = 0.5, marker_size: float | None = 3,
                 **kwargs) -> None:
        super().__init__(marker=marker, alpha=alpha, marker_size=marker_size,
                         **kwargs)

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        self.extra_kwargs["s"] = self.marker_size

        axes.scatter(self.x_values, self.y_values, label=self.label,
                     alpha=self.alpha,
                     marker=self.marker,
                     **self._plot_kwargs())
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class _DotBlocks(PlottableData2D):
    """The dots of a scatter plot whose rows fall on the same spots (true/false values, labels, positions or keys):
    each spot shows a block of dots, five per line, one dot per row (or per `rows_per_dot` rows, with a partly filled
    dot for the remainder), and the number of rows of the spot is written beside it. All dots have the same size.
    """
    dots_per_line = 5
    #: Diameter of a dot, and distance between the centers of two dots, in points
    dot_size = 4.2
    dot_step = 5.4

    def __init__(self, x_values: _Values, y_values: _Values, counts: Sequence[int], starts: Sequence[int],
                 totals: Sequence[int], slots: Sequence[int], written: Sequence[bool], rows_per_dot: int = 1,
                 **kwargs) -> None:
        """
        :param x_values: x of each spot
        :param y_values: y of each spot
        :param counts: rows of this element (i.e., of its group) in each spot
        :param starts: first dot of each spot's block that belongs to this element
        :param totals: rows of each spot, of all groups
        :param slots: dots of each spot's block, of all groups
        :param written: True in the spots where this element writes the total
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=list(x_values), y_values=list(y_values), **kwargs)
        self.counts, self.starts, self.totals = list(counts), list(starts), list(totals)
        self.slots, self.written, self.rows_per_dot = list(slots), list(written), rows_per_dot

    def render(self, axes: _Axes | None = None) -> None:
        # pylint: disable=too-many-locals
        axes = plt.gca() if axes is None or axes is plt else axes
        color = self.color if self.color is not None else "C0"
        dots: dict[tuple[float, float, float], list] = {}
        for x, y, count, start, total, slots, written in zip(self.x_values, self.y_values, self.counts, self.starts,
                                                             self.totals, self.slots, self.written):
            used = min(slots, self.dots_per_line)
            line_count = math.ceil(slots / self.dots_per_line)
            for index in range(math.ceil(count / self.rows_per_dot)):
                line, column = divmod(start + index, self.dots_per_line)
                fraction = min(1.0, (count - index * self.rows_per_dot) / self.rows_per_dot)
                offset = ((column - (used - 1) / 2) * self.dot_step, ((line_count - 1) / 2 - line) * self.dot_step)
                dots.setdefault((*offset, fraction), []).append((x, y))
            if written:
                axes.annotate(str(total), xy=(x, y), xytext=((used - 1) / 2 * self.dot_step + self.dot_size, 0),
                              textcoords="offset points", ha="left", va="center", fontsize="x-small")
        area = self.dot_size ** 2
        for (x_offset, y_offset, fraction), points in dots.items():
            transform = matplotlib.transforms.offset_copy(axes.transData, fig=axes.figure, x=x_offset, y=y_offset,
                                                          units="points")
            x_values, y_values = zip(*points)
            if fraction >= 1:
                axes.scatter(x_values, y_values, s=area, marker="o", color=color, linewidths=0, transform=transform,
                             zorder=3)
            else:
                # An empty dot with the filled part that corresponds to the rows that it stands for
                axes.scatter(x_values, y_values, s=area, marker="o", facecolors="none", edgecolors=color,
                             linewidths=0.6, transform=transform, zorder=3)
                axes.scatter(x_values, y_values, s=area, marker=matplotlib.path.Path.wedge(90 - 360 * fraction, 90),
                             color=color, linewidths=0, transform=transform, zorder=3)
        if self.label is not None and self.legend_column_count != 0:
            axes.scatter([], [], s=area, marker="o", color=color, label=self.label)
            self.render_legend(axes=axes)


class BarData(PlottableData2D):
    """Vertical (horizonal) bars at x (y) positions of height (width) y (x).
    """
    pattern = None
    vertical = True

    def __init__(self, pattern: str | None = None, vertical: bool = True,
                 value_labels: Sequence[str] | None = None, **kwargs) -> None:
        """
        :param value_labels: if not None, a text for each bar, written at its end
        """
        super().__init__(**kwargs)
        self.pattern = pattern
        self.vertical = vertical
        self.value_labels = value_labels

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        plot_fun = axes.bar if self.vertical is True else axes.barh
        bars = plot_fun(self.x_values, self.y_values, label=self.label,
                        alpha=self.alpha if not self.pattern else self.alpha * 0.75,
                        hatch=self.pattern,
                        edgecolor=matplotlib.colors.colorConverter.to_rgba(
                            self.color, 0.9) if self.color else None,
                        **self._plot_kwargs())
        if self.value_labels is not None:
            (plt.gca() if axes is plt else axes).bar_label(bars, labels=list(self.value_labels), padding=2,
                                                            fontsize="x-small")
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)

    def shift_y(self, constant: float) -> None:
        coordinate = "bottom" if self.vertical else "left"
        try:
            self.extra_kwargs[coordinate] += constant
        except KeyError:
            self.extra_kwargs[coordinate] = constant
        except AttributeError:
            self.extra_kwargs = {coordinate: constant}


class StepData(PlottableData2D):
    """Horizontal segments at the defined x,y positions.
    """
    where = "post"

    def __init__(self, x_values: _Values, y_values: _Values, line_width: float | None = None,
                 line_style: LineStyleType | None = None, **kwargs) -> None:
        super().__init__(x_values=x_values, y_values=y_values, **kwargs)
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        given = self.extra_kwargs or {}
        axes.step(self.x_values, self.y_values, label=self.label,
                  alpha=self.alpha,
                  where=self.where, **self._plot_kwargs(
                      linewidth=None if "lw" in given else self.line_width,
                      linestyle=None if "ls" in given else self.line_style))
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class ErrorLines(PlottableData2D):
    """One or more error lines, through the points (x_values, y_values). Each side has its own length, which may be
    negative (the bar does not reach the point, e.g., the mean of a skewed distribution is outside its interquartile
    range) or infinite. An infinite end is drawn at `clip_high` (`clip_low` for -inf) if that is not None; otherwise the
    bar goes on to the edge of the axes and ends in an arrow head.
    """
    cap_size = 2
    line_width = 1

    def __init__(self, x_values: _Values, y_values: _Values, err_neg_values: Iterable[float],
                 err_pos_values: Iterable[float], vertical: bool = False, alpha: float | None = 0.5,
                 color: ColorType | None = None, marker_size: float | None = 1, cap_size: float = 2,
                 line_width: float = 1, line_style: LineStyleType | None = None,
                 clip_low: float | None = None, clip_high: float | None = None, **kwargs) -> None:
        """
        :param x_values, y_values: centers of the error lines
        :param err_neg_values: list of lengths for the negative part of the error
        :param err_pos_values: list of lengths for the positive part of the error
        :param vertical: determines whether the error bars are vertical or horizontal
        :param clip_low, clip_high: where the bars are drawn when an end is -inf (inf), or None for the edge of the
          axes, with an arrow head
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=x_values, y_values=y_values,
                         remove_duplicates=False,
                         alpha=alpha, marker_size=marker_size, **kwargs)
        self.err_neg = [v if not np.isnan(v) else 0 for v in err_neg_values]
        self.err_pos = [v if not np.isnan(v) else 0 for v in err_pos_values]
        self.cap_size = cap_size if cap_size is not None else self.cap_size
        self.line_width = line_width if line_width is not None else self.line_width
        self.vertical = vertical
        self.color = color
        self.alpha = alpha
        self.line_style = line_style
        self.clip_low = clip_low
        self.clip_high = clip_high
        assert len(self.x_values) == len(self.y_values)
        assert len(self.x_values) == len(self.err_pos), (
            len(self.x_values), len(self.err_pos), self.x_values, self.err_pos)

    def _is_plain(self) -> bool:
        """True if all lengths are finite and not negative, as matplotlib needs them."""
        return all(0 <= v < math.inf for v in (*self.err_neg, *self.err_pos))

    def drawn_ends(self) -> tuple[np.ndarray, np.ndarray, list[tuple[int, str]]]:
        """(low, high, open_ends): the coordinates (along y if vertical, else x) where each bar is drawn, and the
        (index, "low" or "high") of the infinite ends without a clip value: their bar stops at the point until
        :meth:`finish` draws the arrow. NaN where there is no bar."""
        centers = np.array(self.y_values if self.vertical else self.x_values, dtype=float)
        with np.errstate(invalid="ignore"):
            low = centers - np.array(self.err_neg[:len(centers)], dtype=float)
            high = centers + np.array(self.err_pos[:len(centers)], dtype=float)
        open_ends = []
        for i, center in enumerate(centers):
            if math.isnan(low[i]) or math.isnan(high[i]) or math.isnan(center) \
                    or np.isposinf(low[i]) or np.isneginf(high[i]):
                low[i] = high[i] = np.nan
                continue
            if np.isneginf(low[i]):
                if self.clip_low is not None:
                    low[i] = self.clip_low
                else:
                    open_ends.append((i, "low"))
                    low[i] = min(center, high[i])
            if np.isposinf(high[i]):
                if self.clip_high is not None:
                    high[i] = self.clip_high
                else:
                    open_ends.append((i, "high"))
                    high[i] = max(center, low[i])
        return low, high, open_ends

    def clipped_extent(self) -> tuple[float, float] | None:
        """(minimum, maximum) of the clip values that some end is drawn at, or None: the axes must include them."""
        found = [clip for lengths, clip in ((self.err_neg, self.clip_low), (self.err_pos, self.clip_high))
                 if clip is not None and any(np.isposinf(v) for v in lengths)]
        return (min(found), max(found)) if found else None

    def _render_ends(self, axes: _Axes) -> None:
        """Draw the bars from their ends, for those that matplotlib cannot draw from their lengths."""
        low, high, _ = self.drawn_ends()
        shown = np.isfinite(low) & np.isfinite(high)
        if not shown.any():
            return
        middle, half = (low[shown] + high[shown]) / 2, np.abs(high[shown] - low[shown]) / 2
        x_values = middle if not self.vertical else np.array(self.x_values, dtype=float)[shown]
        y_values = middle if self.vertical else np.array(self.y_values, dtype=float)[shown]
        bars = axes.errorbar(x_values, y_values, **{"yerr" if self.vertical else "xerr": half}, fmt="none",
                             capsize=self.cap_size, capthick=0.5, elinewidth=self.line_width, alpha=self.alpha,
                             **self._plot_kwargs())
        if self.line_style is not None:
            for collection in bars.lines[2]:
                collection.set_linestyle(self.line_style)

    def finish(self, axes: Axes, drawn: Sequence[tuple[str, Element]]) -> None:
        """Draw the arrows of the infinite ends that have no clip value, up to the edge of the axes."""
        if self._is_plain():
            return
        low, high, open_ends = self.drawn_ends()
        if not open_ends:
            return
        limits = axes.get_ylim() if self.vertical else axes.get_xlim()
        color = (self.extra_kwargs or {}).get("color") or self.color
        for index, side in open_ends:
            start = high[index] if side == "high" else low[index]
            target = max(limits) if side == "high" else min(limits)
            if not np.isfinite(start) or (start >= target if side == "high" else start <= target):
                continue
            x_value, y_value = float(self.x_values[index]), float(self.y_values[index])
            axes.annotate(
                "", xy=(x_value, target) if self.vertical else (target, y_value),
                xytext=(x_value, start) if self.vertical else (start, y_value), annotation_clip=False,
                arrowprops=dict(arrowstyle="-|>", color=color, alpha=min(1.0, (self.alpha or 1) + 0.3),
                                linewidth=self.line_width, shrinkA=0, shrinkB=0, mutation_scale=8))

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        if not self._is_plain():
            self._render_ends(axes)
            return
        err_argument = np.concatenate((
            np.array(self.err_neg).reshape(1, len(self.err_neg)),
            np.array(self.err_pos).reshape(1, len(self.err_pos))),
            axis=0)
        # When std is computed for constant data, nan is returned. Replace
        # those with 0 to avoid warnings.
        err_argument = err_argument[:, :len(self.x_values)]

        try:
            bars = axes.errorbar(self.x_values, self.y_values, **{"yerr" if self.vertical else "xerr": err_argument},
                                 fmt="-o", capsize=self.cap_size, capthick=0.5,
                                 lw=0, elinewidth=self.line_width,
                                 ms=self.marker_size,
                                 alpha=self.alpha,
                                 **self._plot_kwargs())
            if self.line_style is not None:
                for collection in bars.lines[2]:
                    collection.set_linestyle(self.line_style)
        except UserWarning as ex:
            raise ValueError(
                f"Error rendering {self}. x_values={repr(self.x_values)}, "
                f"y_values={repr(self.y_values)}, "
                f"self.extra_kwargs={self.extra_kwargs} "
                f"self.err_neg={self.err_neg}, "
                f"self.err_pos={self.err_pos},") from ex

        assert len(self.x_values) == len(self.y_values)


class Rectangle(PlottableData2D):
    """Render a rectangle (line only) in a given position.
    """
    alpha = 0.5

    def __init__(self, x_values: _Values, y_values: _Values, width: float, height: float, angle_degrees: float = 0,
                 fill: bool = False,
                 line_width: float = 1, line_style: LineStyleType = "-", **kwargs) -> None:
        """
        :param x_values: a list with a single element with the x position of
          the rectangle's center
        :param y_values: a list with a single element with the y position of
          the rectangle's center
        :param width: width of the rectangle
        :param height: height of the rectangle
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=x_values, y_values=y_values, **kwargs)
        assert width >= 0, width
        assert height >= 0, height
        assert line_width >= 0, line_width
        self.width = width
        self.height = height
        self.angle_degrees = angle_degrees
        self.fill = fill
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        assert len(self.x_values) == 1, self.x_values
        assert len(self.y_values) == 1, self.y_values
        axes = plt if axes is None else axes
        axes.add_patch(matplotlib.patches.Rectangle((
            self.x_values[0] - self.width / 2,
            self.y_values[0] - self.height / 2),
            width=self.width, height=self.height,
            angle=self.angle_degrees, fill=self.fill,
            color=self.color, alpha=self.alpha,
            linewidth=self.line_width, linestyle=self.line_style, label=self.label))
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class LineSegment(PlottableData2D):
    """Render a horizontal or vertical line segment centered at a given
    position.
    """
    alpha = 0.5

    def __init__(self, x_values: _Values, y_values: _Values, length: float, vertical: bool = True,
                 line_width: float = 1, line_style: LineStyleType = "-", **kwargs) -> None:
        """
        :param x_values: a list with a single element with the x position of
          the rectangle's center
        :param y_values: a list with a single element with the y position of
          the rectangle's center
        :param length: length of the line
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=x_values, y_values=y_values, **kwargs)
        assert length >= 0, length
        assert line_width >= 0, line_width
        self.length = length
        self.line_width = line_width
        self.line_style = line_style
        self.vertical = vertical

    @property
    def center(self) -> tuple[float, float]:
        """Line center (the line crosses this point).
        """
        return self.x_values[0], self.y_values[0]

    def render(self, axes: _Axes | None = None) -> None:
        assert len(self.x_values) == 1, self.x_values
        assert len(self.y_values) == 1, self.y_values
        axes = plt if axes is None else axes
        center = self.center
        if self.vertical:
            x_values = [center[0], center[0]]
            y_values = [center[1] - self.length / 2,
                        center[1] + self.length / 2]
        else:
            x_values = [center[0] - self.length / 2,
                        center[0] + self.length / 2]
            y_values = [center[1], center[1]]

        axes.plot(x_values, y_values, color=self.color, alpha=self.alpha,
                  linewidth=self.line_width, linestyle=self.line_style)


class HorizontalBand(PlottableData2D):
    """Colored band surrounding a line function given by the provided x,
    y positions, with positive (up) and negative (down) heights.

    With `style="solid"` the band goes from `y - neg_height` to `y + pos_height` with a uniform color. With
    `style="gaussian"` the heights are one standard deviation: the color follows a gaussian, from full at the line to
    nothing at 3 standard deviations.
    """
    alpha = 0.5
    #: Number of strips that draw the gradient of the gaussian style, on each side
    degradation_band_count = 30
    show_bounding_lines = False
    valid_styles = ("solid", "gaussian")

    def __init__(self, x_values: _Values, y_values: _Values, pos_height_values: _Values, neg_height_values: _Values,
                 show_bounding_lines: bool | None = None,
                 degradation_band_count: int | None = None,
                 std_band_add_xmargin: bool = False, style: str = "solid",
                 line_width: float = 0.5, line_style: LineStyleType = "-",
                 **kwargs) -> None:
        # pylint: disable=too-many-arguments
        if style not in self.valid_styles:
            raise ValueError(f"Invalid style {style!r}: it must be one of {', '.join(map(repr, self.valid_styles))}.")
        super().__init__(x_values=x_values, y_values=y_values, **kwargs)
        self.pos_height_values = np.array(pos_height_values, dtype=float)
        self.neg_height_values = np.array(neg_height_values, dtype=float)
        self.show_bounding_lines = show_bounding_lines \
            if show_bounding_lines is not None else self.show_bounding_lines
        self.degradation_band_count = degradation_band_count \
            if degradation_band_count is not None \
            else self.degradation_band_count
        self.std_band_add_xmargin = std_band_add_xmargin
        self.style = style
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        # pylint: disable=too-many-locals
        axes = plt.gca() if axes is None or axes is plt else axes
        color = self.color if self.color is not None else "C0"
        x_values = np.asarray(self.x_values, dtype=float)
        y_values = np.asarray(self.y_values, dtype=float)
        pos_heights = np.broadcast_to(self.pos_height_values, y_values.shape)
        neg_heights = np.broadcast_to(self.neg_height_values, y_values.shape)
        if self.std_band_add_xmargin:
            x_values = np.ravel(np.column_stack((x_values - 0.5, x_values + 0.5)))
            y_values, pos_heights, neg_heights = (np.repeat(v, 2) for v in (y_values, pos_heights, neg_heights))

        def fill(low: np.ndarray, high: np.ndarray, alpha: float, label: str | None = None) -> None:
            axes.fill_between(x_values, low, high, alpha=alpha, facecolor=color, edgecolor="none", linewidth=0,
                              label=label)

        if self.style == "solid":
            fill(y_values - neg_heights, y_values + pos_heights, self.alpha, self.label)
        else:
            count, floor = self.degradation_band_count, math.exp(-4.5)
            for i in range(count):
                low_sigma, high_sigma = 3 * i / count, 3 * (i + 1) / count
                middle = (low_sigma + high_sigma) / 2
                alpha = self.alpha * (math.exp(-middle ** 2 / 2) - floor) / (1 - floor)
                label = self.label if i == 0 else None
                fill(y_values + pos_heights * low_sigma, y_values + pos_heights * high_sigma, alpha, label)
                fill(y_values - neg_heights * high_sigma, y_values - neg_heights * low_sigma, alpha)

        if self.show_bounding_lines:
            for bound in (y_values + pos_heights, y_values - neg_heights):
                axes.plot(x_values, bound, linewidth=self.line_width, linestyle=self.line_style,
                          alpha=0.68 * self.alpha, color=color)

        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


def _as_positions(value: object) -> list:
    """The position, or positions, of a HorizontalLine or VerticalLine as a list."""
    return [value] if np.ndim(value) == 0 else list(value)


def _numeric_positions(element: Element, value: object) -> list:
    """The positions of the element to be drawn. Raise a ValueError if any still depends on the data."""
    positions = _as_positions(value)
    if any(callable(p) or isinstance(p, collections.abc.Mapping) for p in positions):
        raise ValueError(f"{type(element).__name__}: a position that is a function or a dict depends on the data, so it "
                         f"can only be used in the plots of analyzers (in extra= or extra_plds).")
    return positions


def depends_on_data(element: Element) -> bool:
    """True if the element is a HorizontalLine or VerticalLine with a position that depends on the data of the plot."""
    if not isinstance(element, (HorizontalLine, VerticalLine)):
        return False
    value = element.y_position if isinstance(element, HorizontalLine) else element.x_position
    return any(callable(p) or isinstance(p, collections.abc.Mapping) for p in _as_positions(value))


def resolve_positions(elements: Iterable[Element], df: pd.DataFrame, panel_value: object = None,
                      faceted: bool = False) -> list:
    """The elements, with those whose positions depend on the data (see HorizontalLine) replaced by copies with the
    positions found for the dataframe `df` of the plot or, with `faceted`, of the panel `panel_value`."""
    result = []
    for element in elements:
        if not depends_on_data(element):
            result.append(element)
            continue
        horizontal = isinstance(element, HorizontalLine)
        found = []
        for position in _as_positions(element.y_position if horizontal else element.x_position):
            if isinstance(position, collections.abc.Mapping):
                if not faceted:
                    raise ValueError(f"{type(element).__name__} gives a position for each panel (a dict {position!r}), "
                                     f"but the plot has no facet_by.")
                by_text = {str(key): value for key, value in position.items()}
                position = position[panel_value] if panel_value in position else by_text.get(str(panel_value))
            if callable(position):
                position = position(df)
            if position is None:
                continue
            for value in _as_positions(position):
                if isinstance(value, (bool, str)) or not isinstance(value, numbers.Real):
                    raise ValueError(f"{type(element).__name__}: the position {value!r} is not a number.")
                if math.isfinite(value):
                    found.append(float(value))
        resolved = copy.copy(element)
        resolved.extra_kwargs = dict(element.extra_kwargs or {})
        resolved.x_values, resolved.y_values = ([0] * len(found), found) if horizontal else (found, [0] * len(found))
        if horizontal:
            resolved.y_position = found
        else:
            resolved.x_position = found
        result.append(resolved)
    return result


class HorizontalLine(PlottableData2D):
    """Draw one or more horizontal lines across the subplot, all with the same style, at the given y positions (data
    coordinates). Each one spans the whole width of the subplot, or the part of it between `xmin` and `xmax`
    (fractions of the width of the axes). Several instances with different styles can be given in `extra=`.

    A position may also depend on the data of the plot (in the plots of analyzers, not when rendering by hand): a
    function dataframe -> number (or list of numbers), which gets the rows of the plot, or of each panel with
    `facet_by`; or, with `facet_by`, a dict panel value -> position (panels that it does not name have no line). A
    function that returns None, or a value that is not finite, draws no line. With a `label`, the lines have an entry
    in the legend, after the groups (one entry in the shared legend of `facet_by`).
    """

    def __init__(self, y_position: float | Iterable[float] | Callable | Mapping, line_width: float = 1,
                 line_style: LineStyleType = '-',
                 xmin: float = 0, xmax: float = 1, zorder: float | None = None, **kwargs) -> None:
        """
        :param y_position: a position of the y axis, in data units, or a list of them (see above
          for those that depend on the data)
        :param line_width: width of the lines, in points
        :param line_style: any matplotlib line style, e.g., "-", "--", ":" or "-."
        :param xmin: where the lines start, as a fraction of the width of the axes (0 is the left)
        :param xmax: where the lines end, as a fraction of the width of the axes (1 is the right)
        :param zorder: if not None, drawing order in the subplot (higher ones are drawn over lower ones)
        """
        # pylint: disable=too-many-arguments
        positions = [y_position] if np.ndim(y_position) == 0 else list(y_position)
        super().__init__(**kwargs, x_values=[0] * len(positions), y_values=positions)
        self.y_position = y_position
        self.line_width = line_width
        self.line_style = line_style
        self.xmin = xmin
        self.xmax = xmax
        self.zorder = zorder

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None or axes is plt else axes
        # The position may have been changed after the construction
        positions = _numeric_positions(self, self.y_position)
        for index, position in enumerate(positions):
            axes.axhline(y=position, xmin=self.xmin, xmax=self.xmax, color=self.color, linestyle=self.line_style,
                         lw=self.line_width, alpha=self.alpha, label=self.label if index == 0 else None,
                         **({} if self.zorder is None else dict(zorder=self.zorder)))
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class VerticalLine(PlottableData2D):
    """Draw one or more vertical lines across the subplot, all with the same style, at the given x positions (data
    coordinates). Each one spans the whole height of the subplot, or the part of it between `ymin` and `ymax`
    (fractions of the height of the axes). Several instances with different styles can be given in `extra=`.

    A position may also depend on the data of the plot (in the plots of analyzers, not when rendering by hand): a
    function dataframe -> number (or list of numbers), which gets the rows of the plot, or of each panel with
    `facet_by`; or, with `facet_by`, a dict panel value -> position (panels that it does not name have no line). A
    function that returns None, or a value that is not finite, draws no line. With a `label`, the lines have an entry
    in the legend, after the groups (one entry in the shared legend of `facet_by`).
    """

    def __init__(self, x_position: float | Iterable[float] | Callable | Mapping, line_width: float = 1,
                 line_style: LineStyleType = '-',
                 ymin: float = 0, ymax: float = 1, zorder: float | None = None, **kwargs) -> None:
        """
        :param x_position: a position of the x axis, in data units, or a list of them (see above
          for those that depend on the data)
        :param line_width: width of the lines, in points
        :param line_style: any matplotlib line style, e.g., "-", "--", ":" or "-."
        :param ymin: where the lines start, as a fraction of the height of the axes (0 is the bottom)
        :param ymax: where the lines end, as a fraction of the height of the axes (1 is the top)
        :param zorder: if not None, drawing order in the subplot (higher ones are drawn over lower ones)
        """
        # pylint: disable=too-many-arguments
        positions = [x_position] if np.ndim(x_position) == 0 else list(x_position)
        super().__init__(**kwargs, x_values=positions, y_values=[0] * len(positions))
        self.x_position = x_position
        self.line_width = line_width
        self.line_style = line_style
        self.ymin = ymin
        self.ymax = ymax
        self.zorder = zorder

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None or axes is plt else axes
        positions = _numeric_positions(self, self.x_position)
        for index, position in enumerate(positions):
            axes.axvline(x=position, ymin=self.ymin, ymax=self.ymax, color=self.color, linestyle=self.line_style,
                         lw=self.line_width, alpha=self.alpha, label=self.label if index == 0 else None,
                         **({} if self.zorder is None else dict(zorder=self.zorder)))
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class AxisTicks(Element):
    """Draw short marks that start on one of the four sides (the axis line) of the subplot and go into it, at the
    given positions along that side, e.g., to mark special values (like the zero of a quantity) on the bottom axis.
    """
    edges = ("bottom", "top", "left", "right")
    length_units_options = ("axes", "data")

    def __init__(self, positions: Iterable[float], length: float, edge: str = "bottom", length_units: str = "axes",
                 start: float | None = None, line_width: float = 1, line_style: LineStyleType = "-",
                 color: ColorType | None = "black", alpha: float | None = 1, zorder: float | None = None,
                 **kwargs) -> None:
        """
        :param positions: where the marks are along the side, in data units (x values for the bottom and top
          sides, y values for the left and right ones)
        :param length: length of the marks
        :param edge: side of the subplot where the marks start: "bottom", "top", "left" or "right"
        :param length_units: "axes" if `length` is a fraction of the size of the axes across the marks (e.g.,
          0.05 for a twentieth of the height with the bottom side), or "data" if it is in data units
        :param start: with length_units="data", the value (in data units, along the axis across the marks) where
          the side is, e.g., the lower y limit of the plot for the bottom side. Not used with "axes".
        :param line_width, line_style, color, alpha, zorder: see :class:`VerticalLine`
        """
        # pylint: disable=too-many-arguments
        if edge not in self.edges:
            raise ValueError(f"Invalid edge {edge!r}: it must be one of {self.edges}")
        if length_units not in self.length_units_options:
            raise ValueError(f"Invalid length_units {length_units!r}: it must be one of {self.length_units_options}")
        if length_units == "data" and start is None:
            raise ValueError("The start value (data coordinates of the side) is needed with length_units='data'")
        super().__init__(color=color, alpha=alpha, **kwargs)
        self.positions = list(positions)
        self.length = length
        self.edge = edge
        self.length_units = length_units
        self.start = start
        self.line_width = line_width
        self.line_style = line_style
        self.zorder = zorder

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        inward = 1 if self.edge in ("bottom", "left") else -1
        if self.length_units == "axes":
            first = 0 if self.edge in ("bottom", "left") else 1
            kwargs = dict(transform=axes.get_xaxis_transform() if self.edge in ("bottom", "top")
                          else axes.get_yaxis_transform())
        else:
            first = self.start
            kwargs = {}
        last = first + inward * self.length
        if self.zorder is not None:
            kwargs["zorder"] = self.zorder
        draw = axes.vlines if self.edge in ("bottom", "top") else axes.hlines
        draw(self.positions, first, last, colors=self.color, linestyles=self.line_style,
             linewidths=self.line_width, alpha=self.alpha, **kwargs)


def _format_value(value: float) -> str:
    """Short text of a value found in the data, for the notes of :class:`Callout`."""
    value = float(value)
    return f"{value:.0f}" if 1000 <= abs(value) < 1e7 else f"{value:.3g}"


def _inside(axes: Axes, x: float, y: float) -> tuple[float, float]:
    """(x, y) moved to the edge of the axes if it is outside them (e.g., cut by y_max), so that what points at it is
    still drawn."""
    return (float(np.clip(x, *sorted(axes.get_xlim()))), float(np.clip(y, *sorted(axes.get_ylim()))))


def _data_points(element: Element) -> tuple[np.ndarray, np.ndarray]:
    """The finite (x, y) points of an element, in the coordinates of its plot (also for horizontal bars)."""
    try:
        x_values = np.asarray(element.x_values, dtype=float)
        y_values = np.asarray(element.y_values, dtype=float)
    except (AttributeError, TypeError, ValueError):
        return np.array([]), np.array([])
    if isinstance(element, BarData) and not element.vertical:
        x_values, y_values = y_values, x_values
    if x_values.shape != y_values.shape:
        return np.array([]), np.array([])
    finite = np.isfinite(x_values) & np.isfinite(y_values)
    return x_values[finite], y_values[finite]


class Arrow(Element):
    """An arrow from `start` to `end`, both (x, y) in data coordinates, with an optional text at its start."""

    def __init__(self, start: Sequence[float], end: Sequence[float], text: str | None = None,
                 color: ColorType = "black", line_width: float = 1, line_style: LineStyleType = "-",
                 alpha: float = 1, font_size: float | str = "small") -> None:
        # pylint: disable=too-many-arguments
        super().__init__(color=color, alpha=alpha)
        self.start, self.end, self.text = tuple(start), tuple(end), text
        self.line_width, self.line_style, self.font_size = line_width, line_style, font_size

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None or axes is plt else axes
        axes.annotate("", xy=self.end, xytext=self.start, zorder=5,
                      arrowprops=dict(arrowstyle="->", color=self.color, linewidth=self.line_width,
                                      linestyle=self.line_style, alpha=self.alpha, shrinkA=0, shrinkB=0))
        if self.text:
            # The text goes beyond the start of the arrow, away from where it points
            horizontal = "right" if self.end[0] > self.start[0] else "left" if self.end[0] < self.start[0] \
                else "center"
            vertical = "top" if self.end[1] > self.start[1] else "bottom"
            axes.text(*self.start, self.text, color=self.color, alpha=self.alpha, fontsize=self.font_size,
                      ha=horizontal, va=vertical, zorder=5)


class Text(Element):
    """A text at a given position: (x, y) in data coordinates, or as fractions of the width and height of the axes
    with `coordinates="axes"`."""

    def __init__(self, x: float, y: float, text: str, color: ColorType = "black", alpha: float = 1,
                 font_size: float | str = "small", horizontal_alignment: str = "center",
                 vertical_alignment: str = "center", coordinates: str = "data") -> None:
        # pylint: disable=too-many-arguments
        if coordinates not in ("data", "axes"):
            raise ValueError(f'Invalid coordinates {coordinates!r}: it must be "data" or "axes".')
        super().__init__(color=color, alpha=alpha)
        self.x, self.y, self.text = x, y, text
        self.font_size, self.coordinates = font_size, coordinates
        self.horizontal_alignment, self.vertical_alignment = horizontal_alignment, vertical_alignment

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None or axes is plt else axes
        axes.text(self.x, self.y, self.text, color=self.color, alpha=self.alpha, fontsize=self.font_size,
                  ha=self.horizontal_alignment, va=self.vertical_alignment, zorder=5,
                  **(dict(transform=axes.transAxes) if self.coordinates == "axes" else {}))


class Callout(Element):
    """An arrow and a text at a point found in the data drawn in the subplot:

    - `at="max"` and `at="min"`: the point with the largest or smallest y value.
    - `at="clipped"`: where each curve leaves the subplot through the top (because of `y_max`), with the largest value
      that it reaches.

    `text` may use the fields `{x}`, `{y}` and `{group}` of the point, e.g., "best: {y:.2f}". With `group`, only the
    data of that group are searched.
    """
    valid_positions = ("max", "min", "clipped")

    def __init__(self, at: str = "max", text: str | None = None, group: str | None = None,
                 offset: Sequence[float] | None = None, color: ColorType | None = None, line_width: float = 1,
                 line_style: LineStyleType = "-", alpha: float = 1, font_size: float | str | None = None) -> None:
        """
        :param offset: position of the text with respect to the point, (x, y) in points (chosen if None)
        """
        # pylint: disable=too-many-arguments
        if at not in self.valid_positions:
            raise ValueError(f"Invalid position at={at!r}: it must be one of "
                             f"{', '.join(map(repr, self.valid_positions))}.")
        super().__init__(color=color, alpha=alpha)
        self.at, self.text, self.group, self.offset = at, text, group, offset
        self.line_width, self.line_style, self.font_size = line_width, line_style, font_size

    def render(self, axes: _Axes | None = None) -> None:
        """Nothing is drawn until the plot is complete, see :meth:`finish`."""

    def finish(self, axes: Axes, drawn: Sequence[tuple[str, Element]]) -> None:
        items = [(name, pld) for name, pld in drawn if self.group is None or str(name) == str(self.group)]
        if not items:
            if self.group is not None and drawn:
                groups = ", ".join(sorted({repr(str(name)) for name, _ in drawn}))
                raise ValueError(f"Callout: there is no group {self.group!r} in the subplot, only {groups}.")
            return
        # enb raises numpy errors: points outside a logarithmic scale must not stop the figure
        with np.errstate(all="ignore"):
            if self.at == "clipped":
                self._write_clipped(axes, items)
            else:
                self._write_extreme(axes, items)

    def _write_extreme(self, axes: Axes, items: list[tuple[str, Element]]) -> None:
        curves = [(name, pld) for name, pld in items if isinstance(pld, (LineData, StepData, BarData))]
        best = None
        for name, pld in curves or items:
            if not isinstance(pld, PlottableData2D):
                continue
            x_values, y_values = _data_points(pld)
            if len(y_values) == 0:
                continue
            index = int(np.argmax(y_values) if self.at == "max" else np.argmin(y_values))
            if best is None or (y_values[index] > best[1] if self.at == "max" else y_values[index] < best[1]):
                best = x_values[index], y_values[index], name, pld
        if best is None:
            return
        x, y, name, pld = best
        text = _format_value(y) if self.text is None else self.text.format(x=x, y=y, group=name)
        point = _inside(axes, x, y)
        fraction_x, fraction_y = _axes_fraction(axes, np.array([point[0]]), np.array([point[1]]))[0]
        offset = self.offset if self.offset is not None else (-30 if fraction_x > 0.6 else 30,
                                                             -22 if fraction_y > 0.7 else 22)
        color = self.color if self.color is not None else "black"
        axes.annotate(text, xy=point, xytext=offset, textcoords="offset points", color=color, alpha=self.alpha,
                      fontsize=self.font_size or "small", zorder=6,
                      ha="right" if offset[0] < 0 else "left" if offset[0] > 0 else "center",
                      va="top" if offset[1] < 0 else "bottom",
                      bbox=dict(boxstyle="square,pad=0.15", facecolor=(1, 1, 1, 0.8), edgecolor="none"),
                      arrowprops=dict(arrowstyle="->", color=color, linewidth=self.line_width,
                                      linestyle=self.line_style, alpha=self.alpha, shrinkA=1, shrinkB=2))

    def _write_clipped(self, axes: Axes, items: list[tuple[str, Element]]) -> None:
        x_low, x_high = sorted(axes.get_xlim())
        y_low, y_high = sorted(axes.get_ylim())
        notes = []
        for name, pld in items:
            if not isinstance(pld, (LineData, StepData, ScatterData, BarData)):
                continue
            x_values, y_values = _data_points(pld)
            shown = (x_values >= x_low) & (x_values <= x_high)
            x_values, y_values = x_values[shown], y_values[shown]
            above = np.flatnonzero(y_values > y_high + 1e-9 * (y_high - y_low))
            if not len(above):
                continue
            first = above[0]
            x_position = x_values[first]
            # The note goes beside the curve: left of one that rises into the top, right of the others
            rising = first > 0
            if first > 0:
                # Where the segment crosses the top
                fraction = (y_high - y_values[first - 1]) / (y_values[first] - y_values[first - 1])
                x_position = x_values[first - 1] + fraction * (x_values[first] - x_values[first - 1])
            top = float(y_values.max())
            text = f"\u2191 {_format_value(top)}" if self.text is None \
                else self.text.format(x=x_position, y=top, group=name)
            notes.append((float(_axes_fraction(axes, np.array([x_position]), np.array([y_high]))[0, 0]), text,
                          self.color if self.color is not None else pld.color, rising))
        levels = []  # x position of the last note of each line of notes
        for x_position, text, color, rising in sorted(notes, key=lambda note: note[0]):
            level = next((i for i, last in enumerate(levels) if x_position - last >= 0.17), len(levels))
            levels[level:level + 1] = [x_position]
            left_of_curve = x_position > 0.85 or (rising and x_position > 0.15)
            axes.annotate(text, xy=(x_position, 1), xycoords="axes fraction",
                          xytext=self.offset or (-5 if left_of_curve else 5, -3 - 11 * level),
                          textcoords="offset points", va="top", ha="right" if left_of_curve else "left",
                          fontsize=self.font_size or "x-small", color=color if color is not None else "black",
                          alpha=self.alpha, zorder=5,
                          bbox=dict(boxstyle="square,pad=0.15", facecolor=(1, 1, 1, 0.8), edgecolor="none"))


class Gap(Element):
    """The vertical distance between two curves of the subplot, drawn as a double arrow with its value.

    The curves are those of the groups `first` and `second` (by default, the first two curves of the subplot), and the
    distance is measured at `at`: an x value, or "max" or "min" for where the distance is largest or smallest. The curves
    are interpolated linearly. `text` may use the fields `{gap}`, `{x}`, `{first}` and `{second}`; `gap` is the value
    of the first curve minus that of the second.
    """

    def __init__(self, first: str | None = None, second: str | None = None, at: float | str = "max",
                 text: str = "{gap:.3g}", color: ColorType = "black", line_width: float = 1,
                 line_style: LineStyleType = "-", alpha: float = 1, font_size: float | str = "small") -> None:
        # pylint: disable=too-many-arguments
        if isinstance(at, str) and at not in ("max", "min"):
            raise ValueError(f'Invalid position at={at!r}: it must be "max", "min" or an x value.')
        super().__init__(color=color, alpha=alpha)
        self.first, self.second, self.at, self.text = first, second, at, text
        self.line_width, self.line_style, self.font_size = line_width, line_style, font_size

    def render(self, axes: _Axes | None = None) -> None:
        """Nothing is drawn until the plot is complete, see :meth:`finish`."""

    def finish(self, axes: Axes, drawn: Sequence[tuple[str, Element]]) -> None:
        curves = [(name, pld) for name, pld in drawn if isinstance(pld, (LineData, StepData))]
        available = ", ".join(repr(str(name)) for name, _ in curves) or "none"

        def pick(wanted: str | None, default: int) -> tuple[str, np.ndarray, np.ndarray]:
            found = [c for c in curves if str(c[0]) == str(wanted)] if wanted is not None else curves[default:]
            if not found:
                raise ValueError(f"Gap: two curves of one subplot are needed; the curves of this one are: {available}.")
            x_values, y_values = _data_points(found[0][1])
            order = np.argsort(x_values, kind="stable")
            return found[0][0], x_values[order], y_values[order]

        first_name, first_x, first_y = pick(self.first, 0)
        second_name, second_x, second_y = pick(self.second, 1)
        if not len(first_x) or not len(second_x):
            return
        low, high = max(first_x[0], second_x[0]), min(first_x[-1], second_x[-1])
        if isinstance(self.at, str):
            positions = np.union1d(first_x, second_x)
            positions = positions[(positions >= low) & (positions <= high)]
        else:
            positions = np.array([float(self.at)]) if low <= self.at <= high else np.array([])
        if not len(positions):
            raise ValueError(f"Gap: the curves of {str(first_name)!r} and {str(second_name)!r} have no common x "
                             f"range{'' if isinstance(self.at, str) else f' that contains {self.at}'}.")
        first_at = np.interp(positions, first_x, first_y)
        second_at = np.interp(positions, second_x, second_y)
        distances = np.abs(first_at - second_at)
        index = int(np.argmin(distances) if self.at == "min" else np.argmax(distances))
        x, top, bottom = positions[index], first_at[index], second_at[index]
        # The arrow is cut at the edges of the axes, the value is that of the curves
        upper, lower = _inside(axes, x, top), _inside(axes, x, bottom)
        axes.annotate("", xy=upper, xytext=lower, zorder=5,
                      arrowprops=dict(arrowstyle="<->", color=self.color, linewidth=self.line_width,
                                      linestyle=self.line_style, alpha=self.alpha, shrinkA=0, shrinkB=0))
        with np.errstate(all="ignore"):
            left = _axes_fraction(axes, np.array([upper[0]]), np.array([upper[1]]))[0, 0] > 0.8
        axes.annotate(self.text.format(gap=top - bottom, x=x, first=first_name, second=second_name),
                      xy=(upper[0], (upper[1] + lower[1]) / 2), xytext=(-5 if left else 5, 0), textcoords="offset points",
                      ha="right" if left else "left", va="center", color=self.color, alpha=self.alpha,
                      fontsize=self.font_size, zorder=6,
                      bbox=dict(boxstyle="square,pad=0.15", facecolor=(1, 1, 1, 0.8), edgecolor="none"))


class Custom(Element):
    """Run a function of yours on the matplotlib axes of each subplot, after everything else has been drawn, so that it
    can add whatever matplotlib allows. The figure is `axes.figure`."""
    after_all = True

    def __init__(self, function: Callable[[Axes], object]) -> None:
        if not callable(function):
            raise TypeError(f"Custom needs a callable that receives the matplotlib axes, not {function!r}.")
        super().__init__()
        self.function = function

    def render(self, axes: _Axes | None = None) -> None:
        """Nothing is drawn until the plot is complete, see :meth:`finish`."""

    def finish(self, axes: Axes, drawn: Sequence[tuple[str, Element]]) -> None:
        self.function(axes)


class ParetoFront(PlottableData2D):
    """The Pareto front (the non-dominated points) of a set of (x, y) points, e.g., rate vs. distortion or time vs.
    size: a point is dominated when another one is at least as good in both coordinates and better in one. The
    front is drawn as a staircase that bounds the region dominated by the points, with the front points marked.
    Points that are not on the front are not drawn (draw them with the analyzer, or with ScatterData).
    """
    alpha = 1

    def __init__(self, x_values: _Values, y_values: _Values, x_better: str = "low", y_better: str = "high",
                 show_markers: bool = True, line_width: float = 1, line_style: LineStyleType = "-",
                 color: ColorType | None = "black", **kwargs) -> None:
        """
        :param x_values, y_values: coordinates of all the points (dominated or not)
        :param x_better, y_better: "low" if smaller values are better in that coordinate (e.g., rate, time,
          error), "high" if larger ones are (e.g., PSNR, accuracy)
        :param show_markers: if True, the points of the front are marked with open circles
        :param line_width, line_style, color: style of the staircase and of the marks
        """
        # pylint: disable=too-many-arguments
        for name, value in (("x_better", x_better), ("y_better", y_better)):
            if value not in ("low", "high"):
                raise ValueError(f"Invalid {name} {value!r}: it must be 'low' or 'high'")
        indices = self.non_dominated(x_values, y_values, x_better, y_better)
        x_values, y_values = list(x_values), list(y_values)
        super().__init__(x_values=[x_values[i] for i in indices], y_values=[y_values[i] for i in indices],
                         color=color, **kwargs)
        self.x_better = x_better
        self.y_better = y_better
        self.show_markers = show_markers
        self.line_width = line_width
        self.line_style = line_style

    @staticmethod
    def non_dominated(x_values: Iterable[float], y_values: Iterable[float], x_better: str = "low",
                      y_better: str = "high") -> list[int]:
        """Indices of the non-dominated points, sorted from the best x to the worst x. Points with nan coordinates
        are ignored; of several identical points, only the first one is kept."""
        x_sign = 1 if x_better == "low" else -1
        y_sign = 1 if y_better == "low" else -1
        points = sorted((x_sign * float(x), y_sign * float(y), i)
                        for i, (x, y) in enumerate(zip(x_values, y_values))
                        if not (np.isnan(float(x)) or np.isnan(float(y))))
        front = []
        best_y = float("inf")
        for x_value, y_value, index in points:
            # Sorted by (better x first, better y first): a point is on the front iff its y beats all previous ones
            if y_value < best_y:
                front.append(index)
                best_y = y_value
        return front

    def staircase(self) -> tuple[list, list]:
        """Coordinates of the staircase line through the front points (sorted from the best x to the worst)."""
        x_stairs, y_stairs = [], []
        for i, (x_value, y_value) in enumerate(zip(self.x_values, self.y_values)):
            if i > 0:
                x_stairs.append(x_value)
                y_stairs.append(self.y_values[i - 1])
            x_stairs.append(x_value)
            y_stairs.append(y_value)
        return x_stairs, y_stairs

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        x_stairs, y_stairs = self.staircase()
        axes.plot(x_stairs, y_stairs, color=self.color, linestyle=self.line_style, linewidth=self.line_width,
                  alpha=self.alpha, label=self.label, zorder=3)
        if self.show_markers:
            axes.plot(self.x_values, self.y_values, linestyle="none", marker="o", markerfacecolor="none",
                      markeredgecolor=self.color, markersize=2 * (self.marker_size or 4),
                      markeredgewidth=self.line_width, alpha=self.alpha, zorder=3)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class MatrixData(PlottableData2D):
    """A matrix of values drawn as colored cells, e.g., the result of a 2D histogram.
    See https://matplotlib.org/stable/gallery/color/colormap_reference.html
    """
    # pylint: disable=too-many-instance-attributes

    # The positions of the columns and of the rows of the matrix, which need not be as many
    _paired_values = False
    color_map = "Reds"
    interpolation = "none"
    origin = "lower"
    alpha = 1
    aspect = "equal"
    vmin = None
    vmax = None
    show_cmap_bar = True
    no_data_color = (1, 1, 1, 0)
    bad_data_color = "magenta"
    #: Text written in each cell, [x][y] like the values (None: no text)
    cell_text = None
    #: If True, the cells are drawn at their edges, in data units (they can have different sizes)
    true_edges = False

    def __init__(self, x_edges: _Values, y_edges: _Values, matrix_values: np.ndarray,
                 color_map: str | Colormap | None = None, colormap_label: str | None = None, vmin: float | None = None,
                 vmax: float | None = None, no_data_color: ColorType = (1, 1, 1, 0),
                 bad_data_color: ColorType = "magenta", cell_text: Sequence[Sequence[str]] | None = None,
                 true_edges: bool = False, **kwargs) -> None:
        """
        :param x_edges: the edges of the histogram along the x axis.
        :param y_edges: the edges of the histogram along the y axis.
        :param matrix_values: values of the histogram (2d array of dimensions
          given by the length of x_edges and y_edges).
        :param no_data_color: color shown in the bins without data (nan values); with the default, they are transparent
        :param bad_data_color: color shown for the values above vmax
        :param vmin: minimum value considered in the histogram
        :param vmax: minimum value considered in the histogram
        :param cell_text: if not None, the text written in each cell, indexed [x][y] as the values
        :param true_edges: if True, the cells go from edge to edge in data units; by default they all have the same
          size, and cell i is centered on i
        :param kwargs: additional parameters passed to the parent class
          initializer
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=tuple(x_edges) if true_edges else tuple(x - 0.5 for x in range(len(x_edges))),
                         y_values=tuple(y_edges) if true_edges else tuple(y - 0.5 for y in range(len(y_edges))),
                         **kwargs)
        self.true_edges = true_edges
        self.cell_text = cell_text
        self.x_edges = x_edges
        self.y_edges = y_edges
        self.matrix_values = matrix_values
        self.colormap_label = colormap_label
        self.vmin = vmin
        self.vmax = vmax
        self.color_map = color_map if color_map is not None else self.color_map
        self.bad_data_color = bad_data_color
        self.no_data_color = no_data_color

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes

        cmap = (matplotlib.colormaps[self.color_map] if isinstance(self.color_map, str)
                else self.color_map).copy()
        cmap.set_under(color=self.no_data_color)
        cmap.set_over(color=self.bad_data_color)
        cmap.set_bad(color=self.no_data_color)

        values = self.matrix_values.swapaxes(0, 1)
        if self.true_edges:
            axes_image = axes.pcolormesh(np.asarray(self.x_edges, dtype=float), np.asarray(self.y_edges, dtype=float),
                                         np.ma.masked_invalid(values), cmap=cmap, alpha=self.alpha,
                                         vmin=self.vmin, vmax=self.vmax, shading="flat")
        else:
            axes_image = axes.imshow(values, cmap=cmap,
                                     origin=self.origin,
                                     interpolation=self.interpolation,
                                     alpha=self.alpha, aspect=self.aspect,
                                     vmin=self.vmin, vmax=self.vmax)
        if self.cell_text is not None:
            self._write_cell_text(axes, axes_image)
        if self.show_cmap_bar:
            plt.colorbar(axes_image, label=self.colormap_label,
                         ticks=list(np.linspace(self.vmin, self.vmax, 5))
                         if self.vmin is not None and self.vmax is not None else None,
                         fraction=0.1, ax=axes)
        if self.y_label:
            axes.set_ylabel(self.y_label)

    def _write_cell_text(self, axes: _Axes, image) -> None:
        """Private to render. Write the text of each cell, in black or white according to the color of the cell."""
        if self.true_edges:
            x_centers = (np.asarray(self.x_edges[:-1], dtype=float) + np.asarray(self.x_edges[1:], dtype=float)) / 2
            y_centers = (np.asarray(self.y_edges[:-1], dtype=float) + np.asarray(self.y_edges[1:], dtype=float)) / 2
        else:
            x_centers, y_centers = range(self.matrix_values.shape[0]), range(self.matrix_values.shape[1])
        for (i, j), value in np.ndenumerate(self.matrix_values):
            text = self.cell_text[i][j]
            if not text:
                continue
            red, green, blue, _ = image.cmap(image.norm(value)) if np.isfinite(value) else (1, 1, 1, 0)
            axes.text(x_centers[i], y_centers[j], text, ha="center", va="center", fontsize="small",
                      color="white" if 0.299 * red + 0.587 * green + 0.114 * blue < 0.5 else "black")


class TableData(PlottableData2D):
    """Display a 2D table of data.
    """
    def __init__(self, x_values: Sequence, y_values: Sequence, cell_text: Sequence[Sequence],
                 x_label: str | None = None, y_label: str | None = None, cell_alignment: str = "center",
                 col_header_aligment: str = "center", row_header_alignment: str = "left", edges: str = "open",
                 highlight_best_row: str | None = None, highlight_best_column: str | None = None) -> None:
        """
        :param x_values: list of column headers
        :param y_values: list of row headers
        :param cell_text: list of lists containing the cell text to display
        :param cell_alignment: text alignment for the data cells
        :param col_header_alignment: text alignment for the column headers
        :param row_header_alignment: text alignment for the row headers
        :param edges: argument passed to plt.table
          (substring of 'BRTL' or {'open', 'closed', 'horizontal', 'vertical'})
        :param highlight_best_row: if not None, it must be either "low" or "high". In those cases, the
          best (lowest or highest) value of each column is highlighted.
        :param highlight_best_column: if not None, it must be either "low" or "high". In those cases, the
          best (lowest or highest) value of each row is highlighted.
        """
        super().__init__(x_values=[None], y_values=[None], x_label=x_label, y_label=y_label)
        self.x_values = x_values
        self.y_values = y_values
        self.cell_text = cell_text
        self.cell_alignment = cell_alignment
        self.col_header_alignment = col_header_aligment
        self.row_header_alignment = row_header_alignment
        self.edges = edges
        self.highlight_best_row = highlight_best_row
        self.highlight_best_column = highlight_best_column

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        axes.axis('tight')
        axes.axis('off')

        table = axes.table(cellText=self.cell_text,colLabels=self.x_values,rowLabels=self.y_values,
                   loc="center", cellLoc=self.cell_alignment,
                   rowLoc=self.row_header_alignment, colLoc=self.col_header_alignment,
                   bbox=[0,0,1,1], edges=self.edges)

        # Make headers bold and the background transparent
        for (row, col), cell in table.get_celld().items():
            if (row == 0) or (col == -1):
                cell.set_text_props(
                    fontproperties=matplotlib.font_manager.FontProperties(weight='bold'))
            cell.set_facecolor((1,1,0,0))

        def to_float(cell) -> float | None:
            """The number of a cell, or None if the cell is empty (no data for that combination)."""
            try:
                return float(cell)
            except ValueError:
                return None

        # Highlight the best column in each row (empty cells are ignored)
        if self.highlight_best_column is not None:
            for row_index, row in enumerate(self.cell_text):
                row_values = [to_float(c) for c in row]
                present = [v for v in row_values if v is not None]
                if not present:
                    continue
                if self.highlight_best_column.lower() == "low":
                    best_value = min(present)
                else:
                    assert self.highlight_best_column.lower() == "high", f"Invalid {self.highlight_best_column=}"
                    best_value = max(present)
                for col_index, col_value in enumerate(row_values):
                    if col_value is not None and col_value == best_value:
                        table.get_celld()[(row_index+1, col_index)].set_text_props(
                            fontproperties=matplotlib.font_manager.FontProperties(weight='bold'))

        # Highlight the best row in each column
        if self.highlight_best_row is not None:
            column_count = len(self.cell_text[0])
            for col_index in range(column_count):
                col_values = [to_float(r[col_index]) for r in self.cell_text]
                present = [v for v in col_values if v is not None]
                if not present:
                    continue
                if self.highlight_best_row.lower() == "low":
                    best_value = min(present)
                else:
                    assert self.highlight_best_row.lower() == "high", f"Invalid {self.highlight_best_row=}"
                    best_value = max(present)
                for row_index, row in enumerate(self.cell_text):
                    if to_float(row[col_index]) == best_value:
                        table.get_celld()[(row_index+1, col_index)].set_text_props(
                            fontproperties=matplotlib.font_manager.FontProperties(weight='bold'))


class PlottableDataXYZ(Element):
    """Base class of the elements that draw a numeric z over two continuous numeric columns x and y (a surface, a
    set of contour lines). The (x, y) samples do not need to lie on a grid: scattered samples are triangulated.

    Samples with a missing or infinite coordinate are ignored, and the samples with the same (x, y) are replaced by
    their mean z (e.g., the same configuration measured on several files), except where noted.
    """
    # pylint: disable=too-many-instance-attributes

    #: Matplotlib projection of the axes that the element is drawn in: "3d", or None for the usual 2D axes
    projection = None
    color_map = "viridis"
    alpha = 0.8

    def __init__(self, x_values: _Values, y_values: _Values, z_values: _Values, z_label: str | None = None,
                 color_map: str | Colormap | None = None, vmin: float | None = None, vmax: float | None = None,
                 show_colorbar: bool = True, **kwargs) -> None:
        """
        :param x_values, y_values, z_values: coordinates of the samples (sequences of the same length)
        :param z_label: label of the z axis (3D) or of the color bar
        :param color_map: name of the matplotlib colormap that maps z to colors, where z is mapped to colors
        :param vmin, vmax: z values of the ends of the colormap (if None, the range of z)
        :param show_colorbar: if True and z is mapped to colors, a color bar is drawn (the renderer replaces the one
          of each panel with a shared one when there are several panels)
        """
        # pylint: disable=too-many-arguments
        self.x_values = np.asarray(x_values, dtype=float).reshape(-1)
        self.y_values = np.asarray(y_values, dtype=float).reshape(-1)
        self.z_values = np.asarray(z_values, dtype=float).reshape(-1)
        if not len(self.x_values) == len(self.y_values) == len(self.z_values):
            raise ValueError(f"Invalid lengths of x_values, y_values and z_values "
                             f"({len(self.x_values)}, {len(self.y_values)}, {len(self.z_values)})")
        super().__init__(**kwargs)
        self.z_label = z_label
        self.color_map = color_map if color_map is not None else self.color_map
        self.vmin = vmin
        self.vmax = vmax
        self.show_colorbar = show_colorbar

    #: True if the element cannot share its axes with those of other groups (the renderer then draws a panel per group)
    needs_own_panel = False

    def finite_points(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The samples whose three coordinates are finite, as three arrays."""
        keep = np.isfinite(self.x_values) & np.isfinite(self.y_values) & np.isfinite(self.z_values)
        return self.x_values[keep], self.y_values[keep], self.z_values[keep]

    def averaged_points(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """The finite samples with the repeated (x, y) positions merged into one of mean z, sorted by (x, y), as
        three arrays."""
        x_values, y_values, z_values = self.finite_points()
        if len(x_values) == 0:
            return x_values, y_values, z_values
        positions, inverse = np.unique(np.column_stack([x_values, y_values]), axis=0, return_inverse=True)
        inverse = np.asarray(inverse).reshape(-1)
        counts = np.bincount(inverse)
        means = np.bincount(inverse, weights=z_values) / counts
        return positions[:, 0], positions[:, 1], means

    def grid(self) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """If the merged samples are exactly all the nodes of a grid (the cartesian product of the distinct x and
        distinct y values, at least 2 of each), return (X, Y, Z), three 2D arrays indexed [y, x]; otherwise None."""
        x_values, y_values, z_values = self.averaged_points()
        x_nodes, y_nodes = np.unique(x_values), np.unique(y_values)
        if len(x_nodes) < 2 or len(y_nodes) < 2 or len(x_nodes) * len(y_nodes) != len(x_values):
            return None
        z_grid = np.empty((len(y_nodes), len(x_nodes)))
        z_grid[np.searchsorted(y_nodes, y_values), np.searchsorted(x_nodes, x_values)] = z_values
        x_grid, y_grid = np.meshgrid(x_nodes, y_nodes)
        return x_grid, y_grid, z_grid

    def triangulation(self) -> tuple[Triangulation, np.ndarray]:
        """The Delaunay triangulation of the merged samples, and their z values: (matplotlib Triangulation, z)."""
        # pylint: disable=import-outside-toplevel
        import matplotlib.tri
        x_values, y_values, z_values = self.averaged_points()
        if len(x_values) < 3:
            raise ValueError(f"{type(self).__name__} needs at least 3 samples with different (x, y) positions, "
                             f"found {len(x_values)}.")
        try:
            return matplotlib.tri.Triangulation(x_values, y_values), z_values
        except (RuntimeError, ValueError) as ex:
            raise ValueError(f"{type(self).__name__} cannot triangulate the (x, y) samples (are they all on a "
                             f"line?): {ex}") from ex

    def z_range(self) -> tuple[float, float]:
        """The (minimum, maximum) of the colormap: vmin and vmax if given, else the range of the finite z values."""
        finite = self.finite_points()[2]
        low = self.vmin if self.vmin is not None else (float(finite.min()) if len(finite) else 0.0)
        high = self.vmax if self.vmax is not None else (float(finite.max()) if len(finite) else 1.0)
        if low == high:
            low, high = low - 0.5, high + 0.5
        return low, high

    def norm(self) -> Normalize:
        """The matplotlib normalization that maps z_range() to the colormap."""
        # pylint: disable=import-outside-toplevel
        import matplotlib.colors
        return matplotlib.colors.Normalize(*self.z_range())

    def colormap(self) -> Colormap:
        """The matplotlib colormap of the element."""
        return matplotlib.colormaps[self.color_map] if isinstance(self.color_map, str) else self.color_map

    def add_colorbar(self, axes: Axes, mappable=None, **kwargs) -> Colorbar:
        """Add a color bar of the colormap of the element to the figure of the axes, taking space from them."""
        # pylint: disable=import-outside-toplevel
        import matplotlib.cm
        mappable = mappable if mappable is not None else matplotlib.cm.ScalarMappable(
            norm=self.norm(), cmap=self.colormap())
        kwargs.setdefault("label", self.z_label)
        return axes.figure.colorbar(mappable, ax=axes, **kwargs)

    def render_axis_labels(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        if self.z_label is not None and hasattr(axes, "set_zlabel"):
            axes.set_zlabel(self.z_label)


class SurfaceData(PlottableDataXYZ):
    """A numeric z over (x, y) in a 3D axes, drawn as a surface, a wireframe or a cloud of 3D points (`kind`).
    Gridded samples (every combination of some x and y values) give a regular mesh; scattered samples are
    triangulated, so the surface also works for them.
    """
    projection = "3d"
    valid_kinds = ("surface", "wireframe", "scatter")

    def __init__(self, x_values: _Values, y_values: _Values, z_values: _Values, kind: str = "surface",
                 elev: float | None = None, azim: float | None = None, z_min: float | None = None,
                 z_max: float | None = None, line_width: float = 0.6, marker_size: float = 14,
                 color_by_z: bool | None = None, **kwargs) -> None:
        """
        :param kind: "surface" (a filled mesh; transparent when `alpha` < 1), "wireframe" (only the mesh lines) or
          "scatter" (one 3D point per sample, none are merged)
        :param elev, azim: elevation and azimuth of the point of view, in degrees (matplotlib's default is 30, -60)
        :param z_min, z_max: limits of the z axis (if None, those of the data)
        :param line_width: width of the mesh lines of the wireframe
        :param marker_size: area of the points of the "scatter" kind
        :param color_by_z: if True, the color of the surface (or of the points) follows z through the colormap and a
          color bar is drawn; if False, it has the color of the element; if None, the renderer chooses (True when
          only one group is drawn in the axes). A wireframe always has the color of the element.
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values, y_values, z_values, **kwargs)
        if kind not in self.valid_kinds:
            close = difflib.get_close_matches(str(kind), self.valid_kinds, n=1)
            raise ValueError(f"Invalid kind {kind!r}: it must be one of {', '.join(map(repr, self.valid_kinds))}."
                             + (f" Did you mean {close[0]!r}?" if close else ""))
        self.kind = kind
        self.elev = elev
        self.azim = azim
        self.z_min = z_min
        self.z_max = z_max
        self.line_width = line_width
        self.marker_size = marker_size
        self.color_by_z = color_by_z

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        if getattr(axes, "name", None) != "3d":
            raise TypeError("SurfaceData must be drawn in 3D axes (created with projection='3d'), "
                            f"not in {axes!r}")
        with np.errstate(all="ignore"), warnings.catch_warnings():
            # enb turns warnings into errors; matplotlib's 3D shading can warn about degenerate (flat) faces
            warnings.simplefilter("ignore")
            self._render(axes)
        self.render_axis_labels(axes=axes)
        if self.z_min is not None or self.z_max is not None:
            axes.set_zlim(self.z_min, self.z_max)
        if self.elev is not None or self.azim is not None:
            axes.view_init(elev=self.elev, azim=self.azim)

    def _render(self, axes: Axes) -> None:
        color_by_z = bool(self.color_by_z) and self.kind != "wireframe"
        color_kwargs = dict(cmap=self.colormap(), norm=self.norm()) if color_by_z else dict(
            color=self.color if self.color is not None else "C0")
        artist = None
        if self.kind == "scatter":
            x_values, y_values, z_values = self.finite_points()
            scatter_kwargs = dict(c=z_values, **color_kwargs) if color_by_z else color_kwargs
            artist = axes.scatter(x_values, y_values, z_values, s=self.marker_size, alpha=self.alpha,
                                  marker=self.marker if self.marker not in (None, "", " ", "None") else "o",
                                  linewidths=0, **scatter_kwargs)
        else:
            grid = self.grid()
            if grid is not None:
                x_grid, y_grid, z_grid = grid
                if self.kind == "wireframe":
                    axes.plot_wireframe(x_grid, y_grid, z_grid, color=color_kwargs["color"],
                                        linewidth=self.line_width, alpha=self.alpha)
                else:
                    artist = axes.plot_surface(x_grid, y_grid, z_grid, rcount=z_grid.shape[0], ccount=z_grid.shape[1],
                                               linewidth=0, antialiased=True, alpha=self.alpha, **color_kwargs)
            else:
                triangulation, z_values = self.triangulation()
                if self.kind == "wireframe":
                    artist = axes.plot_trisurf(triangulation, z_values, color=color_kwargs["color"],
                                               edgecolor=color_kwargs["color"], linewidth=self.line_width,
                                               alpha=self.alpha, shade=False)
                    artist.set_facecolor((1, 1, 1, 0))
                    artist = None
                else:
                    artist = axes.plot_trisurf(triangulation, z_values, linewidth=0, antialiased=True,
                                               alpha=self.alpha, **color_kwargs)
        if color_by_z and self.show_colorbar:
            # The z axis already has the label
            self.add_colorbar(axes, shrink=0.6, pad=0.12, label=None)


class _LevelFormatter:
    """Callable (picklable) that writes the value of a contour level with a format string of the style "{:.2f}" or
    "%.2f"."""

    def __init__(self, format_string: str) -> None:
        self.format_string = format_string

    def __call__(self, value: float) -> str:
        return self.format_string % value if "%" in self.format_string else self.format_string.format(value)


class ContourData(PlottableDataXYZ):
    """Contour lines (iso-lines, with their value written on them) or filled contours of a numeric z over (x, y), in
    2D axes: e.g. an efficiency profile that depends on two variables. Gridded and scattered samples work (they are
    triangulated).
    """
    alpha = 1

    def __init__(self, x_values: _Values, y_values: _Values, z_values: _Values, levels: int | Iterable[float] = 8,
                 filled: bool = False, label_levels: bool = True, label_format: str = "{:g}", line_width: float = 1.0,
                 show_points: bool = False, line_style: LineStyleType = "solid", **kwargs) -> None:
        """
        :param levels: a number of levels (rounded to "nice" values), or the list of the z values of the levels
        :param filled: if True, the regions between levels are filled with the colors of the colormap, and a
          color bar is drawn; if False, only the lines are drawn, with the color of the element
        :param label_levels: if True, the value of each level is written on its lines
        :param label_format: format of those labels, e.g. "{:g}", "{:.2f}" or "%.2f"
        :param line_width: width of the contour lines
        :param show_points: if True, the positions of the samples are marked with small dots
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values, y_values, z_values, **kwargs)
        self.levels = levels
        self.filled = filled
        self.label_levels = label_levels
        self.label_format = label_format
        self.line_width = line_width
        self.line_style = line_style
        self.show_points = show_points

    @property
    def needs_own_panel(self) -> bool:
        return bool(self.filled)

    def level_values(self) -> list[float]:
        """The z value of each level, as a list."""
        # pylint: disable=import-outside-toplevel
        if not isinstance(self.levels, (int, np.integer)):
            return [float(level) for level in self.levels]
        import matplotlib.ticker
        low, high = self.z_range()
        return [float(v) for v in matplotlib.ticker.MaxNLocator(self.levels + 1).tick_values(low, high)]

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        triangulation, z_values = self.triangulation()
        levels = self.level_values()
        with np.errstate(all="ignore"), warnings.catch_warnings():
            # "No contour levels were found within the data range" is a UserWarning, which enb turns into an error
            warnings.simplefilter("ignore")
            if self.filled:
                filled = axes.tricontourf(
                    triangulation, z_values, levels=levels, cmap=self.colormap(),
                    norm=self.norm() if (self.vmin is not None or self.vmax is not None) else None,
                    alpha=self.alpha if self.alpha < 1 else None, extend="both")
                lines = axes.tricontour(triangulation, z_values, levels=levels, colors="black",
                                        linewidths=self.line_width * 0.5, alpha=0.6)
                if self.show_colorbar:
                    self.add_colorbar(axes, filled)
            else:
                lines = axes.tricontour(triangulation, z_values, levels=levels,
                                        colors=[self.color if self.color is not None else "C0"],
                                        linewidths=self.line_width, linestyles=self.line_style, alpha=1,
                                        negative_linestyles=self.line_style)
            if self.label_levels and len(lines.allsegs) and any(len(segs) for segs in lines.allsegs):
                labels = axes.clabel(lines, inline=True, fontsize=7, fmt=_LevelFormatter(self.label_format))
                if self.filled:
                    # Readable over any color of the fill
                    import matplotlib.patheffects  # pylint: disable=import-outside-toplevel
                    for label in labels:
                        label.set_path_effects([matplotlib.patheffects.withStroke(linewidth=2, foreground="white")])
        if self.show_points:
            x_values, y_values, _ = self.averaged_points()
            axes.plot(x_values, y_values, linestyle="none", marker=".", markersize=3, color="black", alpha=0.35,
                      zorder=3)
        self.render_axis_labels(axes=axes)


def get_available_styles() -> list[str]:
    """Get a list of all styles available for plotting. It includes installed
    matplotlib styles plus custom styles
    """
    return sorted(
        itertools.chain(get_matlab_styles(), get_local_styles(), ["default"]))


def get_matlab_styles() -> list[str]:
    """Return the list of installed matlab styles.
    """
    return sorted(
        [str(s) for s in matplotlib.style.available if s[0] != "_"] + ["xkcd"])


def get_local_styles() -> list[str]:
    """Get the list of basenames of all styles in the enb/config/mpl_styles
    folder.
    """
    return sorted(os.path.basename(p)
                  for p in glob.glob(
        os.path.join(enb.enb_installation_dir, "config", "mpl_styles", "*"))
                  if os.path.isfile(p) and os.path.basename(p) != "README.md")


# ---------------------------------------------------------------------------------------------------------------
# Splits: more axes on the sides of a plot, each with its own range (and scale) along one axis

#: The sides of a plot where an AxisSplit can be placed
SPLIT_SIDES = ("north", "east", "south", "west")

#: Per side: name of the limit of the main axes that the split replaces, which limit of the split touches the main
#: axes (inner) and which one is the far end (outer), whether the split is on the high values of its axis, and the
#: index of the end of the data in the tuple that `_get_global_extrema` returns
_SPLIT_SIDE_LIMITS = {
    "north": ("y_max", "min", "max", True, 2),
    "south": ("y_min", "max", "min", False, 3),
    "east": ("x_max", "min", "max", True, 0),
    "west": ("x_min", "max", "min", False, 1)}


@dataclasses.dataclass
class AxisSplit:
    """An additional axes attached to one side of a plot, that shows the same data with its own range (and scale)
    along one axis, e.g. to see the tail of a distribution without squeezing the rest of it. It is given in the
    `splits` option of the plots, as a dictionary with the side as key::

        enb.Histogram("size", combine_groups=True, group_by="codec",
                      splits={"east": enb.analysis.AxisSplit(min=1000, scale="log")})

    The sides and the axis that each one changes (the other one is shared with the main axes):

    - "north" (above the plot) and "south" (below it) have their own y range; the x axis is the one of the main axes.
    - "east" (right of the plot) and "west" (left of it) have their own x range; the y axis is the one of the main axes.

    The sides can be combined (a corner stays empty). Every axes is a whole box, with a gap between boxes. `min` and `max` are the limits of the split along its axis, in
    data units, as in `y_min` and `y_max` (`x_min` and `x_max` for east and west). The limit where the split meets the
    main axes is its inner limit (`min` of north and east, `max` of south and west) and the other one is its outer
    limit. The inner limit is also where the main axes ends, unless you give the main limit yourself
    (`y_max` for north, `y_min` for south, `x_max` for east, `x_min` for west): the data are shown once, without a hole
    nor an overlap. A main limit that leaves a hole is accepted (that range is not shown); one that overlaps with the
    split is an error. The outer limit is, if not given, the one that the plot would have without the split (the end of
    the data).

    The legend, title and global axis labels are drawn once, for the whole figure. Only the axes at the outer end of
    the shared axis (the bottom one for x, the leftmost for y) writes its tick labels.

    :param min: lower limit of the free axis of this split (None: see above).
    :param max: upper limit of the free axis of this split (None: see above).
    :param scale: "linear" or "log" for the free axis of this split; None keeps the scale of the main axes.
    :param size: height of a north or south split, or width of an east or west one, relative to the main axes.
    :param gap: space between this split and the main axes, relative to the main axes (0 for none).
    :param break_marks: if True (default), two small slashes in the middle of the gap between this split and the main
      axes mark the break. Every axes is a whole box in any case. Without a gap (`gap=0`) there are no marks.
    :param ticks: positions of the ticks of the free axis of this split (None: automatic).
    :param tick_labels: labels of those ticks (None: their values).
    :param label: label of the free axis of this split (None: no label).
    """
    min: float | None = None
    max: float | None = None
    scale: str | None = None
    size: float = 0.33
    gap: float = 0.05
    break_marks: bool = True
    ticks: Sequence | None = None
    tick_labels: Sequence | None = None
    label: str | None = None
    # Set by prepare_splits: whether the user gave the limit of the main axes on this side (None: not known)
    _main_limit_given: bool | None = dataclasses.field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("min", "max"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isinstance(value, numbers.Real)
                                      or not math.isfinite(value)):
                raise ValueError(f"AxisSplit: {name} must be a finite number or None, not {value!r}.")
        if self.min is not None and self.max is not None and self.min >= self.max:
            raise ValueError(f"AxisSplit: min={self.min} must be smaller than max={self.max}.")
        if self.scale not in (None, "linear", "log"):
            raise ValueError(f'AxisSplit: scale must be None, "linear" or "log", not {self.scale!r}.')
        for name in ("size", "gap"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, numbers.Real) or not math.isfinite(value):
                raise ValueError(f"AxisSplit: {name} must be a number, not {value!r}.")
        if self.size <= 0:
            raise ValueError(f"AxisSplit: size must be positive, not {self.size}.")
        if self.gap < 0:
            raise ValueError(f"AxisSplit: gap cannot be negative, not {self.gap}.")
        if self.tick_labels is not None and (self.ticks is None or len(self.tick_labels) != len(self.ticks)):
            raise ValueError("AxisSplit: tick_labels needs ticks, with the same number of values.")


def prepare_splits(splits: Mapping[str, AxisSplit | Mapping[str, Any] | None] | None,
                   main_limits: Mapping[str, float | None] | None = None) -> dict[str, AxisSplit] | None:
    """Check the `splits` option of a plot and return it as a new dictionary side -> AxisSplit, ordered as
    `SPLIT_SIDES` (None if there is no split). The values may be AxisSplit instances or dictionaries with their
    arguments; a side whose value is None is left out. Raises ValueError or TypeError for anything else.

    :param main_limits: if not None, the options of the plot that give the limits of the main axes (x_min, x_max,
      y_min and y_max, None when not given), to remember which ones the user gave: a limit that the analyzers
      choose is replaced by the inner limit of the split, a given one is kept. Splits already prepared keep what they
      knew.
    """
    if splits is None:
        return None
    if not isinstance(splits, collections.abc.Mapping):
        raise TypeError("splits must be a dict with the sides as keys, e.g. "
                        '{"north": enb.analysis.AxisSplit(min=100)}, '
                        f"not {type(splits).__name__}.")
    prepared = {}
    for side, split in splits.items():
        if side not in SPLIT_SIDES:
            close = difflib.get_close_matches(str(side), SPLIT_SIDES, n=1)
            raise ValueError(f"Invalid side {side!r} in splits: it must be one of "
                             f"{', '.join(map(repr, SPLIT_SIDES))}." + (f" Did you mean {close[0]!r}?" if close else ""))
        if split is None:
            continue
        if isinstance(split, collections.abc.Mapping):
            split = AxisSplit(**split)
        elif not isinstance(split, AxisSplit):
            raise TypeError(f"The split of side {side!r} must be an enb.analysis.AxisSplit, not "
                            f"{type(split).__name__}.")
        split = copy.copy(split)
        if main_limits is not None and split._main_limit_given is None:  # pylint: disable=protected-access
            split._main_limit_given = main_limits.get(_SPLIT_SIDE_LIMITS[side][0]) is not None  # pylint: disable=protected-access
        prepared[side] = split
    return {side: prepared[side] for side in SPLIT_SIDES if side in prepared} or None


def _check_splits_allowed(splits: Mapping[str, AxisSplit], combine_groups: bool, pds_by_group_name: _PdsByGroup,
                          where: str) -> None:
    """Private to the renderers. Raise ValueError if the figure cannot have splits (yet). A figure of a single group
    is one axes, whatever combine_groups is."""
    sides = ", ".join(splits)
    if _has_xyz_data(pds_by_group_name):
        raise ValueError(f"splits ({sides}) are not supported on plots of surfaces and contours (3D data) {where}.")
    for plds in pds_by_group_name.values():
        for pld in plds:
            if isinstance(pld, (MatrixData, TableData)):
                raise ValueError(f"splits ({sides}) are not supported on plots of matrices, colormaps and tables "
                                 f"({type(pld).__name__}) {where}.")
    if not combine_groups and len(pds_by_group_name) > 1:
        raise ValueError(f"splits ({sides}) are not supported yet when each group has its own subplot "
                         f"(combine_groups=False) {where}: use combine_groups=True to draw all the groups in the "
                         f"same axes.")


def _data_extrema(pds_by_group_name: _PdsByGroup) -> tuple[float | None, float | None, float | None, float | None]:
    """Private to render_plds_by_group. The (x_max, x_min, y_max, y_min) of the finite points of all the elements that
    have them, in the coordinates of the plot (None where there are none)."""
    points = [_data_points(pld) for plds in pds_by_group_name.values() for pld in plds
              if isinstance(pld, PlottableData2D)]
    found = []
    for axis in (0, 1):
        values = np.concatenate([point[axis] for point in points]) if points else np.array([])
        found.append((float(values.max()), float(values.min())) if len(values) else (None, None))
    return found[0][0], found[0][1], found[1][0], found[1][1]


def _smallest_positive(pds_by_group_name: _PdsByGroup, along_x: bool) -> float | None:
    """Private to render_plds_by_group. The smallest positive value of the x (or y) coordinate of the points of all the
    elements that have them, or None if there is none."""
    values = [_data_points(pld)[0 if along_x else 1] for plds in pds_by_group_name.values() for pld in plds
              if isinstance(pld, PlottableData2D)]
    values = np.concatenate(values) if values else np.array([])
    values = values[values > 0]
    return float(values.min()) if len(values) else None


def _resolve_splits(splits: Mapping[str, AxisSplit], limits: Mapping[str, float | None],
                    pds_by_group_name: _PdsByGroup, main_is_log: bool, min_bound: float,
                    ) -> tuple[dict[str, float | None], dict[str, tuple[float, float]]]:
    """Private to render_plds_by_group.
    Find the limits of the main axes and of each split. `limits` has the x_min, x_max, y_min and y_max of the plot.
    `main_is_log` tells if the y axis of the main axes is logarithmic (and `min_bound` is the smallest value that
    it shows). Return the limits of the main axes (the same keys) and, for each side, the (low, high) limits of the free
    axis of its split. Raises ValueError for limits that contradict each other (see :class:`AxisSplit`).
    """
    main = dict(limits)
    found = {}
    extrema = None
    for side, split in splits.items():
        name, inner_name, outer_name, upper, index = _SPLIT_SIDE_LIMITS[side]
        value = limits[name]
        given = split._main_limit_given if split._main_limit_given is not None else value is not None  # pylint: disable=protected-access
        given = given and value is not None
        inner = getattr(split, inner_name)
        if inner is None:
            if not given:
                raise ValueError(f"The {side} split needs {inner_name}= (where it starts): the main axes ends there "
                                 f"unless you give {name}.")
            inner = value
        elif given and (value > inner if upper else value < inner):
            raise ValueError(f"The {side} split overlaps the main axes: {name}={value} is beyond the {inner_name}="
                             f"{inner} of the split. Give {name} {'<=' if upper else '>='} {inner}, or remove it "
                             f"(it is then {inner}).")
        main[name] = value if given else inner
        outer = getattr(split, outer_name)
        log = split.scale == "log" or (split.scale is None and main_is_log and side in ("north", "south"))
        if outer is None:
            if value is not None and not given:
                outer = value
            else:
                extrema = extrema or _data_extrema(pds_by_group_name)
                outer = extrema[index]
                if outer is None:
                    raise ValueError(f"The {side} split cannot find where it ends: give {outer_name}=.")
                outer = outer + (0.05 if upper else -0.05) * abs(outer - inner)
            if log and outer <= 0 and not upper:
                # The smallest value that a logarithmic axis can show
                outer = _smallest_positive(pds_by_group_name, index == 1) or min_bound
        if log and min(inner, outer) <= 0:
            raise ValueError(f"The {side} split has a logarithmic scale and goes from {inner} to {outer}: its limits "
                             f"must be positive.")
        if (outer <= inner) if upper else (outer >= inner):
            raise ValueError(f"The {side} split is empty: it goes from {inner} to {outer}"
                             f"{'' if getattr(split, outer_name) is not None else ' (the end of the data)'}. "
                             f"Give {outer_name} {'>' if upper else '<'} {inner}.")
        found[side] = (min(inner, outer), max(inner, outer))
    for low, high in (("x_min", "x_max"), ("y_min", "y_max")):
        if main[low] is not None and main[high] is not None and main[low] >= main[high]:
            raise ValueError(f"The main axes of a plot with splits would go from {low}={main[low]} to "
                             f"{high}={main[high]}: the splits leave no room for it.")
    return main, found


def _split_extras(extra_plds: Iterable[Element]) -> tuple[list[Element], list[Element], list[Element]]:
    """Private to the renderers of plots with splits. Classify the extra elements by where they are drawn:
    (those drawn in every axes, those drawn where their position is (Text, Arrow), those of the main axes only)."""
    everywhere, positioned, main_only = [], [], []
    for element in extra_plds:
        if isinstance(element, (Text, Arrow)):
            positioned.append(element)
        elif isinstance(element, (Callout, Gap)):
            main_only.append(element)
        else:
            everywhere.append(element)
    return everywhere, positioned, main_only


def _render_without_legend(element: Element, axes: Axes) -> None:
    """Private to the renderers of plots with splits. Draw an element in the axes of a split, where no legend is made
    (the legend of the figure is made once, from the main axes)."""
    own = element.__dict__.get("legend_column_count")
    element.legend_column_count = 0
    try:
        element.render(axes=axes)
    finally:
        if own is None:
            del element.legend_column_count
        else:
            element.legend_column_count = own


def _contains(axes: Axes, x: float, y: float) -> bool:
    """True if the point (x, y), in data coordinates, is inside the limits of the axes."""
    (x_low, x_high), (y_low, y_high) = sorted(axes.get_xlim()), sorted(axes.get_ylim())
    return x_low <= x <= x_high and y_low <= y <= y_high


class _HideTicks(matplotlib.ticker.Formatter):
    """Formatter of an axis that writes no label for the ticks at some values, and what the given formatter writes for
    the others. The plots with splits use it for the labels that would be written twice or over another one."""

    def __init__(self, formatter: matplotlib.ticker.Formatter, values: Iterable[float] = ()) -> None:
        self.formatter, self.values = formatter, list(values)

    @classmethod
    def of(cls, axis: matplotlib.axis.Axis) -> _HideTicks:
        """The formatter of the axis, which is made to be one of this class if it is not."""
        if not isinstance(axis.get_major_formatter(), cls):
            axis.set_major_formatter(cls(axis.get_major_formatter()))
        return axis.get_major_formatter()

    def set_axis(self, axis: matplotlib.axis.Axis) -> None:
        super().set_axis(axis)
        self.formatter.set_axis(axis)

    def set_locs(self, locs: Sequence[float]) -> None:
        super().set_locs(locs)
        self.formatter.set_locs(locs)

    def __call__(self, x: float, pos: int | None = None) -> str:
        if any(math.isclose(x, value, rel_tol=1e-9, abs_tol=1e-12) for value in self.values):
            return ""
        return self.formatter(x, pos)

    def get_offset(self) -> str:
        return self.formatter.get_offset()


def _hide_overlapping_tick_labels(figure: Figure, main: Axes, split_axes: Mapping[str, Axes]) -> None:
    """Private to render_plds_by_group.
    Hide the tick labels (of the axes that are drawn) that overlap another one: the end of the main axes and the start
    of a split along the same axis, or the labels of a split at the side and those of one above or below, in the
    corner, and those that reach the box of another axes. Of two labels that overlap, the one that is hidden is that
    of the axes with less priority (the main axes first, then north and south, then east and west), except that the
    last label that an axis shows is never hidden in favor of one of an axis that has more of them."""
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    ordered = [main, *(split_axes[side] for side in ("north", "south", "east", "west") if side in split_axes)]
    labels = []   # [priority, axis, location, box with some margin, visible, box]
    for priority, axes in enumerate(ordered):
        for axis in (axes.xaxis, axes.yaxis):
            for tick in axis._update_ticks():  # pylint: disable=protected-access
                if tick.label1.get_visible() and tick.label1.get_text():
                    box = tick.label1.get_window_extent(renderer)
                    labels.append([priority, axis, tick.get_loc(), box.expanded(1.6, 1.3), True, box])

    # A label that reaches the box of another axes (e.g. the x label of an east split that is under the south one's
    # corner) is hidden, whatever its priority
    windows = [(axes, axes.get_window_extent(renderer)) for axes in ordered]
    for label in labels:
        if any(label[1].axes is not axes and label[5].overlaps(window) for axes, window in windows):
            label[4] = False
            _HideTicks.of(label[1]).values.append(label[2])

    def shown(label: list) -> int:
        return sum(other[4] for other in labels if other[1] is label[1])

    changed = True
    while changed:
        changed = False
        for i, first in enumerate(labels):
            for second in labels[i + 1:]:
                if not (first[4] and second[4]):
                    continue
                same_axis = first[1] is second[1]
                if same_axis:   # the labels of one axis only need a little space between them
                    if not first[5].expanded(1.3, 1).overlaps(second[5].expanded(1.3, 1)):
                        continue
                elif not first[3].overlaps(second[3]):
                    continue
                if same_axis:
                    victim = second
                elif shown(first) == 1 and shown(second) > 1:
                    victim = second
                elif shown(second) == 1 and shown(first) > 1:
                    victim = first
                else:
                    victim = second if second[0] >= first[0] else first
                victim[4] = False
                _HideTicks.of(victim[1]).values.append(victim[2])
                changed = True


def _draw_break_marks(main: Axes, axes: Axes, side: str) -> None:
    """Private to the renderers of plots with splits.
    Mark the break between the main axes and the split on its `side`: two small parallel slashes in the middle of the
    gap between the two boxes. They are made of figure artists whose size is in points, the same for all the gaps, and
    never larger than the gap (without a gap, there is no mark). Because they are in the middle of the gap, they cannot
    reach the corners, the boxes nor the tick labels, whatever the sides that have a split."""
    figure = main.figure
    width, height = figure.get_size_inches()
    first, second = main.get_position(), axes.get_position()
    # The gap, in points, and its center in figure coordinates
    if side in ("north", "south"):
        low, high = (first.y1, second.y0) if side == "north" else (second.y1, first.y0)
        gap = (high - low) * height * 72
        center = ((first.x0 + first.x1) / 2, (low + high) / 2)
    else:
        low, high = (first.x1, second.x0) if side == "east" else (second.x1, first.x0)
        gap = (high - low) * width * 72
        center = ((low + high) / 2, (first.y0 + first.y1) / 2)
    length = min(6.0, 0.8 * gap) if gap > 1 else 0
    if length <= 0:
        return
    # Each slash goes across the gap (`length`) and leans along it (`lean`); the two are `separation` apart
    lean, separation = 0.6 * length, 0.9 * length
    for shift in (-separation / 2, separation / 2):
        if side in ("north", "south"):
            offsets = [(shift - lean / 2, -length / 2), (shift + lean / 2, length / 2)]
        else:
            offsets = [(-length / 2, shift - lean / 2), (length / 2, shift + lean / 2)]
        figure.add_artist(matplotlib.lines.Line2D(
            [center[0] + dx / 72 / width for dx, _ in offsets], [center[1] + dy / 72 / height for _, dy in offsets],
            transform=figure.transFigure, color=matplotlib.rcParams["axes.edgecolor"],
            linewidth=matplotlib.rcParams["axes.linewidth"], solid_capstyle="butt", zorder=10))


def _finish_splits(main: Axes, split_axes: Mapping[str, Axes], splits: Mapping[str, AxisSplit],
                   main_limits: Mapping[str, float | None], split_limits: Mapping[str, tuple[float, float]],
                   tick_direction: str, show_grid: bool, show_subgrid: bool, grid_alpha: float,
                   subgrid_alpha: float) -> None:
    """Private to render_plds_by_group.
    Set up the axes of the splits once the main axes is complete: limits and scale of the free axis, ticks and grid,
    the tick labels of the shared axes (only the outermost axes writes them) and the break marks."""
    # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
    # The main axes ends exactly where the splits start (the margins that were added to its limits are removed there)
    for name in ("x_min", "x_max"):
        if any(_SPLIT_SIDE_LIMITS[side][0] == name for side in splits) and main_limits[name] is not None:
            main.set_xlim(**{"left" if name == "x_min" else "right": main_limits[name]})
    for name in ("y_min", "y_max"):
        if any(_SPLIT_SIDE_LIMITS[side][0] == name for side in splits) and main_limits[name] is not None:
            main.set_ylim(**{"bottom" if name == "y_min" else "top": main_limits[name]})

    for side, axes in split_axes.items():
        split = splits[side]
        vertical = side in ("north", "south")   # the free axis is y
        free_axis, shared_axis = (axes.yaxis, axes.xaxis) if vertical else (axes.xaxis, axes.yaxis)
        main_free = main.yaxis if vertical else main.xaxis
        main_scale = main_free.get_scale()
        scale = split.scale or main_scale
        base = main_free.get_transform().base if main_scale == "log" and hasattr(main_free.get_transform(), "base") \
            else 10
        low, high = split_limits[side]
        set_scale = axes.set_yscale if vertical else axes.set_xscale
        set_limits = axes.set_ylim if vertical else axes.set_xlim
        if scale == "log":
            set_scale("log", base=base)
            free_axis.set_major_locator(matplotlib.ticker.LogLocator(base=base, numticks="auto"))
            axes.grid(True, "major", axis="y" if vertical else "x", alpha=0.2)
        else:
            set_scale("linear")
            free_axis.set_major_locator(matplotlib.ticker.MaxNLocator(nbins="auto", integer=False))
            free_axis.set_minor_locator(matplotlib.ticker.AutoMinorLocator())
        set_limits(low, high)
        if split.ticks is not None:
            (axes.set_yticks if vertical else axes.set_xticks)(list(split.ticks), split.tick_labels)
        if split.label is not None:
            (axes.set_ylabel if vertical else axes.set_xlabel)(split.label)
        axes.tick_params(which="both", direction=tick_direction)
        if show_grid:
            axes.grid(which="major", axis="both", alpha=grid_alpha)
        if show_subgrid:
            axes.grid(which="minor", axis="y" if vertical else "x", alpha=subgrid_alpha)
            if not isinstance(shared_axis.get_minor_locator(), matplotlib.ticker.NullLocator):
                axes.grid(which="minor", axis="x" if vertical else "y", alpha=subgrid_alpha)

        # The tick at the inner limit is labeled by the main axes (if it has one there) and not by the split
        inner = low if side in ("north", "east") else high
        if split.ticks is None and any(math.isclose(tick, inner, rel_tol=1e-9, abs_tol=1e-12)
                                       for tick in main_free.get_majorticklocs()):
            _HideTicks.of(free_axis).values.append(inner)
        if split.break_marks:
            _draw_break_marks(main, axes, side)

    # Tick labels of the shared axes: only the bottom axes of the stack for x, and the leftmost for y
    stack_x = [split_axes[side] for side in ("north",) if side in split_axes] + [main] \
        + [split_axes[side] for side in ("south",) if side in split_axes]
    stack_y = [split_axes[side] for side in ("west",) if side in split_axes] + [main] \
        + [split_axes[side] for side in ("east",) if side in split_axes]
    for axes in stack_x[:-1]:
        axes.tick_params(axis="x", which="both", labelbottom=False)
    for axes in stack_y[1:]:
        axes.tick_params(axis="y", which="both", labelleft=False)
    _hide_overlapping_tick_labels(main.figure, main, split_axes)


def _make_split_axes(splits: Mapping[str, AxisSplit], split_axes: dict[str, Axes],
                     figure_size: tuple[float, float]) -> Axes:
    """Private to render_plds_by_group.
    Make a figure with the main axes in the middle and the axes of the splits around it, in a grid whose rows (columns)
    are proportional to the sizes (and gaps) of the splits. Put the axes of the splits in `split_axes`, whose x
    (north and south) or y (east and west) axis is that of the main axes. Return the main axes."""
    figure = plt.figure(figsize=figure_size)

    def stack(first_side: str, last_side: str) -> list[tuple[str, float]]:
        """(name, relative size) of the rows (columns) from top to bottom (left to right): the split on the first
        side, a gap, the main axes, a gap and the split on the last side."""
        entries = []
        if first_side in splits:
            entries += [(first_side, splits[first_side].size), ("gap", splits[first_side].gap)]
        entries.append(("main", 1.0))
        if last_side in splits:
            entries += [("gap", splits[last_side].gap), (last_side, splits[last_side].size)]
        return [(name, size) for name, size in entries if name != "gap" or size > 0]

    rows, columns = stack("north", "south"), stack("west", "east")
    grid = figure.add_gridspec(len(rows), len(columns), height_ratios=[size for _, size in rows],
                               width_ratios=[size for _, size in columns], hspace=0, wspace=0)
    row, column = [name for name, _ in rows].index("main"), [name for name, _ in columns].index("main")
    main = figure.add_subplot(grid[row, column])
    for side in SPLIT_SIDES:
        if side not in splits:
            continue
        if side in ("north", "south"):
            split_axes[side] = figure.add_subplot(grid[[name for name, _ in rows].index(side), column], sharex=main)
        else:
            split_axes[side] = figure.add_subplot(grid[row, [name for name, _ in columns].index(side)], sharey=main)
    return main


def _draw_in_split(axes: Axes, groupname_axis_tuples: list[tuple[str, Axes]], pds_by_group_name: _PdsByGroup,
                   everywhere: Iterable[Element], output_plot_path: str) -> None:
    """Private to render_plds_by_group.
    Draw in the axes of a split the same elements as in the main axes (colors and styles are already set by then), and
    the extra elements that are drawn in all axes. The legend is made once, from the main axes."""
    for group_name, _ in groupname_axis_tuples:
        for pld in pds_by_group_name[group_name]:
            try:
                _render_without_legend(pld, axes)
            except Exception as ex:
                raise Exception(f"Error rendering {pld} -- {group_name} -- {output_plot_path} (in a split):\n"
                                f"{repr(ex)}") from ex
    for element in everywhere:
        _render_without_legend(element, axes)


def _draw_positioned_extras(positioned: Iterable[Element], axes_list: Sequence[Axes]) -> None:
    """Private to render_plds_by_group.
    Draw the elements that mark a position (:class:`Text` and :class:`Arrow`) in the axes whose limits contain it. If
    there is none (the position is outside all of them), they are drawn in the first one, the main axes."""
    for element in positioned:
        target = axes_list[0]
        if not (isinstance(element, Text) and element.coordinates == "axes"):
            point = (element.x, element.y) if isinstance(element, Text) else element.start
            try:
                target = next((axes for axes in axes_list if _contains(axes, *point)), target)
            except TypeError:  # not numbers: the main axes
                pass
        element.render(axes=target)


def _place_global_labels(global_x_label: str | None, global_y_label: str | None, main: Axes,
                         split_axes: Mapping[str, Axes], groupname_axis_tuples: list[tuple[str, Axes]]) -> None:
    """Private to render_plds_by_group.
    Write the global labels of a plot with splits: the y label at the left of all the axes, centered on them, and the x
    label under the bottom one (centered on all the axes, if there are splits at the sides)."""
    bottom = split_axes.get("south", main)
    stack = [(None, axes) for axes in (main, *split_axes.values()) if axes is not bottom] + [(None, bottom)]
    at_sides = "east" in split_axes or "west" in split_axes
    label_axes = _update_axis_labels(None if at_sides else global_x_label, global_y_label, stack)
    if label_axes is not None:
        _place_global_y_label(label_axes, stack)
    if at_sides and global_x_label:
        _place_global_x_label(global_x_label, bottom, [axes for _, axes in stack])


def _move_legend(source: Axes, target: Axes, legend_column_count: int | None) -> None:
    """Private to render_plds_by_group.
    Draw the legend of the `source` axes (made above it, as `legend_position="title"` asks) above the `target` axes
    instead, with the same entries and look."""
    if source.get_legend() is None:
        return
    handles, labels = source.get_legend_handles_labels()
    source.get_legend().remove()
    legend = target.legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 1),
                           ncol=legend_column_count or 1, edgecolor=(0, 0, 0, 0.2))
    legend.get_frame().set_alpha(None)
    legend.get_frame().set_facecolor((1, 1, 1, 0))


def _place_global_x_label(label: str, bottom_axes: Axes, stack: Sequence[Axes]) -> None:
    """Private to render_plds_by_group.
    Write the global x label of a plot with east or west splits centered under all its axes (not just the main
    one), `axes.labelpad` points below the lowest tick label."""
    figure = bottom_axes.figure
    bottom_axes.set_xlabel(label)
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    windows = [axes.get_window_extent(renderer) for axes in stack]
    bottoms = [text.get_window_extent(renderer).y0 for axes in stack for text in axes.xaxis.get_ticklabels()
            if text.get_visible() and text.get_text()]
    bottom = min(bottoms) if bottoms else min(window.y0 for window in windows)
    own = bottom_axes.get_window_extent(renderer)
    center = (min(window.x0 for window in windows) + max(window.x1 for window in windows)) / 2
    pad = matplotlib.rcParams["axes.labelpad"] * figure.dpi / 72
    bottom_axes.xaxis.set_label_coords((center - own.x0) / own.width, (bottom - pad - own.y0) / own.height)


# ---------------------------------------------------------------------------------------------------------------
# Rendering of figures from groups of Element instances

matplotlib.use("Agg")

marker_cycle = CircularList(
    ["o", "X", "s", "*", "p", "P", "d", "H", "d", "<", ">", "+"])
color_cycle = CircularList([f"C{i}" for i in [0, 1, 2, 3, 6, 7, 9, 8, 5, 10]])
pattern_cycle = CircularList(["//", "\\\\", "OO", "**"])
#: Line styles given to the groups, in order, when vary_line_styles is True (lines told apart in grayscale prints)
line_style_cycle = CircularList(["-", "--", ":", "-.", (0, (5, 1, 1, 1, 1, 1)), (0, (8, 2)), (0, (1, 3)),
                                 (0, (4, 1, 1, 1, 1, 1, 1, 1))])
#: Marker values that mean "no marker": the marker cycle of combined groups does not replace them
NO_MARKER_NAMES = ("None", "", " ")


#: Rendering options that no longer exist, with the reason. Old code that sets them keeps working: they are ignored.
REMOVED_OPTIONS = {
    "global_y_label_margin": "the global y label is always placed just left of the widest tick label"}
_warned_removed_options = set()


def ignore_removed_options(options_dict: dict[str, object], owner: str = "plot options") -> None:
    """Remove from options_dict (in place) the options listed in REMOVED_OPTIONS, warning once per option
    that they are ignored. Any other unknown option raises the TypeError that Python would raise.
    """
    for name in [k for k in options_dict if k in REMOVED_OPTIONS]:
        del options_dict[name]
        if name not in _warned_removed_options:
            _warned_removed_options.add(name)
            enb.logger.warn(f"The {name} option no longer exists and is ignored ({REMOVED_OPTIONS[name]}). "
                            f"You can remove it from your {owner}.")
    if options_dict:
        raise TypeError(f"Unknown rendering options: {sorted(options_dict)}")


def render_plds_by_group(pds_by_group_name: _PdsByGroup, output_plot_path: str, column_properties: ColumnProperties,
                         global_x_label: str | None, global_y_label: str | None,
                         # General figure configuration
                         combine_groups: bool = False, color_by_group_name: Mapping[str, ColorType] | None = None,
                         group_name_order: Sequence[str] | None = None,
                         fig_width: float | None = None, fig_height: float | None = None,
                         legend_column_count: int | None = None,
                         force_monochrome_group: bool = True,
                         vary_line_styles: bool = False,
                         # Axis configuration
                         show_grid: bool | None = None, show_subgrid: bool | None = None,
                         grid_alpha: float = 0.6, subgrid_alpha: float = 0.5,
                         semilog_y: bool | None = None, semilog_y_base: float = 10,
                         semilog_y_min_bound: float = 1e-10,
                         group_row_margin: float | None = None,
                         # Axis limits
                         x_min: float | None = None, x_max: float | None = None,
                         horizontal_margin: float | None = None, vertical_margin: float | None = None,
                         y_min: float | None = None, y_max: float | None = None,
                         # Optional axis labeling
                         y_labels_by_group_name: Mapping[str, str] | None = None,
                         # Ticks
                         tick_direction: str = "in",
                         x_tick_list: Sequence | None = None, x_tick_label_list: Sequence | None = None,
                         x_tick_label_angle: float | None = 0,
                         y_tick_list: Sequence | None = None, y_tick_label_list: Sequence | None = None,
                         x_discrete: bool | None = None, y_discrete: bool | None = None,
                         left_y_label: bool = False,
                         # Additional plottable data
                         extra_plds: Iterable[Element] = tuple(),
                         # A function called with each of the matplotlib axes (the subplots) once they are drawn
                         modify_axes: Callable[[Axes], object] | None = None,
                         # Groups defined by several columns (see below)
                         marker_by_group_name: Mapping[str, MarkerType] | None = None,
                         grouped_legend: Mapping[str, Any] | None = None,
                         row_clusters: Iterable[tuple[str, float]] | None = None,
                         # Axes attached to the sides of the plot, see AxisSplit
                         splits: Mapping[str, AxisSplit] | None = None,
                         # Plot title
                         plot_title: str | None = None, title_y: float | None = None,
                         # Legend
                         show_legend: bool = True,
                         legend_position: str | None = None,
                         # Matplotlib styles
                         style_list: Sequence[str] | None = ("default",),
                         # Output files. None keeps the historical behavior: the file at
                         # output_plot_path and, if it is a .pdf, a 300 dpi transparent PNG next to it.
                         output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                         deterministic_output: bool = False,
                         **removed_options) -> None:
    """Render lists of draw.Element instances indexed by group
    name. Each group is rendered in a row (subplot), with a shared X axis.
    Groups can also be combined into a single row (subplot), i.e., rending
    all plottable data into that single subplot.

    When applicable, None values are substituted by default values given
    enb.config.options (guaranteed to be updated thanks to the
    @enb.parallel.parallel decorator) and the current context.

    Mandatory parameters:

    :param pds_by_group_name: dictionary of lists of Element instances
    :param output_plot_path: path to the file to be created with the plot
    :param column_properties: ColumnProperties instance for the column being plotted
    :param global_x_label: x-axis label shared by all subplots (there can be
       just one subplot)
    :param global_y_label: y-axis label shared by all subplots (there can be
      just one subplot)

    General figure configuration. If None, most of these values are retrieved
    from the [enb.analysis.Analyzer] section of `*.ini` files.

    :param combine_groups: if False, each group is plotted in a different
      row. If True, all groups share the same subplot (and no group name is
      displayed).
    :param color_by_group_name: if not None, a dictionary of pyplot colors
      for the groups, indexed with the same keys as `pds_by_group_name`.
    :param group_name_order: if not None, it contains the order in which
      groups are displayed. If None, alphabetical, case-insensitive order is
      applied.
    :param fig_width: figure width. The larger the figure size, the smaller
      the text will look.
    :param fig_height: figure height. The larger the figure size, the smaller
      the text will look.
    :param legend_column_count: when the legend is shown, use this many columns.
    :param force_monochrome_group: if True, all plottable data with non-None
      color in each group is set to the same color, defined by color_cycle.
    :param vary_line_styles: if True and the groups are combined, the lines (LineData) and steps (StepData) of
      each group get their own line style from line_style_cycle (solid, dashed, dotted...), in addition to their
      color and marker, so that they can be told apart in grayscale prints. Styles given explicitly in the
      extra_kwargs of a plottable data (`linestyle`, `ls`) are kept.

    Axis configuration:

    :param show_grid: if True, or if None and options.show_grid, grid is
      displayed aligned with the major axes.
    :param show_subgrid: if True, or if None and options.show_subgrid, grid is
      displayed aligned with the minor axes.
    :param grid_alpha: transparency (between 0 and 1) of the main grid, if displayed.
    :param subgrid_alpha: transparency (between 0 and 1) of the subgrid, if displayed.
    :param semilog_y: if True, a logarithmic scale is used in the Y axis.
    :param semilog_y_base: if semilog_y is True, the logarithm base employed.
    :param semilog_y_min_bound: if semilog_y is True, make y_min the maximum
      of y_min and this value.
    :param group_row_margin: if provided, this margin is applied between rows
      of groups

    Axis limits:

    :param x_min: if not None, force plots to have this value as left end.
    :param x_max: if not None, force plots to have this value as right end.
    :param horizontal_margin: Horizontal margin to be added to the figures,
      expressed as a fraction of the horizontal dynamic range.
    :param vertical_margin: Vertical margin to be added to the figures,
      expressed as a fraction of the horizontal dynamic range.
    :param y_min: if not None, force plots to have this value as bottom end.
    :param y_max: if not None, force plots to have this value as top end.

    Optional axis labeling:

    :param y_labels_by_group_name: if not None, a dictionary of labels for
      the groups, indexed with the same keys as pds_by_group_name.
    :param tick_direction: direction of the ticks in the plot. Can be "in", "out" or "inout".
    :param x_tick_list: if not None, these ticks will be displayed in the x
      axis.
    :param x_tick_label_list: if not None, these labels will be displayed in
      the x axis. Only used when x_tick_list is not None.
    :param x_tick_label_angle: when label ticks are specified, they will be
      rotated to this angle
    :param y_tick_list: if not None, these ticks will be displayed in the y
      axis.
    :param y_tick_label_list: if not None, these labels will be displayed in
      the y axis. Only used when y_tick_list is not None.
    :param x_discrete: True if the x axis shows discrete values (text, true/false, names of groups or categories):
      it then has no minor ticks and no subgrid. False if it shows numbers: it then has the same minor ticks and
      subgrid with or without custom ticks and tick labels. If None, the axis is taken as discrete when its data are
      text or some of its tick labels is not a number. The x axis of a column with `hist_label_dict` is discrete.
    :param y_discrete: the same as x_discrete, for the y axis.
    :param left_y_label: if True, the group label is shown to the left
      instead of to the right

    Additional plottable data:

    :param modify_axes: if not None, a callable that is called with every matplotlib axes of the figure (one per
      group, or the only one if the groups are combined) after everything was drawn and just before saving it, so
      that it can add whatever matplotlib allows (annotations, lines, text). Its figure is `axes.figure`.
    :param extra_plds: an iterable of additional Element instances to
      be rendered in all subplots (see :class:`Arrow`, :class:`Text`, :class:`Callout`, :class:`Gap` and
      :class:`Custom`, among others).

    Groups defined by several columns (set by the analyzers when `group_by` has several columns):

    :param marker_by_group_name: if not None, a dictionary of markers for the groups of the combined subplot (instead
      of one marker of the marker cycle per group).
    :param grouped_legend: if not None, a dict that replaces the legend of the groups with one that shows two levels
      separately: `colors` (label -> color), optionally `markers` (label -> marker) and the legend titles
      `color_title` and `marker_title`; `color_style` "patch" draws the colors as patches (bars).
    :param row_clusters: if not None, a list of (text, y position) pairs: each text is drawn, rotated, to the left
      of the y tick labels and centered on the y position (the label of a cluster of rows).

    Splits:

    :param splits: if not None, a dictionary with the sides "north", "east", "south" and "west" as keys and
      :class:`AxisSplit` instances as values: each is one more axes on that side of the plot, with its own limits
      and scale along one axis (see :class:`AxisSplit`). The groups must be combined in one axes
      (`combine_groups=True`, or a single group), and the plot cannot be a 3D one, a colormap or a table. The legend
      and the title are drawn once, the title and a legend above the plot over the topmost axes. `modify_axes` is
      called with every axes of the figure, the main one first. Elements of `extra_plds` are drawn in every axes,
      except :class:`Text` and :class:`Arrow` (in the axes that contain their position, or in the main axes if none
      does) and :class:`Callout` and :class:`Gap` (main axes only).

    Global title:

    :param plot_title: title to be displayed.
    :param title_y: y position of the title, when displayed. An attempt is made to
      automatically situate it without overlapping with the axes or the legend.
    :param show_legend: if True, legends are added to the plot when one or more
      Element instances contain a label
    :param legend_position: position of the legend (if shown). It can be
      "title" to display it above the plot, or any matplotlib-recognized
      argument to the loc argument of legend().

    Matplotlib styles:

    :param style_list: list of valid style arguments recognized by
      `matplotlib.use`. Each element can be any of matplotlib's default styles
      or a path to a valid matplotlibrc. Styles are applied from left to right,
      overwriting definitions without warning. By default, matplotlib's
      "default" mode is applied.

    Output files:

    :param output_formats: if None, the figure is saved at output_plot_path and, when that is a PDF,
      also as a PNG. Otherwise, an iterable of extensions (e.g., ("pdf",) or ("pdf", "png", "svg")): one file
      with the stem of output_plot_path is saved for each of them.
    :param png_dpi: resolution of the PNG file, when one is saved.
    :param deterministic_output: if True, no creation date is written into the PDF, so that
      equal input produces byte-identical files.
    """
    # pylint: disable=too-many-arguments,too-many-locals
    ignore_removed_options(removed_options)
    with (enb.logger.debug_context(
            f"Rendering {len(pds_by_group_name)} plottable data groups "
            f"to {output_plot_path}",
            sep="...\n", msg_after=f"Done rendering into {output_plot_path}")):
        if len(pds_by_group_name) < 1:
            enb.logger.warn(
                "Warning: trying to render an empty pds_by_group_name dict. "
                f"output_plot_path={output_plot_path}, "
                f"column_properties={column_properties}. "
                f"No analysis is performed.")
            return

        # Render all gathered data with the selected configuration
        with plt.style.context([]):
            _apply_styles(style_list=style_list)
            show_grid, show_subgrid = _style_grid_defaults(style_list, show_grid, show_subgrid)

            main_limits = dict(x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)
            splits = prepare_splits(splits, main_limits)
            if splits:
                _check_splits_allowed(splits, combine_groups, pds_by_group_name, f"({output_plot_path})")

            if _has_xyz_data(pds_by_group_name):
                # Surfaces and contours: z over (x, y), in a figure of their own
                _render_xyz_figure(
                    pds_by_group_name, output_plot_path, global_x_label, global_y_label,
                    combine_groups=combine_groups, color_by_group_name=color_by_group_name,
                    group_name_order=group_name_order, fig_width=fig_width, fig_height=fig_height,
                    legend_column_count=legend_column_count, x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max,
                    horizontal_margin=horizontal_margin, vertical_margin=vertical_margin, show_grid=show_grid,
                    grid_alpha=grid_alpha, tick_direction=tick_direction, x_tick_list=x_tick_list,
                    x_tick_label_list=x_tick_label_list, y_tick_list=y_tick_list,
                    y_tick_label_list=y_tick_label_list, x_discrete=x_discrete, y_discrete=y_discrete,
                    extra_plds=extra_plds, modify_axes=modify_axes,
                    y_labels_by_group_name=y_labels_by_group_name, plot_title=plot_title, title_y=title_y,
                    show_legend=show_legend, legend_position=legend_position, output_formats=output_formats,
                    png_dpi=png_dpi, deterministic_output=deterministic_output)
                return

            split_limits = {}
            if splits:
                # A single group is always one axes, and the splits need the elements of the group in it
                combine_groups = True
                main_limits, split_limits = _resolve_splits(
                    splits, main_limits, pds_by_group_name, min_bound=semilog_y_min_bound,
                    main_is_log=bool(semilog_y or (column_properties is not None and column_properties.semilog_y)))
                x_min, x_max, y_min, y_max = (main_limits[name] for name in ("x_min", "x_max", "y_min", "y_max"))

            column_count = _update_legend_count(
                legend_column_count=legend_column_count,
                pds_by_group_name=pds_by_group_name)

            sorted_group_names = _get_sorted_group_names(
                group_name_order=group_name_order,
                pds_by_group_name=pds_by_group_name)

            split_axes = {}
            groupname_axis_tuples = _get_groupname_axis_tuples(
                combine_groups=combine_groups,
                fig_height=fig_height,
                fig_width=fig_width,
                sorted_group_names=sorted_group_names,
                splits=splits, split_axes=split_axes)

            _combine_groups(
                combine_groups=combine_groups,
                vary_line_styles=vary_line_styles,
                legend_position=legend_position,
                pds_by_group_name=pds_by_group_name,
                show_legend=show_legend and grouped_legend is None,
                sorted_group_names=[t[0] for t in groupname_axis_tuples],
                y_labels_by_group_name=y_labels_by_group_name,
                marker_by_group_name=marker_by_group_name)

            extra_plds = list(extra_plds)
            if splits:
                # Text and Arrow wait for the limits, to be drawn where their position is
                everywhere, positioned, _ = _split_extras(extra_plds)
                main_extra_plds = [element for element in extra_plds if element not in positioned]
            else:
                main_extra_plds = extra_plds
            _render_plottable_data(
                color_by_group_name=color_by_group_name,
                combine_groups=combine_groups,
                extra_plds=main_extra_plds,
                force_monochrome_group=force_monochrome_group,
                groupname_axis_tuples=groupname_axis_tuples,
                output_plot_path=output_plot_path,
                pds_by_group_name=pds_by_group_name)
            for axes in split_axes.values():
                _draw_in_split(axes, groupname_axis_tuples, pds_by_group_name, everywhere, output_plot_path)

            _update_axes(
                column_properties=column_properties,
                combine_groups=combine_groups,
                global_x_label=None if splits else global_x_label,
                global_y_label=None if splits else global_y_label,
                groupname_axis_tuples=groupname_axis_tuples,
                horizontal_margin=horizontal_margin,
                left_y_label=left_y_label, semilog_y=semilog_y,
                semilog_y_base=semilog_y_base, show_grid=show_grid,
                show_subgrid=show_subgrid,
                sorted_group_names=[t[0] for t in groupname_axis_tuples],
                vertical_margin=vertical_margin, x_max=x_max, x_min=x_min,
                tick_direction=tick_direction,
                x_tick_label_angle=x_tick_label_angle,
                x_tick_label_list=x_tick_label_list, x_tick_list=x_tick_list,
                y_labels_by_group_name=y_labels_by_group_name, y_max=y_max, y_min=y_min,
                y_tick_label_list=y_tick_label_list, y_tick_list=y_tick_list,
                x_discrete=x_discrete, y_discrete=y_discrete,
                group_row_margin=group_row_margin, pds_by_group_name=pds_by_group_name,
                semilog_y_min_bound=semilog_y_min_bound,
                grid_alpha=grid_alpha, subgrid_alpha=subgrid_alpha)

            # The axes of the stack that holds the title, and a legend above the plot (the northernmost one)
            first_axes = groupname_axis_tuples[0][1]
            top_axes = split_axes.get("north", first_axes)
            if splits:
                _finish_splits(
                    first_axes, split_axes, splits, main_limits, split_limits, tick_direction=tick_direction,
                    show_grid=show_grid if show_grid is not None
                    else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid"),
                    show_subgrid=show_subgrid if show_subgrid is not None
                    else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid"),
                    grid_alpha=grid_alpha, subgrid_alpha=subgrid_alpha)
                _place_global_labels(global_x_label, global_y_label, first_axes, split_axes, groupname_axis_tuples)
                _draw_positioned_extras(positioned, [first_axes, *split_axes.values()])

            # Labeled extra elements: in the legend after the groups (in the first subplot if there are several)
            has_extras = bool(_extra_handles(first_axes))
            if grouped_legend is not None and show_legend:
                _draw_grouped_legend(top_axes, grouped_legend, source=first_axes)
            else:
                _draw_legend_with_extras(first_axes, legend_position, column_count, target=top_axes)
                if top_axes is not first_axes and legend_position == "title":
                    _move_legend(first_axes, top_axes, column_count)
            if row_clusters:
                _draw_row_clusters(groupname_axis_tuples[0][1], row_clusters)

            # Draw title at the right height of the first axis so that tight_layout works well
            # and the legend does not (typically) overlap.
            if title_y is None and legend_position == "title" and (has_extras or show_legend and any(
                    pd.label is not None for pd in itertools.chain(*pds_by_group_name.values()))):
                title_y = 1.1
                if top_axes is not first_axes:
                    # The height of the title is a fraction of that of its axes, which is smaller than the plot: it
                    # is the one that it would have over the whole stack
                    column = [first_axes, *(split_axes[side] for side in ("north", "south") if side in split_axes)]
                    stack_height = max(a.get_position().y1 for a in column) - min(a.get_position().y0 for a in column)
                    title_y = 1 + 0.1 * stack_height / top_axes.get_position().height
            _set_title(
                plot_title=plot_title,
                axis=top_axes,
                title_y=title_y)

            if modify_axes is not None:
                # Once per axes: when the groups are combined, they all share the same one
                modified = []
                for _, group_axes in [*groupname_axis_tuples, *((None, a) for a in split_axes.values())]:
                    if not any(group_axes is axes for axes in modified):
                        modified.append(group_axes)
                        modify_axes(group_axes)

            _annotate_curves(groupname_axis_tuples, pds_by_group_name)
            _finish_elements(groupname_axis_tuples, pds_by_group_name, extra_plds if not splits else main_extra_plds)
            for axes in split_axes.values():
                _finish_elements([(name, axes) for name, _ in groupname_axis_tuples], pds_by_group_name, everywhere)

            _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                         deterministic_output=deterministic_output)

            plt.close()


def _has_xyz_data(pds_by_group_name: _PdsByGroup) -> bool:
    """Private to render_plds_by_group. True if any group has plottable data that draws a z over (x, y) (surfaces and
    contours), which the figure of :func:`_render_xyz_figure` is made for."""
    return any(isinstance(pld, enb.analysis.draw.PlottableDataXYZ)
               for plds in pds_by_group_name.values() for pld in plds)


def _legend_label(label: str) -> str:
    """The label of the legend entry of a group. matplotlib leaves out of the legends the entries whose label is empty
    or starts with "_" (and warns if none is left, which is an error here), so those get a leading space."""
    text = str(label)
    return f" {text}" if not text or text.startswith("_") else label


def _xyz_legend_handles(names: Sequence[str], plds_by_name: _PdsByGroup, colors: Mapping[str, ColorType],
                        labels: Mapping[str, str] | None) -> list[Artist]:
    """Private to render_plds_by_group. One legend entry (a proxy artist, since surfaces cannot be in a legend) per
    group of the combined axes."""
    handles = []
    for name in names:
        pld = next(p for p in plds_by_name[name] if isinstance(p, enb.analysis.draw.PlottableDataXYZ))
        color = colors[name]
        label = labels.get(name, name) if labels else name
        if isinstance(pld, enb.analysis.draw.SurfaceData) and pld.kind == "surface":
            handles.append(matplotlib.patches.Patch(facecolor=color, alpha=pld.alpha, label=label))
        elif isinstance(pld, enb.analysis.draw.SurfaceData) and pld.kind == "scatter":
            handles.append(matplotlib.lines.Line2D([], [], color=color, marker="o", linestyle="none", label=label))
        else:
            handles.append(matplotlib.lines.Line2D([], [], color=color, linewidth=pld.line_width + 0.5, label=label))
    return handles


def _render_xyz_figure(pds_by_group_name: _PdsByGroup, output_plot_path: str, global_x_label: str | None,
                       global_y_label: str | None, combine_groups: bool = True,
                       color_by_group_name: Mapping[str, ColorType] | None = None,
                       group_name_order: Sequence[str] | None = None, fig_width: float | None = None,
                       fig_height: float | None = None, legend_column_count: int | None = None,
                       x_min: float | None = None, x_max: float | None = None, y_min: float | None = None,
                       y_max: float | None = None, horizontal_margin: float | None = None,
                       vertical_margin: float | None = None, show_grid: bool | None = None, grid_alpha: float = 0.6,
                       tick_direction: str = "in", x_tick_list: Sequence | None = None,
                       x_tick_label_list: Sequence | None = None, y_tick_list: Sequence | None = None,
                       y_tick_label_list: Sequence | None = None, x_discrete: bool | None = None,
                       y_discrete: bool | None = None, extra_plds: Iterable[Element] = tuple(),
                       modify_axes: Callable[[Axes], object] | None = None,
                       y_labels_by_group_name: Mapping[str, str] | None = None, plot_title: str | None = None,
                       title_y: float | None = None, show_legend: bool = True, legend_position: str | None = None,
                       output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                       deterministic_output: bool = False) -> None:
    """Private to render_plds_by_group.
    Draw the figure of the groups whose plottable data are :class:`enb.analysis.draw.PlottableDataXYZ` (surfaces in 3D axes,
    contours in 2D axes). The groups share one axes (a legend tells them apart) when `combine_groups` is True and the
    data allow it, or else each group has its own panel, in a grid of at most 3 panels per row with shared limits and,
    where z is mapped to colors, a shared color bar. Filled contours cannot be overlaid: they always take a panel
    per group. The options of the usual figures that do not apply here (a logarithmic y axis, ticks of group rows...)
    are ignored.
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-branches,too-many-statements
    names = [n for n in _get_sorted_group_names(group_name_order, pds_by_group_name)
             if any(isinstance(p, enb.analysis.draw.PlottableDataXYZ) for p in pds_by_group_name[n])]
    xyz = {n: [p for p in pds_by_group_name[n] if isinstance(p, enb.analysis.draw.PlottableDataXYZ)] for n in names}
    all_xyz = [p for n in names for p in xyz[n]]
    projection = "3d" if any(p.projection == "3d" for p in all_xyz) else None
    combined = (combine_groups or len(names) == 1) and not (
        len(names) > 1 and any(p.needs_own_panel for p in all_xyz))
    colors = _get_color_by_group_name(color_by_group_name, names)
    fig_width = enb.config.ini.get_key("enb.analysis.Analyzer", "fig_width") if fig_width is None else fig_width
    fig_height = enb.config.ini.get_key("enb.analysis.Analyzer", "fig_height") if fig_height is None else fig_height

    if combined:
        panel_count, columns = 1, 1
        fig = plt.figure(figsize=(fig_width, fig_height))
    else:
        panel_count = len(names)
        columns = min(panel_count, 3)
        rows = math.ceil(panel_count / columns)
        fig = plt.figure(figsize=(fig_width * columns * 0.8, fig_height * rows * 0.8), layout="constrained")
    panel_axes = [fig.add_subplot(math.ceil(panel_count / columns), columns, i + 1, projection=projection)
                  for i in range(panel_count)]
    axes_of = {name: panel_axes[0 if combined else i] for i, name in enumerate(names)}

    # Colors: z is mapped to colors when a group has the axes (or the panel) alone, unless the element says otherwise
    for pld in all_xyz:
        if pld.color is None:
            pld.color = colors[next(n for n in names if pld in xyz[n])]
        if isinstance(pld, enb.analysis.draw.SurfaceData) and pld.color_by_z is None:
            pld.color_by_z = len(names) == 1 or not combined

    def maps_z_to_colors(pld: enb.analysis.draw.PlottableDataXYZ) -> bool:
        if isinstance(pld, enb.analysis.draw.SurfaceData):
            return bool(pld.color_by_z) and pld.kind != "wireframe"
        return bool(pld.filled)

    shared_colorbar = not combined and any(maps_z_to_colors(p) for p in all_xyz)
    if shared_colorbar:
        # The same color scale in every panel, and one color bar for all
        low = min(p.z_range()[0] for p in all_xyz)
        high = max(p.z_range()[1] for p in all_xyz)
        for pld in all_xyz:
            pld.vmin, pld.vmax = low, high
            pld.show_colorbar = False

    for name in names:
        for pld in xyz[name]:
            try:
                pld.render(axes=axes_of[name])
            except Exception as ex:
                raise Exception(f"Error rendering {pld} -- {name} -- {output_plot_path}:\n{repr(ex)}") from ex
        if not combined:
            axes_of[name].set_title((y_labels_by_group_name or {}).get(name, name), fontsize="medium")
    for axes in panel_axes:
        for pld in extra_plds:
            pld.render(axes=axes)

    # Axis limits, labels and ticks, the same in every panel
    def limits(values_by_pld: list[np.ndarray], low: float | None, high: float | None,
               margin: float | None) -> tuple[float, float] | None:
        values = np.concatenate([v[np.isfinite(v)] for v in values_by_pld]) if values_by_pld else np.array([])
        if len(values) == 0:
            return None
        low = float(values.min()) if low is None else low
        high = float(values.max()) if high is None else high
        margin = margin if margin is not None else enb.config.ini.get_key("enb.analysis.Analyzer", "horizontal_margin")
        return low - float(margin or 0) * (high - low), high + float(margin or 0) * (high - low)

    x_limits = limits([p.x_values for p in all_xyz], x_min, x_max, horizontal_margin)
    y_limits = limits([p.y_values for p in all_xyz], y_min, y_max,
                      vertical_margin if vertical_margin is not None else horizontal_margin)
    show_grid = show_grid if show_grid is not None else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
    for axes in panel_axes:
        if x_limits is not None and x_limits[0] != x_limits[1]:
            axes.set_xlim(*x_limits)
        if y_limits is not None and y_limits[0] != y_limits[1]:
            axes.set_ylim(*y_limits)
        if projection is None:
            discrete = (_is_discrete_axis(axes.xaxis, x_discrete, x_tick_label_list),
                        _is_discrete_axis(axes.yaxis, y_discrete, y_tick_label_list))
            default_locators = _default_major_locator(axes.xaxis), _default_major_locator(axes.yaxis)
        if x_tick_list is not None:
            axes.set_xticks(x_tick_list, x_tick_label_list)
        if y_tick_list is not None:
            axes.set_yticks(y_tick_list, y_tick_label_list)
        if global_x_label:
            axes.set_xlabel(global_x_label)
        if global_y_label:
            axes.set_ylabel(global_y_label)
        if projection is None:
            axes.tick_params(which="both", direction=tick_direction)
            _set_minor_ticks(axes, discrete, default_locators, (x_tick_list, y_tick_list))
            if show_grid:
                axes.grid(which="major", axis="both", alpha=grid_alpha)

    if shared_colorbar:
        first = all_xyz[0]
        fig.colorbar(matplotlib.cm.ScalarMappable(norm=first.norm(), cmap=first.colormap()), ax=panel_axes,
                     label=first.z_label, shrink=0.8)

    # One legend for the groups that share the axes
    if show_legend and combined and len(names) > 1:
        handles = _xyz_legend_handles(names, xyz, colors, y_labels_by_group_name)
        columns_count = legend_column_count if legend_column_count else 1
        if projection == "3d":
            legend = panel_axes[0].legend(handles=handles, loc="upper left" if legend_position in (None, "title")
                                          else legend_position, ncol=columns_count, edgecolor=(0, 0, 0, 0.2))
        elif legend_position in (None, "title"):
            legend = panel_axes[0].legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 1),
                                          ncol=columns_count, edgecolor=(0, 0, 0, 0.2))
        else:
            legend = panel_axes[0].legend(handles=handles, loc=legend_position, ncol=columns_count,
                                          edgecolor=(0, 0, 0, 0.2))
        legend.get_frame().set_alpha(1 if legend_position not in (None, "title") or projection == "3d" else None)

    if combined:
        _set_title(plot_title=plot_title, axis=panel_axes[0], title_y=title_y)
    else:
        plot_title = plot_title if plot_title is not None else enb.config.ini.get_key(
            "enb.analysis.Analyzer", "plot_title")
        if plot_title:
            fig.suptitle(plot_title)
    if modify_axes is not None:
        for axes in panel_axes:
            modify_axes(axes)
    _finish_elements(list(axes_of.items()), xyz, extra_plds)
    _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                 deterministic_output=deterministic_output)
    plt.close(fig)


def panel_letter(index: int) -> str:
    """Lowercase letter of the panel with that (zero-based) index: a, b, ..., z, aa, ab, ..."""
    letters = ""
    index += 1
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("a") + remainder) + letters
    return letters


def panel_title(panel_labels: bool | str | Callable[[Any], object] | None, index: int, value: object,
                facet_column: str | None) -> str | None:
    """The title of a panel, or None if panel_labels asks for none.

    :param panel_labels: True for "(a) column = value", a format string with the fields `letter`, `index` (from 1),
      `value` and `column` (e.g. "({letter}) {value}"), a function value -> title, or False/None for no title.
    """
    if panel_labels is None or panel_labels is False:
        return None
    if callable(panel_labels):
        return str(panel_labels(value))
    if panel_labels is True:
        panel_labels = "({letter}) {column} = {value}" if facet_column else "({letter}) {value}"
    return str(panel_labels).format(letter=panel_letter(index), index=index + 1, value=value, column=facet_column)


def render_plds_by_panel(pds_by_panel: Mapping[Any, _PdsByGroup], output_plot_path: str,
                         column_properties: ColumnProperties, global_x_label: str | None, global_y_label: str | None,
                         facet_column: str | None = None, panel_limits: Mapping[Any, Mapping[str, float]] | None = None,
                         facet_columns: int | None = None, share_x: bool = True, share_y: bool = True,
                         panel_labels: bool | str | Callable[[Any], object] | None = True,
                         facet_legend: str | None = "shared", vary_line_styles: bool = False,
                         # General figure configuration
                         color_by_group_name: Mapping[str, ColorType] | None = None,
                         group_name_order: Sequence[str] | None = None,
                         fig_width: float | None = None, fig_height: float | None = None,
                         legend_column_count: int | None = None,
                         force_monochrome_group: bool = True,
                         # Axis configuration
                         show_grid: bool | None = None, show_subgrid: bool | None = None, grid_alpha: float = 0.6,
                         subgrid_alpha: float = 0.5,
                         semilog_y: bool | None = None, semilog_y_base: float = 10, semilog_y_min_bound: float = 1e-10,
                         # Axis limits
                         x_min: float | None = None, x_max: float | None = None, horizontal_margin: float | None = None,
                         vertical_margin: float | None = None,
                         y_min: float | None = None, y_max: float | None = None,
                         # Labels and ticks
                         y_labels_by_group_name: Mapping[str, str] | None = None, tick_direction: str = "in",
                         x_tick_list: Sequence | None = None, x_tick_label_list: Sequence | None = None,
                         x_tick_label_angle: float | None = 0,
                         y_tick_list: Sequence | None = None, y_tick_label_list: Sequence | None = None,
                         x_discrete: bool | None = None, y_discrete: bool | None = None,
                         extra_plds: Iterable[Element] = tuple(),
                         modify_axes: Callable[[Axes], object] | None = None,
                         plot_title: str | None = None, show_legend: bool = True, legend_position: str | None = None,
                         panel_extra_plds: Mapping[Any, Sequence[Element]] | None = None,
                         style_list: Sequence[str] | None = ("default",),
                         output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                         deterministic_output: bool = False,
                         # Accepted so that the options of a PlotConfig can be passed as they are (see below)
                         combine_groups: bool = True, group_row_margin: float | None = None, left_y_label: bool = False,
                         title_y: float | None = None,
                         marker_by_group_name: Mapping[str, MarkerType] | None = None,
                         grouped_legend: Mapping[str, Any] | None = None,
                         row_clusters: Iterable[tuple[str, float]] | None = None,
                         splits: Mapping[str, AxisSplit] | None = None,
                         **removed_options) -> None:
    """Render a grid of panels ("facets", or small multiples): each panel is one subplot with the groups that
    `pds_by_panel` holds for it, all drawn in the same axes (as `combine_groups=True` does in
    :func:`render_plds_by_group`). The groups have the same color and marker in every panel, the panels share their
    axes, and there is one legend above all of them.

    The arguments not described here are those of :func:`render_plds_by_group`, with the same meaning in each
    panel. `combine_groups`, `group_row_margin`, `left_y_label`, `title_y`, `marker_by_group_name`, `grouped_legend` and
    `row_clusters` are accepted and ignored. `splits` is only accepted to tell that panels have none yet (an error).

    :param pds_by_panel: dict panel value -> dict group name -> list of Element instances. The panels are
      drawn in the order of the dictionary, row by row.
    :param facet_column: name of the column that defines the panels (used in the panel titles).
    :param panel_limits: optional dict panel value -> dict with some of the keys x_min, x_max, y_min and y_max,
      that replace the arguments of those names for that panel (the analyzers use it to share limits).
    :param facet_columns: number of panels per row. If None, the smaller of the number of panels and 3.
    :param share_x: if True, all panels have the same x axis (limits, and tick labels only in the bottom panels).
    :param share_y: if True, all panels have the same y axis (limits, and tick labels only in the first column).
      The extrema are found over all the panels when the limits are not given.
    :param panel_labels: panel titles: True for "(a) column = value", a format string with the fields `letter`,
      `index` (from 1), `value` and `column` (e.g. "({letter}) {value}"), a function value -> title, or
      False/None for none.
    :param facet_legend: "shared" for a single legend above the panels (built from the unique series, and placed with
      `legend_position` if that is not "title"), "each" for a legend in each panel (inside it, since the title is
      above), or None for no legend. `show_legend=False` also hides it.
    :param fig_width: figure width, in inches (default: the `fig_width` of the ini files).
    :param fig_height: figure height. By default it grows with the number of rows.
    :param modify_axes: called once with the axes of each panel.
    :param panel_extra_plds: optional dict panel value -> list of elements that replace `extra_plds` in that panel (e.g.,
      lines whose position depends on the panel). The labels of the extra elements are listed after the groups, once in
      the shared legend (also with `show_legend=False`, which hides only the groups), and not at all with
      `facet_legend=None`.
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-statements,too-many-branches,unused-argument
    ignore_removed_options(removed_options)
    if splits:
        raise ValueError(f"splits ({', '.join(splits)}) are not supported yet on plots with panels (facet_by) "
                         f"({output_plot_path}).")
    panels = list(pds_by_panel.items())
    panel_limits = panel_limits or {}
    group_names = {}
    for _, panel_pds in panels:
        group_names.update({name: None for name in panel_pds})
    if not panels or not group_names:
        enb.logger.warn("Trying to render facets without any data. "
                        f"output_plot_path={output_plot_path}. No plot is made.")
        return
    with enb.logger.debug_context(f"Rendering {len(panels)} panels to {output_plot_path}",
                                  sep="...\n", msg_after=f"Done rendering into {output_plot_path}"):
        with plt.style.context([]):
            _apply_styles(style_list=style_list)
            show_grid, show_subgrid = _style_grid_defaults(style_list, show_grid, show_subgrid)
            sorted_group_names = _get_sorted_group_names(group_name_order=group_name_order,
                                                         pds_by_group_name=group_names)
            ncols = min(facet_columns if facet_columns else 3, len(panels))
            nrows = math.ceil(len(panels) / ncols)
            fig_width = enb.config.ini.get_key(section="enb.analysis.Analyzer", name="fig_width") \
                if fig_width is None else fig_width
            automatic_height = fig_height is None
            if automatic_height:
                # A first estimate; it is corrected below, once the legend, titles and labels are in place
                fig_height = nrows * 0.75 * fig_width / ncols + 0.6
            fig, axes = plt.subplots(nrows, ncols, sharex=bool(share_x), sharey=bool(share_y), squeeze=False,
                                     figsize=(fig_width, fig_height), layout="constrained")
            show_legend = bool(show_legend) and facet_legend in ("shared", "each")
            shared_legend = show_legend and facet_legend == "shared"
            if facet_legend == "each" and legend_position in (None, "title"):
                legend_position = "best"
            legend_labels = {}
            panel_axes = []
            drawn_panels = []
            show_grid = show_grid if show_grid is not None \
                else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
            show_subgrid = show_subgrid if show_subgrid is not None \
                else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid")
            y_labels_by_group_name = y_labels_by_group_name or {}
            if share_x or share_y:
                everything = {(index, name): plds for index, (_, panel_pds) in enumerate(panels)
                              for name, plds in panel_pds.items()}
            if show_legend and not shared_legend and legend_column_count is None:
                legend_column_count = enb.config.ini.get_key("enb.analysis.Analyzer", "legend_column_count")
            colors = _get_color_by_group_name(color_by_group_name, sorted_group_names)

            for index, (value, panel_pds) in enumerate(panels):
                axis = axes[index // ncols][index % ncols]
                panel_axes.append(axis)
                panel_pds = {name: panel_pds.get(name, []) for name in sorted_group_names}
                _combine_groups(combine_groups=True, legend_position=legend_position, pds_by_group_name=panel_pds,
                                show_legend=show_legend, sorted_group_names=sorted_group_names,
                                y_labels_by_group_name=y_labels_by_group_name, vary_line_styles=vary_line_styles)
                for name, plds in panel_pds.items():
                    for pld in plds:
                        if shared_legend:
                            # The legend is made once for the figure (below)
                            legend_labels.setdefault(name, pld.label)
                            pld.legend_column_count = 0
                        elif legend_column_count:
                            pld.legend_column_count = legend_column_count
                axis_tuples = [(name, axis) for name in sorted_group_names]
                panel_extras = (panel_extra_plds or {}).get(value, extra_plds)
                drawn_panels.append((axis_tuples, panel_pds, panel_extras))
                _render_plottable_data(
                    color_by_group_name=colors, combine_groups=True, extra_plds=panel_extras,
                    force_monochrome_group=force_monochrome_group, groupname_axis_tuples=axis_tuples,
                    output_plot_path=output_plot_path, pds_by_group_name=panel_pds)
                limits = dict(x_min=x_min, x_max=x_max, y_min=y_min, y_max=y_max)
                limits.update(panel_limits.get(value, {}))
                panel_y_min, panel_y_max = _get_y_lims(
                    column_properties=column_properties, semilog_y=semilog_y,
                    semilog_y_min_bound=semilog_y_min_bound, y_max=limits["y_max"], y_min=limits["y_min"])
                global_x_max, global_x_min, global_y_max, global_y_min = _get_global_extrema(
                    column_properties=column_properties,
                    pds_by_group_name=everything if (share_x or share_y) else panel_pds)
                panel_semilog_y = _update_ticks_and_grid(
                    column_properties=column_properties, combine_groups=True, global_x_max=global_x_max,
                    groupname_axis_tuples=axis_tuples, left_y_label=False, semilog_y=semilog_y,
                    semilog_y_base=semilog_y_base, show_grid=show_grid, show_subgrid=show_subgrid,
                    sorted_group_names=sorted_group_names, tick_direction=tick_direction,
                    x_tick_label_angle=x_tick_label_angle, x_tick_label_list=x_tick_label_list,
                    x_tick_list=x_tick_list, y_labels_by_group_name={}, y_max=panel_y_max, y_min=panel_y_min,
                    y_tick_label_list=y_tick_label_list, y_tick_list=y_tick_list, grid_alpha=grid_alpha,
                    subgrid_alpha=subgrid_alpha, x_discrete=x_discrete, y_discrete=y_discrete)
                _update_axis_limits(
                    global_x_max=global_x_max, global_x_min=global_x_min, global_y_max=global_y_max,
                    global_y_min=global_y_min, groupname_axis_tuples=axis_tuples,
                    horizontal_margin=horizontal_margin,
                    semilog_y=panel_semilog_y,
                    vertical_margin=vertical_margin, x_max=limits["x_max"], x_min=limits["x_min"],
                    y_max=panel_y_max, y_min=panel_y_min)
                title = panel_title(panel_labels, index, value, facet_column)
                if title is not None:
                    axis.set_title(title)

            # Unused cells of the grid, and the tick labels that the shared axes show only on their outer panels
            for index in range(len(panels), nrows * ncols):
                axes[index // ncols][index % ncols].remove()
            for index, axis in enumerate(panel_axes):
                row, column = divmod(index, ncols)
                if share_x:
                    axis.tick_params(axis="x", labelbottom=index + ncols >= len(panels))
                if share_y:
                    axis.tick_params(axis="y", labelleft=column == 0)
            if global_x_label:
                fig.supxlabel(global_x_label, fontsize=matplotlib.rcParams["axes.labelsize"])
            if global_y_label:
                fig.supylabel(global_y_label, fontsize=matplotlib.rcParams["axes.labelsize"])
            if plot_title:
                fig.suptitle(plot_title)
            if facet_legend == "shared" and (shared_legend or any(_extra_handles(axis) for axis in panel_axes)):
                _shared_legend(fig, panel_axes, sorted_group_names, legend_labels, legend_position,
                               legend_column_count)
            elif facet_legend == "each":
                for axis in panel_axes:
                    _draw_legend_with_extras(axis, legend_position or "best", legend_column_count)
                    legend = axis.get_legend()
                    if legend is not None and getattr(legend, "_bbox_to_anchor", None) is None:
                        # A legend inside the panel does not take space from the layout: when it is larger than the
                        # panels (the usual case with several groups) it would otherwise collapse the axes
                        legend.set_in_layout(False)
            if modify_axes is not None:
                for axis in panel_axes:
                    modify_axes(axis)
            for axis_tuples, panel_pds, panel_extras in drawn_panels:
                _annotate_curves(axis_tuples, panel_pds, shared_r=len(drawn_panels) == 1)
                _finish_elements(axis_tuples, panel_pds, panel_extras)
            if automatic_height:
                _set_panel_aspect(fig, panel_axes, nrows)
            _save_figure(output_plot_path, output_formats=output_formats, png_dpi=png_dpi,
                         deterministic_output=deterministic_output)
            plt.close(fig)


def _set_panel_aspect(fig: Figure, panel_axes: list[Axes], nrows: int, aspect: float = 0.75) -> None:
    """Private to render_plds_by_panel.
    Change the height of the figure so that the panels are `aspect` times as tall as wide, keeping the space that the
    legend, titles and labels take (it does not depend on the height of the panels).
    """
    fig.canvas.draw()
    width, height = (value / fig.dpi for value in panel_axes[0].get_window_extent().size)
    missing = nrows * (aspect * width - height)
    if abs(missing) > 1e-3:
        fig.set_size_inches(fig.get_figwidth(), max(fig.get_figheight() + missing, 1.0))
        fig.canvas.draw()


def _shared_legend(fig: Figure, panel_axes: list[Axes], sorted_group_names: Sequence[str],
                   legend_labels: Mapping[str, str | None], legend_position: str | None,
                   legend_column_count: int | None) -> None:
    """Private to render_plds_by_panel.
    Add to the figure one legend with an entry for each labeled group (taken from the first panel that draws it),
    in the order of the groups. It is placed above the panels unless legend_position is a matplotlib location.
    """
    handles_by_label, extra_labels = {}, []
    for axis in panel_axes:
        for handle, label in zip(*axis.get_legend_handles_labels()):
            handles_by_label.setdefault(label, handle)
            if getattr(handle, "_enb_extra", False):
                extra_labels.append(label)
    labels = [legend_labels[name] for name in sorted_group_names
              if legend_labels.get(name) is not None and legend_labels[name] in handles_by_label]
    labels = list(dict.fromkeys(labels + extra_labels))
    if not labels:
        return
    if not legend_column_count:
        # One row if it fits in up to 4 entries, else rows of the same length
        legend_column_count = math.ceil(len(labels) / math.ceil(len(labels) / 4))
    kwargs = dict(ncol=legend_column_count, edgecolor=(0, 0, 0, 0.2))
    if legend_position in (None, "title"):
        try:
            legend = fig.legend([handles_by_label[label] for label in labels], labels,
                                loc="outside upper center", **kwargs)
        except ValueError:
            legend = fig.legend([handles_by_label[label] for label in labels], labels,
                                loc="lower center", bbox_to_anchor=(0.5, 1), **kwargs)
    else:
        legend = fig.legend([handles_by_label[label] for label in labels], labels, loc=legend_position, **kwargs)
    legend.get_frame().set_alpha(None)
    legend.get_frame().set_facecolor((1, 1, 1, 0))


def _draw_grouped_legend(axes: Axes, grouped_legend: Mapping[str, Any], source: Axes | None = None) -> None:
    """Private to render_plds_by_group.
    Add above the axes up to two legends, side by side: the colors (left) and the markers (right) of the levels
    of a group defined by several columns. The labeled extra elements are those drawn in `source` (default, the axes).
    """
    from matplotlib.lines import Line2D  # pylint: disable=import-outside-toplevel
    colors = grouped_legend.get("colors") or {}
    markers = grouped_legend.get("markers") or {}
    # Labeled extra elements go at the end of the last of the two legends
    extras = _extra_handles(source or axes)
    extra_handles, extra_labels = [h for h, _ in extras], [label for _, label in extras]
    if colors:
        if grouped_legend.get("color_style") == "patch":
            handles = [matplotlib.patches.Patch(facecolor=color, alpha=0.6, edgecolor=color) for color in colors.values()]
        else:
            handles = [Line2D([], [], color=color, marker="o", linestyle="-", alpha=0.8) for color in colors.values()]
        # Alone, the legend is one row; next to that of the markers, one column
        columns = 1 if markers else (len(colors) if len(colors) <= 4 else math.ceil(len(colors) / 2))
        labels = list(colors)
        if not markers:
            handles, labels = handles + extra_handles, labels + extra_labels
        legend = axes.legend(handles, labels, title=grouped_legend.get("color_title"), loc="lower left",
                             bbox_to_anchor=(0, 1), frameon=False, borderaxespad=0.3, alignment="left", ncol=columns)
        if markers:
            axes.add_artist(legend)
    if markers:
        handles = [Line2D([], [], color="0.35", marker=marker, linestyle="") for marker in markers.values()]
        axes.legend(handles + extra_handles, list(markers) + extra_labels,
                    title=grouped_legend.get("marker_title"), loc="lower right",
                    bbox_to_anchor=(1, 1), frameon=False, borderaxespad=0.3, alignment="right")


def _draw_row_clusters(axes: Axes, row_clusters: Iterable[tuple[str, float]]) -> None:
    """Private to render_plds_by_group.
    Write the label of each cluster of rows (text, y position) rotated, just left of the y tick labels.
    """
    figure = axes.figure
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    boxes = [label.get_window_extent(renderer) for label in axes.yaxis.get_ticklabels()
             if label.get_visible() and label.get_text()]
    axes_box = axes.get_window_extent(renderer)
    left = min(box.x0 for box in boxes) if boxes else axes_box.x0
    pad = matplotlib.rcParams["axes.labelpad"] * figure.dpi / 72
    x_position = (left - pad - axes_box.x0) / axes_box.width
    transform = matplotlib.transforms.blended_transform_factory(axes.transAxes, axes.transData)
    for text, y_position in row_clusters:
        axes.text(x_position, y_position, text, transform=transform, rotation=90, ha="right", va="center",
                  clip_on=False)


def _get_color_by_group_name(color_by_group_name: Mapping[str, ColorType] | None,
                             sorted_group_names: Sequence[str]) -> Mapping[str, ColorType]:
    """Private to render_plds_by_group.
    Return a dictionary of colors assiged to each group.
    """
    if color_by_group_name is None:
        color_by_group_name = {}
        for i, group_name in enumerate(sorted_group_names):
            color_by_group_name[group_name] = color_cycle[
                i % len(color_cycle)]
    return color_by_group_name


def _update_legend_count(legend_column_count: int | None, pds_by_group_name: _PdsByGroup) -> int | None:
    """Private to render_plds_by_group.
    If None, update the legend_column_count using the ini
    configuration. Update the corresponding attribute
    of the Element instances.
    """
    legend_column_count = legend_column_count \
        if legend_column_count is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer",
                                    "legend_column_count")
    if legend_column_count:
        for pds in pds_by_group_name.values():
            for pld in pds:
                pld.legend_column_count = legend_column_count
    return legend_column_count


def _get_y_lims(column_properties: ColumnProperties,
                semilog_y: bool | None,
                semilog_y_min_bound: float,
                y_max: float | None,
                y_min: float | None) -> tuple[float | None, float | None]:
    """Private to render_plds_by_group.
    :return: the y_max, y_min for the plot
    """
    y_min = column_properties.hist_min if y_min is None else y_min
    y_min = max(semilog_y_min_bound, y_min if y_min is not None else 0) \
        if ((column_properties is not None
             and column_properties.semilog_y)
            or semilog_y) \
        else y_min
    y_max = column_properties.hist_max if y_max is None else y_max
    return y_min, y_max


def _get_sorted_group_names(group_name_order: Sequence[str] | None,
                            pds_by_group_name: Mapping[str, object]) -> list[str]:
    """Private to render_plds_by_group.
    :return: a list of the plot's group names in the order to
      be displayed.
    """
    if group_name_order is None:
        # pylint: disable=no-member
        sorted_group_names = natsort.natsorted(pds_by_group_name.keys(),
                                               alg=natsort.IGNORECASE)
        if str(sorted_group_names[0]).lower() == enb.analysis.Analyzer.global_group_name.lower():
            sorted_group_names = \
                sorted_group_names[1:] \
                + [str(n) for n in sorted_group_names[:1]]
    else:
        sorted_group_names = []
        for group_name in group_name_order:
            if group_name not in pds_by_group_name:
                enb.logger.warn(
                    f"Warning: {repr(group_name)} was provided in "
                    "group_name_order but is not one of the "
                    f"produced groups: "
                    f"{sorted(list(pds_by_group_name.keys()))}. "
                    f"Ignoring.")
            else:
                sorted_group_names.append(group_name)
        for group_name in pds_by_group_name.keys():
            if group_name not in sorted_group_names:
                if enb.logger.level_active(enb.logger.level_debug.name):
                    enb.logger.warn(
                        f"Warning: {repr(group_name)} was not provided in "
                        f"group_name_order but is one of the "
                        f"produced groups: "
                        f"{sorted(list(pds_by_group_name.keys()))}. "
                        f"Appending automatically.")
                sorted_group_names.append(group_name)
    return sorted_group_names


def _combine_groups(combine_groups: bool, legend_position: str | None, pds_by_group_name: _PdsByGroup,
                    show_legend: bool, sorted_group_names: Sequence[str],
                    y_labels_by_group_name: Mapping[str, str] | None,
                    marker_by_group_name: Mapping[str, MarkerType] | None = None,
                    vary_line_styles: bool = False) -> None:
    """Private to render_plds_by_group.
    If combine_groups is True, update the Element instances
    so that they can be plotted in the same axes and the legend box
    is marked when requested.
    """
    # pylint: disable=too-many-arguments
    if combine_groups:
        for i, group_name in enumerate(sorted_group_names):
            if show_legend:
                if ((i == 0 and group_name.lower() != enb.analysis.Analyzer.global_group_name.lower())
                        or len(sorted_group_names) > 1):
                    try:
                        pds_by_group_name[group_name][0].label = _legend_label(
                            y_labels_by_group_name[group_name]
                            if y_labels_by_group_name and group_name in y_labels_by_group_name else group_name)
                        pds_by_group_name[group_name][0].legend_position = \
                            legend_position
                    except IndexError:
                        # Ignore empty groups
                        continue
            for pld in pds_by_group_name[group_name]:
                if pld.marker not in NO_MARKER_NAMES:
                    pld.marker = marker_cycle[i] if not marker_by_group_name or group_name not in marker_by_group_name \
                        else marker_by_group_name[group_name]
                if vary_line_styles and isinstance(pld, (enb.analysis.draw.LineData, enb.analysis.draw.StepData)):
                    if pld.extra_kwargs is None:
                        pld.extra_kwargs = {}
                    if "linestyle" not in pld.extra_kwargs and "ls" not in pld.extra_kwargs:
                        pld.extra_kwargs["linestyle"] = line_style_cycle[i]


#: Styles meant for figures with a grid and a subgrid: name -> defaults of the rendering options
STYLES_WITH_GRID = ("ieee",)


def _style_grid_defaults(style_list: Sequence[str] | None, show_grid: bool | None,
                         show_subgrid: bool | None) -> tuple[bool | None, bool | None]:
    """The grid options not given (None) are True with a style of STYLES_WITH_GRID."""
    if any(os.path.basename(str(style)) in STYLES_WITH_GRID for style in (style_list or ())):
        return True if show_grid is None else show_grid, True if show_subgrid is None else show_subgrid
    return show_grid, show_subgrid


def _apply_styles(style_list: Sequence[str] | None) -> None:
    """Private to render_plds_by_group.
    Apply selected styles in the given order, based on a default
    context.
    """
    for style in (style_list if style_list is not None else []):
        if not style:
            enb.logger.debug(f"Ignoring empty style ({repr(style)}")
            continue
        if style.lower() == "default":
            continue
        if style in matplotlib.style.available or os.path.isfile(style):
            # Matplotlib style name or full path
            plt.style.use(style)
        elif os.path.isfile(
                os.path.join(enb.enb_installation_dir, "config",
                             "mpl_styles", os.path.basename(style))):
            # Path relative to enb's custom mpl_styles
            plt.style.use(
                os.path.join(enb.enb_installation_dir, "config",
                             "mpl_styles", os.path.basename(style)))
        elif style == "xkcd":
            _apply_xkcd_style()
        else:
            raise ValueError(f"Unrecognized style {repr(style)}.")


def _apply_xkcd_style() -> None:
    """Apply a xkcd-like style, based on that found in matplotlib, but with
    small modifications to improve visualzation.
    """
    plt.rcParams['font.family'] = ['Humor Sans', 'Comic Sans MS']
    plt.rcParams['font.size'] = 14.0
    plt.rcParams['path.sketch'] = (1, 100, 2)
    plt.rcParams['axes.linewidth'] = 1.5
    plt.rcParams['lines.linewidth'] = 2.0
    plt.rcParams['figure.facecolor'] = 'white'
    plt.rcParams['grid.linewidth'] = 0.0
    plt.rcParams['axes.unicode_minus'] = False
    plt.rcParams['xtick.major.size'] = 6
    plt.rcParams['xtick.minor.size'] = 3
    plt.rcParams['xtick.major.width'] = 2
    plt.rcParams['ytick.major.size'] = 6
    plt.rcParams['xtick.minor.size'] = 3
    plt.rcParams['ytick.major.width'] = 2


def _get_groupname_axis_tuples(combine_groups: bool, fig_height: float | None, fig_width: float | None,
                               sorted_group_names: Sequence[str], splits: Mapping[str, AxisSplit] | None = None,
                               split_axes: dict[str, Axes] | None = None) -> list[tuple[str, Axes]]:
    """Private to render_plds_by_group.
    Return the list of axes in the order given by sorted_group_names. The
    axes are all part of the same figure, which has the specified dimensions.
    With `splits` (the groups are then combined), the figure also has the axes of the splits, which are
    added to the `split_axes` dictionary (side -> axes); the returned ones are those of the main axes.
    """
    # pylint: disable=too-many-arguments
    fig_width = enb.config.ini.get_key(
        section="enb.analysis.Analyzer", name="fig_width") \
        if fig_width is None else fig_width
    fig_height = enb.config.ini.get_key(
        section="enb.analysis.Analyzer", name="fig_height") \
        if fig_height is None else fig_height
    if splits:
        main = _make_split_axes(splits, split_axes, (fig_width, max(3, 0.5 * len(sorted_group_names))
                                                      if fig_height is None else fig_height))
        return list(zip(sorted_group_names, [main] * len(sorted_group_names)))
    _, axis_list = plt.subplots(
        nrows=max(len(sorted_group_names),
                  1) if not combine_groups else 1,
        ncols=1, sharex=True, sharey=combine_groups,
        figsize=(fig_width,
                 max(3, 0.5 * len(sorted_group_names))
                 if fig_height is None else fig_height))
    if combine_groups:
        axis_list = [axis_list]
    elif len(sorted_group_names) == 1:
        axis_list = [axis_list]

    if combine_groups:
        assert len(axis_list) == 1
        groupname_axis_tuples = list(zip(
            sorted_group_names,
            axis_list * len(sorted_group_names)))
    else:
        groupname_axis_tuples = list(zip(
            sorted_group_names, axis_list))

    return groupname_axis_tuples


def _set_title(plot_title: str | None, axis: Axes, title_y: float | None = 1) -> None:
    """Private to render_plds_by_group.

    Set the plot's title.

    :param axis: axis whose title is set.
    :param title_y: y position of the title.
    """
    plot_title = plot_title if plot_title is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "plot_title")
    if plot_title:
        axis.set_title(plot_title, y=title_y)


def _get_global_extrema(column_properties: ColumnProperties, pds_by_group_name: _PdsByGroup) -> tuple:
    """Private to render_plds_by_group.
    Get the x and y extrema of the PlottableData2D instances in all groups.
    For numerical data, align to integer extrema if the maximum is above 1.
    """
    try:
        global_x_min = float("inf")
        global_x_max = float("-inf")
        global_y_min = float("inf")
        global_y_max = float("-inf")

        for pld in (plottable for pds in pds_by_group_name.values() for
                    plottable in pds):
            if not isinstance(pld, enb.analysis.draw.PlottableData2D):
                continue
            x_values = np.array(pld.x_values)
            if len(x_values) > 0:
                x_values = x_values[~np.isnan(x_values)]
            global_x_min = min(global_x_min, x_values.min() if len(
                x_values) > 0 else global_x_min)
            global_x_max = max(global_x_max, x_values.max() if len(
                x_values) > 0 else global_x_max)
            y_values = np.array(pld.y_values)
            if len(y_values) > 0:
                y_values = y_values[~np.isnan(y_values)]
            global_y_min = min(global_y_min, y_values.min() if len(
                y_values) > 0 else global_y_min)
            global_y_max = max(global_y_max, y_values.max() if len(
                y_values) > 0 else global_y_max)

        if float(global_x_max) - float(global_x_min) > 1:
            global_x_min = math.floor(global_x_min) if not math.isinf(
                global_x_min) else global_x_min
            global_x_max = math.ceil(global_x_max) if not math.isinf(
                global_x_max) else global_x_max

        if float(global_y_max) - float(global_y_min) > 1:
            global_y_min = math.floor(global_y_min) if not math.isinf(
                global_y_min) else global_y_min
            global_y_max = math.ceil(global_y_max) if not math.isinf(
                global_y_max) else global_y_max

        if column_properties:
            global_x_min = column_properties.plot_min \
                if column_properties.plot_min is not None else global_x_min
            global_x_max = column_properties.plot_max \
                if column_properties.plot_max is not None else global_x_max

        return global_x_max, global_x_min, global_y_max, global_y_min

    except TypeError:
        # Likely not numerical data - apply the min and max methods directly
        all_pds = tuple(itertools.chain(*itertools.chain(pds_by_group_name.values())))
        all_x_values = tuple(itertools.chain(pd.x_values for pd in all_pds))
        all_y_values = tuple(itertools.chain(pd.y_values for pd in all_pds))
        return max(all_x_values), min(all_x_values), max(all_y_values), min(all_y_values)


def _render_plottable_data(color_by_group_name: Mapping[str, ColorType] | None, combine_groups: bool,
                           extra_plds: Iterable[Element], force_monochrome_group: bool,
                           groupname_axis_tuples: list[tuple[str, Axes]], output_plot_path: str,
                           pds_by_group_name: _PdsByGroup) -> None:
    """Private to render_plds_by_group.
    Call the render method of all plottable data and extra_plds.
    """
    # pylint: disable=too-many-arguments
    color_by_group_name = _get_color_by_group_name(
        color_by_group_name,
        [t[0] for t in groupname_axis_tuples])

    for i, (group_name, group_axes) in enumerate(groupname_axis_tuples):
        group_color = color_by_group_name[group_name]
        for pld in pds_by_group_name[group_name]:
            pld.x_label = None
            pld.y_label = None
            extra_kwargs = {}
            if force_monochrome_group:
                pld.color = group_color if pld.color is None else pld.color
            extra_kwargs.update(color=pld.color)
            try:
                pld.extra_kwargs.update(extra_kwargs)
            except AttributeError:
                pld.extra_kwargs = extra_kwargs
            try:
                pld.render(axes=group_axes)
            except Exception as ex:
                raise Exception(
                    f"Error rendering {pld} -- {group_name} "
                    f"-- {output_plot_path}:\n{repr(ex)}") from ex
        if not combine_groups or i == 0:
            for pld in extra_plds:
                _render_extra(pld, group_axes)


def _render_extra(element: Element, axes: Axes) -> None:
    """Private to the renderers. Render an element of extra_plds. Its legend entries (if it has a label) are marked, and
    it draws no legend of its own: the renderers list them after those of the groups."""
    if element.label is None or element.legend_column_count == 0:
        element.render(axes=axes)
        return
    before = {id(handle) for handle in axes.get_legend_handles_labels()[0]}
    own = element.__dict__.get("legend_column_count")
    element.legend_column_count = 0
    try:
        element.render(axes=axes)
    finally:
        if own is None:
            del element.legend_column_count
        else:
            element.legend_column_count = own
    for handle in axes.get_legend_handles_labels()[0]:
        if id(handle) not in before:
            handle._enb_extra = True  # pylint: disable=protected-access


def _extra_handles(axes: Axes) -> list[tuple[Artist, str]]:
    """(handle, label) of the legend entries of the extra elements drawn in the axes."""
    return [(handle, label) for handle, label in zip(*axes.get_legend_handles_labels())
            if getattr(handle, "_enb_extra", False)]


def _draw_legend_with_extras(axes: Axes, legend_position: str | None, legend_column_count: int | None,
                             target: Axes | None = None) -> None:
    """Private to the renderers. If extra elements of the axes have a label, draw the legend of the axes (replacing the
    one of the groups, if any) with the entries of the groups first. It looks like that of Element.render_legend.
    With `target`, the legend is drawn in that axes instead (the plots with splits make it above the topmost one)."""
    extras = _extra_handles(axes)
    if not extras:
        return
    groups = [(handle, label) for handle, label in zip(*axes.get_legend_handles_labels())
              if not getattr(handle, "_enb_extra", False)]
    handles, labels = zip(*(groups + extras))
    position = legend_position if legend_position is not None else ("best" if groups else "title")
    kwargs = dict(ncol=legend_column_count or 1, edgecolor=(0, 0, 0, 0.2))
    if target is not None and position != "title":
        target = None
    if position == "title":
        legend = (target or axes).legend(handles, labels, loc="lower center", bbox_to_anchor=(0.5, 1), **kwargs)
        facecolor = (1, 1, 1, 0)
    else:
        legend = axes.legend(handles, labels, loc=position, **kwargs)
        facecolor = (1, 1, 1, 1)
    legend.get_frame().set_alpha(None)
    legend.get_frame().set_facecolor(facecolor)
    if target is not None and target is not axes and axes.get_legend() is not None:
        axes.get_legend().remove()


def _update_axes(column_properties: ColumnProperties, combine_groups: bool, global_x_label: str | None,
                 global_y_label: str | None, groupname_axis_tuples: list[tuple[str, Axes]],
                 horizontal_margin: float | None, left_y_label: bool, semilog_y: bool | None, semilog_y_base: float,
                 show_grid: bool | None, show_subgrid: bool | None, sorted_group_names: Sequence[str],
                 vertical_margin: float | None, x_max: float | None, x_min: float | None, tick_direction: str,
                 x_tick_label_angle: float | None, x_tick_label_list: Sequence | None, x_tick_list: Sequence | None,
                 y_labels_by_group_name: Mapping[str, str] | None, y_max: float | None, y_min: float | None,
                 y_tick_label_list: Sequence | None, y_tick_list: Sequence | None, group_row_margin: float | None,
                 pds_by_group_name: _PdsByGroup, semilog_y_min_bound: float, grid_alpha: float,
                 subgrid_alpha: float, x_discrete: bool | None = None, y_discrete: bool | None = None) -> None:
    """Private to render_plds_by_group.
    Update everything about the axes after rendering all elements
    instances.
    """
    # pylint: disable=too-many-arguments,too-many-locals
    y_min, y_max = _get_y_lims(
        column_properties=column_properties,
        semilog_y=semilog_y,
        semilog_y_min_bound=semilog_y_min_bound,
        y_max=y_max,
        y_min=y_min)

    global_x_max, global_x_min, global_y_max, global_y_min = _get_global_extrema(
        column_properties=column_properties,
        pds_by_group_name=pds_by_group_name)

    show_grid = show_grid if show_grid is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
    show_subgrid = show_subgrid if show_subgrid is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid")

    y_labels_by_group_name = {g: g for g in sorted_group_names} \
        if y_labels_by_group_name is None else y_labels_by_group_name

    semilog_y = _update_ticks_and_grid(
        column_properties=column_properties,
        combine_groups=combine_groups,
        global_x_max=global_x_max,
        groupname_axis_tuples=groupname_axis_tuples,
        left_y_label=left_y_label,
        semilog_y=semilog_y,
        semilog_y_base=semilog_y_base,
        show_grid=show_grid,
        show_subgrid=show_subgrid,
        sorted_group_names=sorted_group_names,
        tick_direction=tick_direction,
        x_tick_label_angle=x_tick_label_angle,
        x_tick_label_list=x_tick_label_list,
        x_tick_list=x_tick_list,
        y_labels_by_group_name=y_labels_by_group_name,
        y_max=y_max,
        y_min=y_min,
        y_tick_label_list=y_tick_label_list,
        y_tick_list=y_tick_list,
        grid_alpha=grid_alpha,
        subgrid_alpha=subgrid_alpha,
        x_discrete=x_discrete,
        y_discrete=y_discrete)

    _update_axis_limits(
        global_x_max=global_x_max,
        global_x_min=global_x_min,
        global_y_max=global_y_max,
        global_y_min=global_y_min,
        groupname_axis_tuples=groupname_axis_tuples,
        horizontal_margin=horizontal_margin,
        semilog_y=semilog_y,
        vertical_margin=vertical_margin,
        x_max=x_max,
        x_min=x_min,
        y_max=y_max,
        y_min=y_min)

    label_axes = _update_axis_labels(
        global_x_label=global_x_label,
        global_y_label=global_y_label,
        groupname_axis_tuples=groupname_axis_tuples)

    _adjust_subplot_position(
        group_row_margin=group_row_margin,
        pds_by_group_name=pds_by_group_name)

    if label_axes is not None:
        _place_global_y_label(label_axes, groupname_axis_tuples)


def _is_numeric_label(label: object) -> bool:
    """True if the text of a tick label is a number (also a percentage, or between $), or is empty."""
    text = str(label).strip().strip("$").rstrip("%").replace("\u2212", "-").replace(",", "")
    if not text:
        return True
    try:
        float(text)
    except ValueError:
        return False
    return True


def _is_discrete_axis(axis: matplotlib.axis.Axis, discrete: bool | None, tick_labels: Sequence | None) -> bool:
    """True if the axis shows discrete values. `discrete` is what the caller knows about it; if None, the axis is
    discrete when its data are text or some of its custom tick labels is not a number."""
    if discrete is not None:
        return bool(discrete)
    if isinstance(axis.get_units(), matplotlib.category.UnitData):
        return True
    return tick_labels is not None and not all(map(_is_numeric_label, tick_labels))


def _default_major_locator(axis: matplotlib.axis.Axis) -> matplotlib.ticker.Locator:
    """The locator of the major ticks that the axis has if it is given no custom ticks. Call it before setting them."""
    locator = axis.get_major_locator()
    # Axes shared with a panel that already has its custom ticks
    return matplotlib.ticker.AutoLocator() if isinstance(locator, matplotlib.ticker.FixedLocator) else locator


class _CustomTicksMinorLocator(matplotlib.ticker.Locator):
    """Minor ticks of a numeric axis with custom major ticks, so that its subgrid is the one it would have without
    them: the minor and the major ticks that the axis would have (matplotlib leaves out those under a custom tick)."""

    def __init__(self, major_locator: matplotlib.ticker.Locator, minor_locator: matplotlib.ticker.Locator) -> None:
        self.major_locator = major_locator
        self.minor_locator = minor_locator

    def __call__(self) -> np.ndarray:
        self.major_locator.set_axis(self.axis)
        low, high = sorted(self.axis.get_view_interval())
        majors = np.asarray(self.major_locator.tick_values(low, high), dtype=float)
        # The minor locator of matplotlib places its ticks between the major ones of its axis: show it the default ones
        self.minor_locator.set_axis(types.SimpleNamespace(
            axis_name=self.axis.axis_name, get_scale=self.axis.get_scale, get_view_interval=self.axis.get_view_interval,
            get_tick_space=self.axis.get_tick_space, get_majorticklocs=lambda: majors))
        return np.union1d(majors, self.minor_locator())

    def tick_values(self, vmin: float, vmax: float) -> np.ndarray:
        return self()


def _set_minor_ticks(axes: Axes, discrete: Sequence[bool], default_locators: Sequence[matplotlib.ticker.Locator],
                     tick_lists: Sequence[Sequence | None]) -> None:
    """Set the minor ticks of the x and y axes (each argument has one value per axis). Discrete axes, and those
    given an empty list of ticks, have none. The others have them, and custom ticks do not change where they are."""
    axes.minorticks_on()
    for axis, is_discrete, default_locator, ticks in zip((axes.xaxis, axes.yaxis), discrete, default_locators,
                                                         tick_lists):
        if is_discrete or ticks is not None and len(ticks) == 0:
            axis.set_minor_locator(matplotlib.ticker.NullLocator())
        elif ticks is not None:
            axis.set_minor_locator(_CustomTicksMinorLocator(default_locator, axis.get_minor_locator()))


def _update_ticks_and_grid(column_properties: ColumnProperties, combine_groups: bool, global_x_max,
                           groupname_axis_tuples: list[tuple[str, Axes]], left_y_label: bool, semilog_y: bool | None,
                           semilog_y_base: float, show_grid: bool | None, show_subgrid: bool | None,
                           sorted_group_names: Sequence[str], tick_direction: str, x_tick_label_angle: float | None,
                           x_tick_label_list: Sequence | None, x_tick_list: Sequence | None,
                           y_labels_by_group_name: Mapping[str, str], y_max: float | None, y_min: float | None,
                           y_tick_label_list: Sequence | None, y_tick_list: Sequence | None, grid_alpha: float,
                           subgrid_alpha: float, x_discrete: bool | None = None,
                           y_discrete: bool | None = None) -> bool | None:
    """Private to render_plds_by_group.
    Set the ticks, grid and subgrid of the plot. Numeric axes have minor ticks and subgrid, also with custom ticks;
    discrete axes have neither (see x_discrete in :func:`render_plds_by_group`).
    """
    # pylint: disable=too-many-arguments,too-many-locals,too-many-branches
    for (group_name, group_axes) in groupname_axis_tuples:
        if y_min != y_max:
            group_axes.set_ylim(
                y_min if y_min is not None and not math.isinf(y_min)
                else None,
                y_max if y_max is not None and not math.isinf(y_max)
                else None)

        semilog_y = semilog_y or (
            column_properties.semilog_y
            if column_properties else False)

        if semilog_y:
            # A base given for the plot (not the default one) wins over that of the column
            base_y = column_properties.semilog_y_base \
                if column_properties is not None and semilog_y_base == 10 else semilog_y_base
            group_axes.semilogy(base=base_y)
            if combine_groups or len(sorted_group_names) <= 2:
                numticks = 11
            elif len(sorted_group_names) <= 5 \
                    and not column_properties.semilog_y:
                numticks = 6
            elif len(sorted_group_names) <= 10:
                numticks = 4
            else:
                numticks = 3
            group_axes.get_yaxis().set_major_locator(
                matplotlib.ticker.LogLocator(
                    base=base_y, numticks=numticks))
            group_axes.grid(True, "major", axis="y", alpha=0.2)
        else:
            group_axes.get_yaxis().set_major_locator(
                matplotlib.ticker.MaxNLocator(nbins="auto",
                                              integer=False))
            group_axes.get_yaxis().set_minor_locator(
                matplotlib.ticker.AutoMinorLocator())
        if not combine_groups:
            if not left_y_label:
                group_axes.get_yaxis().set_label_position("right")
            group_axes.set_ylabel(
                y_labels_by_group_name[group_name]
                if group_name in y_labels_by_group_name
                else enb.tables.clean_column_name(group_name),
                rotation=0 if not left_y_label else 90,
                ha="left" if not left_y_label else "center",
                va="center" if not left_y_label else "bottom")

        if column_properties \
                and column_properties.hist_label_dict is not None:
            x_tick_values = sorted(column_properties.hist_label_dict.keys())
            x_tick_label_list = [column_properties.hist_label_dict[x] for x
                                 in x_tick_values]
            x_tick_list = x_tick_values if x_tick_list is None else x_tick_list
            x_discrete = True  # numbers shown as names

        discrete = (_is_discrete_axis(group_axes.xaxis, x_discrete, x_tick_label_list),
                    _is_discrete_axis(group_axes.yaxis, y_discrete, y_tick_label_list))
        default_locators = _default_major_locator(group_axes.xaxis), _default_major_locator(group_axes.yaxis)

        plt.sca(group_axes)
        plt.xticks(x_tick_list, x_tick_label_list,
                   rotation=x_tick_label_angle)
        plt.yticks(y_tick_list, y_tick_label_list)
        _set_minor_ticks(group_axes, discrete, default_locators, (x_tick_list, y_tick_list))

        plt.tick_params(which="both", direction=tick_direction)

        try:
            if global_x_max < 1e-2:
                x_tick_label_angle = 90 if x_tick_label_angle is None else x_tick_label_angle
        except TypeError:
            # Likely not numerical data - skip adjustments
            pass
        if show_grid:
            plt.grid(which="major", axis="both", alpha=grid_alpha)
        if show_subgrid:
            for axis_name, is_discrete in zip("xy", discrete):
                if not is_discrete:
                    plt.grid(which="minor", axis=axis_name, alpha=subgrid_alpha)

    return semilog_y


def _update_axis_limits(global_x_max, global_x_min, global_y_max, global_y_min,
                        groupname_axis_tuples: list[tuple[str, Axes]], horizontal_margin: float | None,
                        semilog_y: bool | None, vertical_margin: float | None, x_max: float | None, x_min: float | None,
                        y_max: float | None, y_min: float | None) -> None:
    """Private to render_plds_by_group.
    Adjust the plot limits.
    """
    # pylint: disable=too-many-arguments,too-many-locals

    try:
        # Set the axis limits
        xlim = [global_x_min, global_x_max]
        ylim = [global_y_min, global_y_max]
        xlim[0] = xlim[0] if x_min is None else x_min
        xlim[1] = xlim[1] if x_max is None else x_max
        ylim[0] = ylim[0] if y_min is None else y_min
        ylim[1] = ylim[1] if y_max is None else y_max
        # Translate relative margin to absolute margin
        horizontal_margin = horizontal_margin \
            if horizontal_margin is not None \
            else enb.config.ini.get_key("enb.analysis.Analyzer", "horizontal_margin")
        vertical_margin = vertical_margin \
            if vertical_margin is not None \
            else enb.config.ini.get_key("enb.analysis.Analyzer", "vertical_margin")
        h_margin = horizontal_margin * (xlim[1] - xlim[0])
        v_margin = vertical_margin * (ylim[1] - ylim[0])
        xlim = [xlim[0] - h_margin, xlim[1] + h_margin]
        ylim = [ylim[0] - v_margin, ylim[1] + v_margin]
        # Apply changes to the figure
        # Without data the extrema are infinite, and matplotlib does not take such limits
        if xlim[0] != xlim[1] and math.isfinite(xlim[0]) and math.isfinite(xlim[1]):
            plt.xlim(*xlim)
            current_axis = plt.gca()
            for group_axes in [t[1] for t in groupname_axis_tuples]:
                plt.sca(group_axes)
                plt.xlim(*xlim)
            plt.sca(current_axis)
        # pylint: disable=too-many-boolean-expressions
        if ylim[0] != ylim[1] \
                and math.isfinite(ylim[0]) \
                and math.isfinite(ylim[1]) \
                and (not semilog_y or (ylim[0] > 0 and ylim[1] > 0)):
            plt.ylim(*ylim)
            current_axis = plt.gca()
            for group_axes in [t[1] for t in groupname_axis_tuples]:
                plt.sca(group_axes)
                plt.ylim(*ylim)
            plt.sca(current_axis)
    except TypeError:
        # Likely not numerical data
        pass


def _update_axis_labels(global_x_label: str | None, global_y_label: str | None,
                        groupname_axis_tuples: list[tuple[str, Axes]]) -> Axes | None:
    """Private to render_plds_by_group.
    Update the axes labels. Return the axes holding the global y label, or None if there is none.
    """
    label_axes = None
    if global_x_label or global_y_label:
        # The x axis needs to be placed on the last horizontal group
        # so that it can be correctly aligned
        current_axis = plt.gca()
        for group_axes in [t[1] for t in groupname_axis_tuples][-1:]:
            plt.sca(group_axes)
            plt.xlabel(global_x_label)
        plt.sca(current_axis)

        # Add an otherwise transparent subplot for global labels
        if global_y_label is not None:
            label_axes = plt.gcf().add_subplot(111, frame_on=False)
            plt.tick_params(labelcolor="none", bottom=False, left=False)
            plt.grid(False)
            plt.minorticks_off()
            plt.ylabel(global_y_label)
    return label_axes


def _place_global_y_label(label_axes: Axes, groupname_axis_tuples: list[tuple[str, Axes]]) -> None:
    """Private to render_plds_by_group.
    Place the global y label (held by the otherwise empty label_axes) just left of the widest tick label of the
    groups, `axes.labelpad` points away from it. Otherwise, matplotlib measures the distance from the tick
    labels of label_axes, which are hidden and unrelated to the real ones.
    The position is an axes fraction, so it does not depend on the resolution used to save the figure.
    """
    figure = label_axes.figure
    figure.draw_without_rendering()
    renderer = figure.canvas.get_renderer()
    left_edges = []
    for _, group_axes in groupname_axis_tuples:
        boxes = [text.get_window_extent(renderer) for text in group_axes.yaxis.get_ticklabels()
                 if text.get_visible() and text.get_text()]
        left_edges.append(min(box.x0 for box in boxes) if boxes else group_axes.get_window_extent(renderer).x0)
    label_window = label_axes.get_window_extent(renderer)
    if not left_edges or label_window.width <= 0:
        return
    pad = matplotlib.rcParams["axes.labelpad"] * figure.dpi / 72
    label_axes.yaxis.set_label_coords((min(left_edges) - pad - label_window.x0) / label_window.width, 0.5)


def _adjust_subplot_position(group_row_margin: float | None, pds_by_group_name: Mapping[str, object]) -> None:
    """Private to render_plds_by_group.
    Adjust the subplot row separation (when multiple groups are shown).
    """
    group_row_margin = group_row_margin \
        if group_row_margin is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer",
                                    "group_row_margin")
    group_row_margin = float(group_row_margin) \
        if group_row_margin is not None else group_row_margin
    if group_row_margin is None and len(pds_by_group_name) > 5:
        if len(pds_by_group_name) <= 7:
            group_row_margin = 0.5
        elif len(pds_by_group_name) <= 12:
            group_row_margin = 0.6
        else:
            group_row_margin = 0.7
        enb.logger.debug(
            "The `group_row_margin` option was likely too small to display all "
            f"{len(pds_by_group_name)} groups: automatically adjusting to {group_row_margin}. "
            "You can set  your desired value at the [enb.analysis.Analyzer] "
            "section in your *.ini files, or passing e.g., `group_row_margin=0.9` "
            "to your Analyzer get_df() or adjusting the figure height with `fig_height`.")
    if group_row_margin is not None:
        plt.subplots_adjust(hspace=group_row_margin)


def _finish_elements(drawn_by_axes: Iterable[tuple[str | None, Axes]], pds_by_group_name: _PdsByGroup,
                     extra_plds: Iterable[Element]) -> None:
    """Private to the renderers. Once the figure is complete, call :meth:`Element.finish` for every element of each
    axes, those that must run after the rest (:class:`Custom`) last."""
    drawn = {}
    for group_name, axes in drawn_by_axes:
        drawn.setdefault(id(axes), (axes, []))[1].extend(
            (group_name, pld) for pld in pds_by_group_name.get(group_name, []))
    extra_plds = list(extra_plds)
    for axes, items in drawn.values():
        plt.sca(axes)
        for after_all in (False, True):
            for pld in [*(pld for _, pld in items), *extra_plds]:
                if pld.after_all == after_all:
                    pld.finish(axes, items)


def _annotate_curves(groupname_axis_tuples: list[tuple[str, Axes]], pds_by_group_name: _PdsByGroup,
                     shared_r: bool = True) -> None:
    """Private to the renderers. Write in each axes, once its limits are final, the correlation of the linear fits
    that ask for it (attribute `fit_r`). shared_r is False if the legend of the figure is shared by plots that each
    have their own fits."""
    drawn = {}
    for group_name, axes in groupname_axis_tuples:
        drawn.setdefault(id(axes), (axes, []))[1].extend(
            (group_name, pld) for pld in pds_by_group_name.get(group_name, []))
    # enb raises numpy errors: points outside a logarithmic scale must not stop the figure
    with np.errstate(all="ignore"):
        for axes, items in drawn.values():
            _write_correlations(axes, items, shared_r)


def _axes_fraction(axes: Axes, x_values: np.ndarray, y_values: np.ndarray) -> np.ndarray:
    """Data coordinates as fractions of the width and height of the axes (also for logarithmic scales)."""
    points = np.column_stack((x_values, y_values))
    return axes.transAxes.inverted().transform(axes.transData.transform(points))


def _write_correlations(axes: Axes, items: list[tuple[str, Element]], in_shared: bool) -> None:
    """Private to _annotate_curves. Add the "r = ..." of the linear fits that ask for it (attribute `show_r`) to the
    legend. With in_shared, the legend entries of the groups get it (there is one value per group); otherwise, or if
    there is no such entry, the axes get a legend of their own with a line per fit."""
    fits = [(name, pld) for name, pld in items
            if getattr(pld, "show_r", False) and getattr(pld, "fit_r", None) is not None]
    if not fits:
        return
    if in_shared:
        legends = [*axes.figure.legends, *([axes.get_legend()] if axes.get_legend() else [])]
        entries = {text.get_text(): text for legend in legends for text in legend.get_texts()}
        if all(name in entries for name, _ in fits):
            for name, pld in fits:
                entries[name].set_text(f"{name} (r = {pld.fit_r:.3f})")
            return
    handles = [matplotlib.lines.Line2D([], [], color=pld.color if pld.color is not None else "black")
               for _, pld in fits]
    labels = [f"r = {pld.fit_r:.3f}" if len(fits) == 1 else f"{name}: r = {pld.fit_r:.3f}" for name, pld in fits]
    previous = axes.get_legend()
    legend = axes.legend(handles, labels, loc="best", fontsize="small", edgecolor=(0, 0, 0, 0.2))
    legend.set_zorder(5)
    if previous is not None:
        axes.add_artist(previous)


def _save_figure(output_plot_path: str, output_formats: Iterable[str] | None = None, png_dpi: int = 300,
                 deterministic_output: bool = False) -> None:
    """Private to render_plds_by_group.
    Save the final figure. By default (output_formats is None), into the PDF path and, if
    output_plot_path ends in .pdf, also as a PNG.
    """
    if os.path.dirname(output_plot_path):
        os.makedirs(os.path.dirname(output_plot_path), exist_ok=True)
    pdf_kwargs = dict(metadata={"CreationDate": None, "ModDate": None}) if deterministic_output else {}
    if output_formats is None:
        plt.savefig(output_plot_path, bbox_inches="tight", **(
            pdf_kwargs if output_plot_path.endswith(".pdf") else {}))
        if output_plot_path.endswith(".pdf"):
            plt.savefig(output_plot_path[:-3] + "png",
                        bbox_inches="tight", dpi=png_dpi, transparent=True)
    else:
        stem = os.path.splitext(output_plot_path)[0]
        for extension in output_formats:
            extension = extension.lstrip(".").lower()
            if extension == "png":
                plt.savefig(f"{stem}.png", bbox_inches="tight", dpi=png_dpi, transparent=True)
            elif extension == "pdf":
                plt.savefig(f"{stem}.pdf", bbox_inches="tight", **pdf_kwargs)
            else:
                plt.savefig(f"{stem}.{extension}", bbox_inches="tight")
    enb.logger.debug(f"Saved plot to {output_plot_path}")
