"""Analyzers, which reduce tables into summaries and plot them: the base classes and one module per plot family."""

from .base import (Analyzer, AnalyzerSummary, PlotRequest, WorkerOutcome, render_all, is_family_grouping,
                   get_groupby_str, columnname_to_labels)
from .scalar import ScalarNumericAnalyzer, ScalarNumericSummary
from .two_numeric import TwoNumericAnalyzer, TwoNumericSummary
from .dict_numeric import DictNumericAnalyzer, DictNumericSummary, HistogramKeyBinner
from .colormap import ScalarNumeric2DAnalyzer, ScalarNumeric2DSummary
from .surface import ScalarNumeric3DAnalyzer, ScalarNumeric3DSummary
from .joint import ScalarNumericJointAnalyzer, ScalarNumericJointSummary
from .values import CellValueAnalyzer
