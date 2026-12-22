"""Tables with implicit column definition, computed in parallel and persisted.

A table is a subclass of :class:`Table`: its columns are defined by methods named `column_<name>`, or decorated with
:func:`column_function`; :meth:`Table.get_df` computes the rows that are missing and returns the table as a
DataFrame.
"""

from .table import (Table, SummaryTable, MetaTable, CorruptedTableError, ColumnFailedError, COHORT_COLUMN, NO_COHORT,
                    declared_tables, default_csv_support_path, persistence_folder_of, check_unique_indices,
                    get_all_input_files)
from ._live import report
from ._failures import FailedRow, failed_rows, has_failed_rows, forget_failed_rows
from .columns import (ColumnProperties, column_function, redefines_column, clean_column_name,
                      get_class_that_defined_method)
from .keys import (Sample, get_canonical_key_path, get_canonical_path, indices_to_internal_loc,
                   internal_loc_to_index, normalize_numpy_locs, unpack_index_value)
