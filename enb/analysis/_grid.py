#!/usr/bin/env python3
"""Private: the figure of an :class:`enb.analysis.Grid` (several plots arranged in rows and columns, with one legend
and with the shared axes and labels written once) and of an :class:`enb.analysis.Image` (a grid of one cell).

Each cell with data is an ordinary :class:`enb.analysis.PlotJob`, made by its analyzer, whose data are drawn in one
axes with all the groups together.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/11"

from typing import TYPE_CHECKING
import dataclasses
import os

import numpy as np
import matplotlib
from matplotlib import pyplot as plt

import enb
from enb.analysis import draw

if TYPE_CHECKING:
    from collections.abc import Hashable
    from matplotlib.axes import Axes
    from enb.analysis._plotjob import PlotJob


@dataclasses.dataclass
class GridCell:
    """One cell of a grid: a plot with data (`job`) or a picture (`image`, an array as matplotlib shows it)."""
    row: int
    column: int
    job: PlotJob | None = None
    image: np.ndarray | None = None
    #: Cells of a column with the same x_key share the x axis; cells of a row with the same y_key, the y axis
    x_key: Hashable | None = None
    y_key: Hashable | None = None
    #: True if the groups of the cell come from a group_by (they are in the legend, with one color each)
    grouped: bool = False
    #: Labels given by the user for this cell (None: those of the job)
    x_label: str | None = None
    y_label: str | None = None
    #: Title of a picture (that of a plot is in the configuration of its job)
    title: str | None = None
    #: Function called with the axes of a picture, and elements drawn over it
    modify_axes: object = None
    extra_plds: tuple = ()

    @property
    def kind(self) -> str:
        if self.job is None:
            return "image"
        if draw._has_xyz_data(self.job.pds_by_group_name):  # pylint: disable=protected-access
            return "surface" if any(isinstance(p, draw.SurfaceData) for plds in self.job.pds_by_group_name.values()
                                    for p in plds) else "contour"
        return "plot"


@dataclasses.dataclass
class GridLayout:
    cells: list
    #: Axis labels of the whole grid, given by the user
    x_label: str | None = None
    y_label: str | None = None


def read_image(value: object) -> np.ndarray:
    """The picture in a table cell as the array that matplotlib shows (rows, columns[, channels]).

    :param value: the path of an image file (any format that PIL reads, or an enb `.raw` file with its geometry in the
      name), or a 2D or 3D array indexed like those of enb, [x, y] or [x, y, z] (1, 3 or 4 components).
    """
    # pylint: disable=import-outside-toplevel
    if isinstance(value, (str, os.PathLike)):
        path = os.fspath(value)
        if not os.path.isfile(path):
            raise ValueError(f"There is no image file {path!r}.")
        if path.lower().endswith(".raw"):
            array = np.swapaxes(enb.datasets.load_array_bsq(path), 0, 1)
        else:
            import PIL.Image
            with PIL.Image.open(path) as image:
                if image.mode == "1":
                    image = image.convert("L")
                elif image.mode in ("P", "CMYK", "YCbCr"):
                    image = image.convert("RGBA" if "transparency" in image.info else "RGB")
                elif image.mode == "LA":
                    image = image.convert("RGBA")
                array = np.asarray(image)
    else:
        array = np.asarray(value)
        if array.ndim not in (2, 3) or array.dtype.kind not in "biuf":
            raise ValueError(f"An image is the path of a file or a 2D or 3D array of numbers, not "
                             f"{type(value).__name__} {repr(value)[:80]}.")
        array = np.swapaxes(array, 0, 1)
    if array.ndim == 3 and array.shape[2] == 1:
        array = array[:, :, 0]
    if array.ndim == 3 and array.shape[2] not in (3, 4):
        raise ValueError(f"A picture has 1, 3 or 4 components, not {array.shape[2]}: use a column with the 2D array "
                         f"of the component to show.")
    if array.ndim == 3 and array.dtype != np.uint8:
        # matplotlib takes color images as 8 bit integers or as floats in [0, 1]
        array = array.astype(float)
        finite = array[np.isfinite(array)]
        top = float(finite.max()) if len(finite) else 1.0
        array = np.clip(array / top if top > 1 else array, 0, 1)
    return array


def _draw_image(axes: Axes, array: np.ndarray) -> None:
    kwargs = {}
    if array.ndim == 2:
        finite = array[np.isfinite(array)]
        kwargs = dict(cmap="gray", vmin=0, vmax=255) if array.dtype == np.uint8 else dict(
            cmap="gray", vmin=finite.min() if len(finite) else 0, vmax=finite.max() if len(finite) else 1)
        if array.dtype == bool:
            array = array.astype(np.uint8)
            kwargs.update(vmin=0, vmax=1)
    axes.imshow(array, interpolation="none", **kwargs)
    axes.grid(False)
    axes.minorticks_off()
    axes.set_xticks([])
    axes.set_yticks([])
    for spine in axes.spines.values():
        spine.set_visible(False)


def _figure_size(cells: list[GridCell], row_count: int, column_count: int,
                 fig_width: float | None, fig_height: float | None) -> tuple[tuple[float, float], list[float]]:
    """Size of the figure (inches) and relative heights of its rows. A plot alone has the usual size; in a grid, each
    cell is smaller, and rows of pictures are as tall as their pictures."""
    base_width = fig_width if fig_width is not None else float(
        enb.config.ini.get_key("enb.analysis.Analyzer", "fig_width"))
    base_height = fig_height if fig_height is not None else float(
        enb.config.ini.get_key("enb.analysis.Analyzer", "fig_height"))
    single = len(cells) == 1
    cell_width = base_width if single else 0.7 * base_width
    cell_height = base_height if single else 0.75 * cell_width
    heights = []
    for row in range(row_count):
        in_row = [c for c in cells if c.row == row]
        if in_row and all(c.image is not None for c in in_row):
            aspect = max(c.image.shape[0] / c.image.shape[1] for c in in_row)
            heights.append(cell_width * min(max(aspect, 0.3), 1.5))
        else:
            heights.append(cell_height)
    width = cell_width * column_count
    height = sum(heights)
    # Room for the legend
    if any(c.grouped for c in cells):
        height += 0.4
    return (width, fig_height if fig_height is not None and single else height), heights


def _group_names(cells: list[GridCell]) -> list[str]:
    """The names of the groups of all the grouped cells, in the order in which they are displayed."""
    names, order = {}, {}
    for cell in cells:
        if cell.job is not None and cell.grouped:
            names.update(dict.fromkeys(cell.job.pds_by_group_name))
            order.update(dict.fromkeys(cell.job.group_name_order or ()))
    if not names:
        return []
    order = [name for name in order if name in names]
    return draw._get_sorted_group_names(order or None, names)  # pylint: disable=protected-access


def _draw_plot(axes: Axes, cell: GridCell, names: list[str], colors: dict, path: str) -> list[tuple[str, object]]:
    """Draw the data of a cell in its axes. Return the (group name, axes) pairs drawn."""
    # pylint: disable=protected-access
    job, config = cell.job, cell.job.config
    cell_names = names if cell.grouped else list(job.pds_by_group_name)
    pds = {name: job.pds_by_group_name.get(name, []) for name in cell_names}
    draw._combine_groups(combine_groups=True, legend_position=None, pds_by_group_name=pds,
                         show_legend=config.show_legend and cell.grouped, sorted_group_names=cell_names,
                         y_labels_by_group_name={}, marker_by_group_name=job.marker_by_group_name,
                         vary_line_styles=config.vary_line_styles)
    for plds in pds.values():
        for pld in plds:
            pld.legend_column_count = 0  # the legend is made once, for the whole figure
    tuples = [(name, axes) for name in cell_names]
    plt.sca(axes)
    draw._render_plottable_data(
        color_by_group_name=colors, combine_groups=True, extra_plds=job.extra_plds,
        force_monochrome_group=config.force_monochrome_group, groupname_axis_tuples=tuples, output_plot_path=path,
        pds_by_group_name=pds)
    show_grid, show_subgrid = draw._style_grid_defaults(config.style_list, config.show_grid, config.show_subgrid)
    show_grid = show_grid if show_grid is not None else enb.config.ini.get_key("enb.analysis.Analyzer", "show_grid")
    show_subgrid = show_subgrid if show_subgrid is not None \
        else enb.config.ini.get_key("enb.analysis.Analyzer", "show_subgrid")
    y_min, y_max = draw._get_y_lims(column_properties=job.column_properties, semilog_y=config.semilog_y,
                                    semilog_y_min_bound=config.semilog_y_min_bound, y_max=config.y_max,
                                    y_min=config.y_min)
    x_max_found, x_min_found, y_max_found, y_min_found = draw._get_global_extrema(
        column_properties=job.column_properties, pds_by_group_name=pds)
    plt.sca(axes)
    semilog_y = draw._update_ticks_and_grid(
        column_properties=job.column_properties, combine_groups=True, global_x_max=x_max_found,
        groupname_axis_tuples=tuples, left_y_label=False, semilog_y=config.semilog_y,
        semilog_y_base=config.semilog_y_base, show_grid=show_grid, show_subgrid=show_subgrid,
        sorted_group_names=cell_names, tick_direction=config.tick_direction,
        x_tick_label_angle=config.x_tick_label_angle, x_tick_label_list=job.x_tick_label_list,
        x_tick_list=job.x_tick_list, y_labels_by_group_name={}, y_max=y_max, y_min=y_min,
        y_tick_label_list=job.y_tick_label_list, y_tick_list=job.y_tick_list, grid_alpha=config.grid_alpha,
        subgrid_alpha=config.subgrid_alpha, x_discrete=job.x_discrete, y_discrete=job.y_discrete)
    plt.sca(axes)
    draw._update_axis_limits(
        global_x_max=x_max_found, global_x_min=x_min_found, global_y_max=y_max_found, global_y_min=y_min_found,
        groupname_axis_tuples=tuples, horizontal_margin=config.horizontal_margin, semilog_y=semilog_y,
        vertical_margin=config.vertical_margin, x_max=config.x_max, x_min=config.x_min, y_max=y_max, y_min=y_min)
    return tuples


def _draw_xyz(axes: Axes, cell: GridCell, color: str) -> None:
    """Draw a surface or a contour plot (one group) in the axes of its cell."""
    job, config = cell.job, cell.job.config
    plds = [p for plds in job.pds_by_group_name.values() for p in plds if isinstance(p, draw.PlottableDataXYZ)]
    for pld in plds:
        pld.color = color if pld.color is None else pld.color
        if isinstance(pld, draw.SurfaceData) and pld.color_by_z is None:
            pld.color_by_z = True
        pld.render(axes=axes)
    for pld in job.extra_plds:
        pld.render(axes=axes)
    for values, low, high, apply in (
            ([p.x_values for p in plds], config.x_min, config.x_max, axes.set_xlim),
            ([p.y_values for p in plds], config.y_min, config.y_max, axes.set_ylim)):
        values = np.concatenate([v[np.isfinite(v)] for v in values])
        if len(values):
            low = float(values.min()) if low is None else low
            high = float(values.max()) if high is None else high
            if low != high:
                apply(low, high)
    if cell.kind == "surface":
        axes.set_xlabel(cell.x_label if cell.x_label is not None else job.global_x_label or "")
        axes.set_ylabel(cell.y_label if cell.y_label is not None else job.global_y_label or "")
    else:
        axes.tick_params(which="both", direction=config.tick_direction)
        axes.minorticks_on()
        show_grid, _ = draw._style_grid_defaults(config.style_list, config.show_grid, None)  # pylint: disable=protected-access
        if show_grid:
            axes.grid(which="major", axis="both", alpha=config.grid_alpha)


def _column_grids(fig, cells: dict[tuple[int, int], GridCell], row_count: int, column_count: int,
                  heights: list[float]) -> list:
    """Return the gridspec of each column of the figure, to be indexed by row.

    Cells stacked in a column that share the x axis are next to each other, without its tick labels in between. If some
    column needs room for labels where another one does not, each column is laid out on its own, so that the room of one
    does not separate the cells of the other. Otherwise there is one gridspec, which keeps the rows aligned.
    """
    def shares(row, column):
        above, below = cells.get((row, column)), cells.get((row + 1, column))
        return above is not None and below is not None and above.x_key is not None and above.x_key == below.x_key

    mixed = any(len({shares(row, column) for column in range(column_count)}) > 1 for row in range(row_count - 1))
    if not mixed:
        grid = fig.add_gridspec(row_count, column_count, height_ratios=heights)
        return [[grid[row, column] for row in range(row_count)] for column in range(column_count)]
    columns = fig.add_gridspec(1, column_count)
    result = []
    for column in range(column_count):
        inner = columns[0, column].subgridspec(row_count, 1, height_ratios=heights, hspace=0)
        result.append([inner[row, 0] for row in range(row_count)])
    return result


def _share_axes(cells: dict[tuple[int, int], GridCell], axes: dict[tuple[int, int], Axes]) -> dict[str, set]:
    """Give the same limits to the x axes of the cells of a column with the same x_key, and to the y axes of the cells
    of a row with the same y_key, and hide the tick labels that repeat those of the neighbor. Return, for "x" and "y",
    the positions of the cells whose axis labels repeat as well."""
    hidden = {"x": set(), "y": set()}
    for direction in ("x", "y"):
        together = {}
        for (row, column), cell in cells.items():
            key = getattr(cell, f"{direction}_key")
            if key is not None:
                together.setdefault((column if direction == "x" else row, key), []).append((row, column))
        for positions in together.values():
            if len(positions) < 2:
                continue
            limits = [getattr(axes[p], f"get_{direction}lim")() for p in positions]
            low, high = min(l[0] for l in limits), max(l[1] for l in limits)
            for position in positions[1:]:
                getattr(axes[position], f"share{direction}")(axes[positions[0]])
            getattr(axes[positions[0]], f"set_{direction}lim")(low, high)
            for row, column in positions:
                # x labels go in the lowest cell of a run of neighbors, y labels in the leftmost one
                neighbor = (row + 1, column) if direction == "x" else (row, column - 1)
                if neighbor in positions:
                    hidden[direction].add((row, column))
                    axes[(row, column)].tick_params(axis=direction, which="both", **{
                        "labelbottom" if direction == "x" else "labelleft": False})
    return hidden


def _write_labels(fig, direction: str, cells: dict, axes: dict, hidden: set, grid_label: str | None,
                  row_count: int, column_count: int):
    """Axis labels: each cell has its own, except when a neighbor that shares the axis shows it, and when all the
    labels are the same (or the user gave one for the grid): then it is written once, for the whole figure, and that
    text is returned (else None)."""
    own, texts = {}, {}
    for position, cell in cells.items():
        if cell.kind == "surface":
            continue
        given = getattr(cell, f"{direction}_label")
        if cell.image is not None:
            if given:
                own[position] = given
        elif grid_label is not None:
            if given:
                own[position] = given
        elif position not in hidden:
            text = given if given is not None else getattr(cell.job, f"global_{direction}_label")
            if text:
                texts[position] = text
    # The positions where a label is expected when it is written in the cells
    outer = [(row_count - 1, column) for column in range(column_count)] if direction == "x" \
        else [(row, 0) for row in range(row_count)]
    once = grid_label
    if once is None and len(texts) > 1 and len(set(texts.values())) == 1 and all(p in texts for p in outer):
        once, texts = next(iter(texts.values())), {}
    for position, text in {**texts, **own}.items():
        getattr(axes[position], f"set_{direction}label")(text)
    if not once:
        return None
    # Giving the coordinate along the axis leaves the other one to the layout
    return getattr(fig, f"sup{direction}label")(once, fontsize=matplotlib.rcParams["axes.labelsize"],
                                                **{direction: 0.5})


def _center_labels(fig, labels: dict, cells: dict, axes: dict) -> None:
    """Center the labels of the whole figure on the cells with data, not on the pictures."""
    data = [position for position, cell in cells.items() if cell.image is None]
    if not data or len(data) == len(cells) or not any(labels.values()):
        return
    fig.canvas.draw()
    boxes = [axes[position].get_position() for position in data]
    if labels["x"] is not None:
        labels["x"].set_x((min(box.x0 for box in boxes) + max(box.x1 for box in boxes)) / 2)
    if labels["y"] is not None:
        labels["y"].set_y((min(box.y0 for box in boxes) + max(box.y1 for box in boxes)) / 2)


def render_grid(job: PlotJob) -> None:
    """Draw and save the figure of a job whose `grid` is a :class:`GridLayout`."""
    # pylint: disable=protected-access,too-many-locals
    layout, config = job.grid, job.config
    if config.splits or any(cell.job is not None and cell.job.config.splits for cell in layout.cells):
        raise ValueError("splits are not supported yet in the cells of a Grid.")
    cells = {(cell.row, cell.column): cell for cell in layout.cells}
    row_count = 1 + max(row for row, _ in cells)
    column_count = 1 + max(column for _, column in cells)
    names = _group_names(layout.cells)
    with plt.style.context([]):
        draw._apply_styles(style_list=config.style_list)
        size, heights = _figure_size(layout.cells, row_count, column_count, config.fig_width, config.fig_height)
        fig = plt.figure(figsize=size, layout="constrained")
        column_grids = _column_grids(fig, cells, row_count, column_count, heights)
        colors = draw._get_color_by_group_name(None, names)
        # Data without groups do not get the color of one of the groups
        neutral = "0.35" if names else draw.color_cycle[0]
        axes, drawn = {}, {}
        for position, cell in sorted(cells.items()):
            axes[position] = fig.add_subplot(column_grids[position[1]][position[0]], projection="3d" if cell.kind == "surface" else None)
            if cell.kind == "image":
                _draw_image(axes[position], cell.image)
                for pld in cell.extra_plds:
                    pld.render(axes=axes[position])
            elif cell.kind in ("surface", "contour"):
                _draw_xyz(axes[position], cell, neutral)
            else:
                cell_colors = colors if cell.grouped else dict.fromkeys(cell.job.pds_by_group_name, neutral)
                drawn[position] = _draw_plot(axes[position], cell, names, cell_colors, job.output_path)

        hidden = _share_axes(cells, axes)
        labels = {direction: _write_labels(fig, direction, cells, axes, hidden[direction], grid_label, row_count,
                                           column_count)
                  for direction, grid_label in (("x", layout.x_label), ("y", layout.y_label))}
        fig.align_labels()
        for position, cell in cells.items():
            title = cell.title if cell.job is None else cell.job.config.plot_title
            if title:
                axes[position].set_title(title)

        # One legend, made of the series of the cells that have one (lines are preferred as their sample)
        # (labeled extra elements are listed after the series)
        extras = {p: draw._extra_handles(axes[p]) for p in drawn}
        with_legend = sorted((p for p, cell in cells.items() if p in drawn and (
            cell.grouped and cell.job.config.show_legend or extras[p])), key=lambda p: (not axes[p].lines, p))
        if with_legend:
            entries = len(names) + len({label for found in extras.values() for _, label in found})
            draw._shared_legend(fig, [axes[p] for p in with_legend], names, {name: name for name in names}, None,
                                min(entries, 2 * max(column_count, 1)))

        for position, cell in cells.items():
            modify_axes = cell.modify_axes if cell.job is None else cell.job.config.modify_axes
            if modify_axes is not None:
                modify_axes(axes[position])
        with_r = [position for position in drawn
                  if any(getattr(pld, "show_r", False) for plds in cells[position].job.pds_by_group_name.values()
                         for pld in plds)]
        for position, tuples in drawn.items():
            pds = {name: cells[position].job.pds_by_group_name.get(name, []) for name, _ in tuples}
            draw._annotate_curves(tuples, pds, shared_r=len(with_r) == 1 and cells[position].grouped)
            draw._finish_elements(tuples, pds, cells[position].job.extra_plds)
        for position, cell in cells.items():
            if position not in drawn:
                extra_plds = cell.extra_plds if cell.job is None else cell.job.extra_plds
                pds = {} if cell.job is None else cell.job.pds_by_group_name
                draw._finish_elements([(name, axes[position]) for name in pds] or [(None, axes[position])], pds,
                                      extra_plds)
        _center_labels(fig, labels, cells, axes)

        draw._save_figure(job.output_path, output_formats=config.output_formats, png_dpi=config.png_dpi,
                          deterministic_output=config.deterministic_output)
        plt.close(fig)
