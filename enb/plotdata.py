#!/usr/bin/env python3
"""Utils to plot data (thinking about pyplot).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/10"

from typing import TYPE_CHECKING
import os
import difflib
import itertools
import warnings
import glob
import collections
import matplotlib
from matplotlib import pyplot as plt
import numpy as np
from scipy.stats import norm
import enb

if TYPE_CHECKING:
    from typing import TypeAlias
    from collections.abc import Iterable, Mapping, Sequence
    from types import ModuleType
    from typing import Any
    import pandas as pd
    from matplotlib.axes import Axes
    from matplotlib.colorbar import Colorbar
    from matplotlib.colors import Colormap, Normalize
    from matplotlib.tri import Triangulation
    from matplotlib.typing import ColorType, LineStyleType, MarkerType
    _Axes: TypeAlias = Axes | ModuleType
    _Values: TypeAlias = Sequence | np.ndarray | pd.Series



class PlottableData:
    """Base class for plottable data elements. Subclasses are instantiated
    by the analyzers to define sequences of plotting actions (with pyplot)
    that result in the desired figure.
    """
    # pylint: disable=too-many-instance-attributes

    alpha = 0.75
    legend_column_count = 1
    color = None
    marker = None
    # If "title", it is shown outside the plot, above it and centered.
    # Otherwise, it must be a matplotlib-recognized string
    legend_position = "title"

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


class PlottableData2D(PlottableData):
    """Base class for 2D plottable data.
    """

    # pylint: disable=abstract-method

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
        assert len(x_values) == len(y_values), \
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
                 **kwargs) -> None:
        super().__init__(marker=marker, marker_size=marker_size, **kwargs)
        self.line_width = line_width

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        try:
            original_kwargs = self.extra_kwargs
            extra_kwargs = dict(self.extra_kwargs)

            try:
                marker_size = extra_kwargs["ms"]
                del extra_kwargs["ms"]
            except KeyError:
                marker_size = self.marker_size

            axes.plot(self.x_values, self.y_values, label=self.label,
                      alpha=self.alpha,
                      marker=self.marker, ms=marker_size,
                      linewidth=self.line_width,
                      **extra_kwargs)
            self.render_axis_labels(axes=axes)
            if self.label is not None and self.legend_column_count != 0:
                self.render_legend(axes=axes)
        finally:
            self.extra_kwargs = original_kwargs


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
                     **self.extra_kwargs)
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class BarData(PlottableData2D):
    """Vertical (horizonal) bars at x (y) positions of height (width) y (x).
    """
    pattern = None
    vertical = True

    def __init__(self, pattern: str | None = None, vertical: bool = True, **kwargs) -> None:
        super().__init__(**kwargs)
        self.pattern = pattern
        self.vertical = vertical

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        plot_fun = axes.bar if self.vertical is True else axes.barh
        plot_fun(self.x_values, self.y_values, label=self.label,
                 alpha=self.alpha if not self.pattern else self.alpha * 0.75,
                 hatch=self.pattern,
                 edgecolor=matplotlib.colors.colorConverter.to_rgba(
                     self.color, 0.9) if self.color else None,
                 **self.extra_kwargs)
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

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        axes.step(self.x_values, self.y_values, label=self.label,
                  alpha=self.alpha,
                  where=self.where, **self.extra_kwargs)
        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            self.render_legend(axes=axes)


class ErrorLines(PlottableData2D):
    """One or more error lines
    """
    cap_size = 2
    line_width = 1

    def __init__(self, x_values: _Values, y_values: _Values, err_neg_values: Iterable[float],
                 err_pos_values: Iterable[float], vertical: bool = False, alpha: float | None = 0.5,
                 color: ColorType | None = None, marker_size: float | None = 1, cap_size: float = 2,
                 line_width: float = 1, **kwargs) -> None:
        """
        :param x_values, y_values: centers of the error lines
        :param err_neg_values: list of lengths for the negative part of the error
        :param err_pos_values: list of lengths for the positive part of the error
        :param vertical: determines whether the error bars are vertical or horizontal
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
        assert len(self.x_values) == len(self.y_values)
        assert len(self.x_values) == len(self.err_pos), (
            len(self.x_values), len(self.err_pos), self.x_values, self.err_pos)

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        err_argument = np.concatenate((
            np.array(self.err_neg).reshape(1, len(self.err_neg)),
            np.array(self.err_pos).reshape(1, len(self.err_pos))),
            axis=0)
        # When std is computed for constant data, nan is returned. Replace
        # those with 0 to avoid warnings.
        err_argument = err_argument[:, :len(self.x_values)]

        try:
            if self.vertical:
                axes.errorbar(self.x_values, self.y_values, yerr=err_argument,
                              fmt="-o", capsize=self.cap_size, capthick=0.5,
                              lw=0, elinewidth=self.line_width,
                              ms=self.marker_size,
                              alpha=self.alpha,
                              **self.extra_kwargs)
            else:
                axes.errorbar(self.x_values, self.y_values, xerr=err_argument,
                              fmt="-o", capsize=self.cap_size, capthick=0.5,
                              lw=0, elinewidth=self.line_width,
                              ms=self.marker_size,
                              alpha=self.alpha,
                              **self.extra_kwargs)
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
                 line_width: float = 1, **kwargs) -> None:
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
            linewidth=self.line_width))


class LineSegment(PlottableData2D):
    """Render a horizontal or vertical line segment centered at a given
    position.
    """
    alpha = 0.5

    def __init__(self, x_values: _Values, y_values: _Values, length: float, vertical: bool = True,
                 line_width: float = 1, **kwargs) -> None:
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
                  linewidth=self.line_width)


class HorizontalBand(PlottableData2D):
    """Colored band surrounding a line function given by the provided x,
    y positions, with positive (up) and negative (down) widths.
    """
    alpha = 0.5
    degradation_band_count = 25
    show_bounding_lines = False

    def __init__(self, x_values: _Values, y_values: _Values, pos_height_values: _Values, neg_height_values: _Values,
                 show_bounding_lines: bool | None = None,
                 degradation_band_count: int | None = None,
                 std_band_add_xmargin: bool = False,
                 **kwargs) -> None:
        # pylint: disable=too-many-arguments
        super().__init__(x_values=x_values, y_values=y_values,
                         extra_kwargs=kwargs)
        self.extra_kwargs["lw"] = 0
        self.pos_height_values = np.array(pos_height_values)
        self.neg_height_values = np.array(neg_height_values)
        self.show_bounding_lines = show_bounding_lines \
            if show_bounding_lines is not None else self.show_bounding_lines
        self.degradation_band_count = degradation_band_count \
            if degradation_band_count is not None \
            else self.degradation_band_count
        self.std_band_add_xmargin = std_band_add_xmargin

    def render(self, axes: _Axes | None = None) -> None:
        # pylint: disable=too-many-locals
        axes = plt if axes is None else axes
        for i in range(self.degradation_band_count):
            band_fraction = i / self.degradation_band_count
            next_band_fraction = (i + 1) / self.degradation_band_count
            band_probability = \
                1 - (norm.cdf(band_fraction) - norm.cdf(-band_fraction))
            band_x_values = np.array(self.x_values)
            band_y_values = np.array(self.y_values)
            pos_height_values = np.array(self.pos_height_values)
            neg_height_values = np.array(self.neg_height_values)
            if self.std_band_add_xmargin:
                new_x_values = []
                new_y_values = []
                new_pos_heights = []
                new_neg_heights = []
                for x_value, y_value, pos_height, neg_height in zip(
                        band_x_values, band_y_values,
                        pos_height_values, neg_height_values):
                    new_x_values.extend([x_value - 0.5, x_value + 0.5])
                    new_y_values.extend([y_value, y_value])
                    new_pos_heights.extend([pos_height, pos_height])
                    new_neg_heights.extend([neg_height, neg_height])
                band_x_values = np.array(new_x_values)
                band_y_values = np.array(new_y_values)
                pos_height_values = np.array(new_pos_heights)
                neg_height_values = np.array(new_neg_heights)

            # Fill top
            axes.fill_between(
                band_x_values,
                band_y_values + pos_height_values * band_fraction,
                band_y_values + pos_height_values * next_band_fraction,
                alpha=self.alpha * band_probability,
                color=self.color, edgecolor=None, facecolor=self.color, lw=0)
            # Fill bottom
            axes.fill_between(
                band_x_values,
                band_y_values - neg_height_values * next_band_fraction,
                band_y_values - neg_height_values * band_fraction,
                alpha=self.alpha * band_probability,
                color=self.color, edgecolor=None, facecolor=self.color, lw=0)

        if self.show_bounding_lines:
            axes.plot(self.x_values, self.y_values + pos_height_values,
                      linewidth=0.5, alpha=0.68 * self.alpha, color=self.color)
            axes.plot(self.x_values, self.y_values - neg_height_values,
                      linewidth=0.5, alpha=0.68 * self.alpha, color=self.color)

        self.render_axis_labels(axes=axes)
        if self.label is not None and self.legend_column_count != 0:
            plt.legend(loc="lower center", bbox_to_anchor=(0.5, 1),
                       ncol=self.legend_column_count, facecolor=(1, 1, 1, 0))


class HorizontalLine(PlottableData2D):
    """Draw a horizontal line across the whole subplot.
    """

    def __init__(self, y_position: float, line_width: float = 1, line_style: LineStyleType = '-', **kwargs) -> None:
        super().__init__(**kwargs, x_values=[0], y_values=[y_position])
        self.y_position = y_position
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        axes.axhline(y=self.y_position, color=self.color,
                     linestyle=self.line_style,
                     lw=self.line_width, alpha=self.alpha)


class VerticalLine(PlottableData2D):
    """Draw a horizontal line across the whole subplot.
    """

    def __init__(self, x_position: float, line_width: float = 1, line_style: LineStyleType = '-', **kwargs) -> None:
        super().__init__(**kwargs, x_values=[x_position], y_values=[0])
        self.x_position = x_position
        self.line_width = line_width
        self.line_style = line_style

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt if axes is None else axes
        axes.axvline(x=self.x_position, color=self.color,
                     linestyle=self.line_style,
                     lw=self.line_width, alpha=self.alpha)


class VerticalLines(PlottableData):
    """Draw several vertical lines, all with the same style, at the given x positions (data coordinates).
    Each one spans the whole height of the subplot, or the part of it between `ymin` and `ymax`
    (fractions of the height of the axes). Several instances with different styles can be given in `extra_plds`.
    """

    def __init__(self, x_positions: Iterable[float], ymin: float = 0, ymax: float = 1, line_width: float = 1,
                 line_style: LineStyleType = "-", color: ColorType | None = "black", alpha: float | None = 1,
                 zorder: float | None = None, **kwargs) -> None:
        """
        :param x_positions: positions of the lines in the x axis, in data units
        :param ymin: where the lines start, as a fraction of the height of the axes (0 is the bottom)
        :param ymax: where the lines end, as a fraction of the height of the axes (1 is the top)
        :param line_width: width of the lines, in points
        :param line_style: any matplotlib line style, e.g., "-", "--", ":" or "-."
        :param color: any matplotlib color
        :param alpha: opacity of the lines, between 0 and 1
        :param zorder: if not None, drawing order in the subplot (higher ones are drawn over lower ones)
        """
        # pylint: disable=too-many-arguments
        super().__init__(color=color, alpha=alpha, **kwargs)
        self.x_positions = list(x_positions)
        self.ymin = ymin
        self.ymax = ymax
        self.line_width = line_width
        self.line_style = line_style
        self.zorder = zorder

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        axes.vlines(self.x_positions, self.ymin, self.ymax, transform=axes.get_xaxis_transform(),
                    colors=self.color, linestyles=self.line_style, linewidths=self.line_width,
                    alpha=self.alpha, **({} if self.zorder is None else dict(zorder=self.zorder)))


class HorizontalLines(PlottableData):
    """Draw several horizontal lines, all with the same style, at the given y positions (data coordinates).
    Each one spans the whole width of the subplot, or the part of it between `xmin` and `xmax`
    (fractions of the width of the axes). See :class:`VerticalLines`.
    """

    def __init__(self, y_positions: Iterable[float], xmin: float = 0, xmax: float = 1, line_width: float = 1,
                 line_style: LineStyleType = "-", color: ColorType | None = "black", alpha: float | None = 1,
                 zorder: float | None = None, **kwargs) -> None:
        """
        :param y_positions: positions of the lines in the y axis, in data units
        :param xmin: where the lines start, as a fraction of the width of the axes (0 is the left)
        :param xmax: where the lines end, as a fraction of the width of the axes (1 is the right)
        :param line_width, line_style, color, alpha, zorder: see :class:`VerticalLines`
        """
        # pylint: disable=too-many-arguments
        super().__init__(color=color, alpha=alpha, **kwargs)
        self.y_positions = list(y_positions)
        self.xmin = xmin
        self.xmax = xmax
        self.line_width = line_width
        self.line_style = line_style
        self.zorder = zorder

    def render(self, axes: _Axes | None = None) -> None:
        axes = plt.gca() if axes is None else axes
        axes.hlines(self.y_positions, self.xmin, self.xmax, transform=axes.get_yaxis_transform(),
                    colors=self.color, linestyles=self.line_style, linewidths=self.line_width,
                    alpha=self.alpha, **({} if self.zorder is None else dict(zorder=self.zorder)))


class AxisTicks(PlottableData):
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
        :param line_width, line_style, color, alpha, zorder: see :class:`VerticalLines`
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


class Histogram2D(PlottableData2D):
    """Represent the result of a 2D histogram.
    See https://matplotlib.org/stable/gallery/color/colormap_reference.html
    """
    # pylint: disable=too-many-instance-attributes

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

    def __init__(self, x_edges: _Values, y_edges: _Values, matrix_values: np.ndarray,
                 color_map: str | Colormap | None = None, colormap_label: str | None = None, vmin: float | None = None,
                 vmax: float | None = None, no_data_color: ColorType = (1, 1, 1, 0),
                 bad_data_color: ColorType = "magenta", **kwargs) -> None:
        """
        :param x_edges: the edges of the histogram along the x axis.
        :param y_edges: the edges of the histogram along the y axis.
        :param matrix_values: values of the histogram (2d array of dimensions
          given by the length of x_edges and y_edges).
        :param no_data_color: color shown in the bins without data (nan values); with the default, they are transparent
        :param bad_data_color: color shown for the values above vmax
        :param vmin: minimum value considered in the histogram
        :param vmax: minimum value considered in the histogram
        :param kwargs: additional parameters passed to the parent class
          initializer
        """
        # pylint: disable=too-many-arguments
        super().__init__(x_values=tuple(x - 0.5 for x in range(len(x_edges))),
                         y_values=tuple(y - 0.5 for y in range(len(y_edges))),
                         **kwargs)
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

        axes_image = axes.imshow(self.matrix_values.swapaxes(0,1), cmap=cmap,
                                 origin=self.origin,
                                 interpolation=self.interpolation,
                                 alpha=self.alpha, aspect=self.aspect,
                                 vmin=self.vmin, vmax=self.vmax)
        if self.show_cmap_bar:
            plt.colorbar(axes_image, label=self.colormap_label,
                         ticks=list(np.linspace(self.vmin, self.vmax, 5))
                         if self.vmin is not None and self.vmax is not None else None,
                         fraction=0.1, ax=axes)
        if self.y_label:
            axes.set_ylabel(self.y_label)

class Table(PlottableData2D):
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


class PlottableDataXYZ(PlottableData):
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
                 show_points: bool = False, **kwargs) -> None:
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
                                        linewidths=self.line_width, alpha=1, negative_linestyles="solid")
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
