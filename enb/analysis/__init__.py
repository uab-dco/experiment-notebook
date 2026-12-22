"""Analysis and plotting of experiment results.

:class:`Analysis` declares the plots (:class:`Scatter`, :class:`Line`, ...) of an experiment; the analyzers
(:mod:`enb.analysis.analyzers`) do the work, and :mod:`enb.analysis.draw` renders the figures with matplotlib.
"""

from .draw import (Element, PlottableData2D, PlottableDataXYZ, LineData, ScatterData, BarData, StepData,
                   ErrorLines, Rectangle, LineSegment, HorizontalBand, HorizontalLine, VerticalLine, AxisTicks,
                   ParetoFront, MatrixData, TableData, SurfaceData, ContourData, Arrow, Text, Callout, Gap, Custom,
                   AxisSplit, render_plds_by_group, render_plds_by_panel, get_available_styles, get_matlab_styles,
                   get_local_styles)
from .analyzers import (Analyzer, AnalyzerSummary, PlotRequest, WorkerOutcome, render_all, is_family_grouping,
                        get_groupby_str, columnname_to_labels, ScalarNumericAnalyzer, ScalarNumericSummary,
                        TwoNumericAnalyzer, TwoNumericSummary, DictNumericAnalyzer, DictNumericSummary,
                        HistogramKeyBinner, ScalarNumeric2DAnalyzer, ScalarNumeric2DSummary, ScalarNumeric3DAnalyzer,
                        ScalarNumeric3DSummary, ScalarNumericJointAnalyzer, ScalarNumericJointSummary,
                        CellValueAnalyzer)
from ._inputs import InputTypeError
from ._plotjob import PlotJob, PlotConfig, FacetConfig, PlotResult, PlotBatchError
from . import _grid
from .latex import LatexColumn, write_latex_table, LATEX_TABLE_STATISTICS
from .plots import (Analysis, PlotSpec, Scatter, Line, Boxplot, Histogram, CDF, MeanBars, Colormap, Surface, Contour,
                    JointTable, Image, Grid, known_plot_options)
