#!/usr/bin/env python3
"""Rewrite a project that uses enb from the old module and class names to the new ones.

    python3 migrate_names.py --dry-run path/to/project   # show the diff and the report, change nothing
    python3 migrate_names.py path/to/project             # rewrite the files

The *.py, *.enbt and *.ini files are rewritten. Folders called persistence, datasets, plots and analysis (data and
results of the experiments), hidden folders and virtual environments are skipped; pass such a folder explicitly if it
holds code. What cannot be rewritten safely is left as it is and listed at the end, as are the rewritten places that
are worth a look. Running it again on a rewritten project changes nothing. Keep the project under version control (or
copy it) before rewriting it.

Only the standard library is needed.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import io
import os
import re
import sys
import tokenize

SKIPPED_FOLDERS = frozenset(("persistence", "datasets", "plots", "analysis", "__pycache__", "node_modules"))
PYTHON_EXTENSIONS = (".py", ".enbt")

#: Where each name of the old modules is now: {old module: {new module: "name old_name=new_name ..."}}
NAMES = {
    "enb._interrupt": {
        "enb.parallel._interrupt": "POOL_TERMINATE_GRACE_SECONDS _worker_sigterm install_excepthook shutdown_pool worker_init",
    },
    "enb._plotjob": {
        "enb.analysis": "FacetConfig PlotBatchError PlotConfig PlotJob PlotResult",
        "enb.analysis._plotjob": "DATA_SIDE_OPTIONS FACET_OPTIONS PlotJobRunner deserialize parallel_render_job serialize",
    },
    "enb._row_context": {
        "enb.tables._row_context": "_CACHE_ATTRIBUTE get_context",
    },
    "enb.aanalysis": {
        "enb.analysis": ("Analyzer AnalyzerSummary DictNumericAnalyzer DictNumericSummary FacetConfig HistogramKeyBinner "
            "LATEX_TABLE_STATISTICS LatexColumn PlotBatchError PlotConfig PlotJob PlotRequest PlotResult "
            "ScalarNumeric2DAnalyzer ScalarNumeric2DSummary ScalarNumeric3DAnalyzer ScalarNumeric3DSummary "
            "ScalarNumericAnalyzer ScalarNumericJointAnalyzer ScalarNumericJointSummary ScalarNumericSummary "
            "TwoNumericAnalyzer TwoNumericSummary WorkerOutcome columnname_to_labels get_groupby_str "
            "is_family_grouping render_all write_latex_table"),
        "enb.analysis._plotjob": "FACET_OPTIONS PlotJobRunner",
        "enb.analysis.analyzers.base": ("AUTO_MAIN_PROCESS_SECONDS CLUSTER_GAP _GroupLevels _REQUEST_ARGUMENTS _analysis_csv_path "
            "_check_render_mode _check_target_column _column_label _column_properties _facet_values _file_safe "
            "_group_avg_tuples _is_finite_number _new_summary _render_mode_str _set_default_axis_limits "
            "_set_default_bar_labels _set_group_row_axis parallel_reduce_and_render"),
        "enb.analysis.latex": "_latex_value",
        "enb.experiments": "TaskFamily",
        "enb.tables": "clean_column_name",
    },
    "enb.atable": {
        "enb.tables": ("ATable=Table COHORT_COLUMN ColumnFailedError ColumnProperties CorruptedTableError MetaTable "
            "NO_COHORT Sample SummaryTable check_unique_indices clean_column_name column_function declared_tables "
            "default_csv_support_path get_all_input_files get_canonical_key_path get_canonical_path "
            "get_class_that_defined_method indices_to_internal_loc internal_loc_to_index normalize_numpy_locs "
            "persistence_folder_of redefines_column unpack_index_value"),
        "enb.tables._chunks": ("AdaptiveChunker MAX_ADAPTIVE_CHUNK_SIZE _FinishedRowSaver _chunk_size_deprecation_warned "
            "_progress_activity get_default_workers iter_chunks resolve_chunking"),
        "enb.tables.keys": "_NUMPY_NUMBER_IN_LOC _key_elements _plain_key_value",
        "enb.tables.table": ("SLOW_STEP_MIN_ROWS _TableRegistry _declared_tables _index_path "
            "_persistence_scope_depths _select_loaded_rows _serialize_row_context _set_cohort_column "
            "_write_row_context_file parallel_compute_one_row parallel_compute_one_row_serialized "
            "with_persistence_scope"),
        "enb.tools": "get_defining_class_name",
    },
    "enb.cli_help": {
        "enb._cli.cli_help": ("DEFAULT_CATEGORY HelpArgumentParser MAX_WIDTH STYLES_ARGUMENT STYLE_ACCENT STYLE_BORDER "
            "STYLE_CATEGORY STYLE_COMMAND STYLE_ERROR STYLE_LABEL STYLE_OPTION STYLE_TEXT action_label box_width "
            "command_screen derived_sections first_sentence main_screen make_console print_box rows_table "
            "show_error show_help subcommands syntax_title"),
    },
    "enb.cluster": {
        "enb.parallel._cluster": ("CONTAINER_PROJECT_DIR Cluster ClusterDefinition ClusterNode DEFAULT_NODE_ENGINE "
            "FORMER_FORMAT_COLUMNS HEAD_WAIT_SECONDS HOME_PREFIX MAX_PARALLEL_SSH MOUNT_WAIT_SECONDS "
            "NODE_OOM_SCORE_ADJ NODE_START_CHECK_SECONDS OPTIONAL_COLUMNS RAY_TOKEN_FILE_NAME "
            "RAY_TOKEN_IN_NODE_CONTAINER RAY_TOKEN_NODE_DIR REQUIRED_COLUMNS RESERVED_PORTS "
            "Raw SFTP_SERVER_CANDIDATES SSHFS_OPTIONS SSH_HELP "
            "STATUS_DIR_IN_CONTAINER UFW_COMMENT _node_from_row "
            "absolute_cluster_option check_node check_ray_ports cluster_csv_path container_name "
            "ensure_image existing_remote_paths filter_summary filters_json install_node_token local_addresses "
            "new_ray_token node_image node_start_command node_token_path "
            "project_key ray_environment ray_ports read_cluster read_cluster_csv remote_command "
            "remove_node_token run run_ssh script_option_value sftp_server_path ssh_command "
            "start_node stop_node ufw_message ufw_rules wait_for_head"),
    },
    "enb.column_encoding": {
        "enb.tables._encoding": ("ColumnEncodingError LITERAL_ALLOWED_GLOBALS PROTOCOL SafeUnpickler VERIFY_ALL_OBJECTS "
            "_LITERAL_CONTAINERS _LITERAL_LEAVES _PlainScalars _csv_literal _error _is_null "
            "_numpy_scalars_to_python csv_text_to_stored decode_cell decode_special_column dict_to_object "
            "encode_cell encode_special_column find_non_literal object_to_dict safe_loads special_kind "
            "stored_to_csv_text"),
    },
    "enb.compression": {
        "enb.compression": ("CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults GeneralLosslessExperiment GenericFilePropertiesTable "
            "LosslessCompressionExperiment"),
    },
    "enb.compression.codec": {
        "enb.compression": ("AbstractCodec CompressionResults DecompressionResults LosslessCodec LossyCodec NearLosslessCodec "
            "PassthroughCodec"),
        "enb.experiments": "ExperimentTask",
    },
    "enb.compression.compression": {
        "enb.compression": ("CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults GeneralLosslessExperiment GenericFilePropertiesTable "
            "LosslessCompressionExperiment"),
    },
    "enb.compression.fits": {
        "enb.compression": "FITSWrapperCodec WrapperCodec",
        "enb.datasets": "FITSVersionTable FilePropertiesTable FileVersionTable astropy_fits",
    },
    "enb.compression.icompression": {
        "enb.compression": ("AbstractCodec CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults FitsWrapperCodec=FITSWrapperCodec GeneralLosslessExperiment "
            "GenericFilePropertiesTable GiciLibHelper JavaWrapperCodec LittleEndianWrapper LosslessCodec "
            "LosslessCompressionExperiment LossyCodec LossyCompressionExperiment NearLosslessCodec "
            "PGMWrapperCodec PNGWrapperCodec PassthroughCodec QuantizationWrapperCodec ReindexWrapper "
            "SpectralAngleTable StructuralSimilarity WrapperCodec"),
        "enb.datasets": "FITSVersionTable dump_array_bsq load_array_bsq",
        "enb.tables": "ColumnProperties column_function",
    },
    "enb.compression.jpg": {
        "enb.datasets": "JPEGCurationTable PNGCurationTable",
    },
    "enb.compression.pgm": {
        "enb.compression": "PAMWrapperCodec PGMWrapperCodec WrapperCodec",
        "enb.datasets": ("PGMCurationTable PNGCurationTable PPMCurationTable read_pam read_pgm read_ppm write_pam write_pgm "
            "write_ppm"),
    },
    "enb.compression.png": {
        "enb.compression": "LosslessCodec PNGCodec PNGWrapperCodec WrapperCodec",
        "enb.datasets": "FileVersionTable PDFToPNG PNGCurationTable pdf_to_png png_to_raw raw_path_to_png render_array_png",
    },
    "enb.compression.tarlite": {
        "enb.compression": "TarliteReader TarliteWriter tarlite_files untarlite_files",
    },
    "enb.compression.wrapper": {
        "enb.compression": ("AbstractCodec CompressionException CompressionResults DecompressionException DecompressionResults "
            "JavaWrapperCodec LittleEndianWrapper NearLosslessCodec QuantizationWrapperCodec ReindexWrapper "
            "WrapperCodec"),
    },
    "enb.declarative": {
        "enb._stages": ("CHECK_ENV CheckStop DEFAULT_DOCUMENTS DOCUMENT_FOLDERS REPORT_MANIFEST_ENV _at_exit _check_stopped "
            "_documents _failed _format_bytes _is_test_runner _lock _project_folder _registry _short_path "
            "_write_report_manifest check_report checklist install is_check_mode report_manifest run_stage "
            "stop_if_checking table_report_lines"),
        "enb.analysis": ("Analysis Bars=MeanBars Boxplot CDF Colormap Contour DictLine=Line Histogram Line PlotSpec Scatter Surface "
            "Table=JointTable known_plot_options"),
        "enb.analysis.plots": ("_FIGURE_OPTIONS_OF_3D _NO_EFFECT _NO_EFFECT_IN_FACETS _NotSent _OPTIONS_OF_THE_FIGURE "
            "_SCALAR_STD_AND_SIZE _SET_BY_THE_PLOT _default_of _did_you_mean _not_sent _safe_equal "
            "_without_function"),
        "enb.datasets": "Cohort Dataset DatasetError declared_datasets",
        "enb.datasets.dataset": "_is_hidden",
    },
    "enb.experiment": {
        "enb.experiments": "Experiment ExperimentTask TaskFamily _new_file_properties_table _target_indices_deprecation_warned",
    },
    "enb.isets": {
        "enb.datasets": ("BILToBSQ BIPToBSQ BandEntropyTable DivisibleSizeVersion FITSVersionTable HistogramFullnessTable1Byte "
            "HistogramFullnessTable2Bytes HistogramFullnessTable4Bytes ImageDistributionTable ImageGeometryTable "
            "ImagePropertiesTable ImageVersionTable PNGCurationTable QuantizedImageVersion ReindexedVersion "
            "SampleDistributionTable dtype_float_tags dtype_integer_tags dtype_tags dump_array dump_array_bil "
            "dump_array_bip dump_array_bsq entropy file_path_to_geometry_dict iproperties_row_to_geometry_tag "
            "iproperties_row_to_numpy_dtype iproperties_row_to_sample_type_tag iproperties_to_name_tag "
            "kl_divergence load_array load_array_bil load_array_bip load_array_bsq mutual_information "
            "raw_path_to_png render_array_png"),
        "enb.datasets.images": "_dtype_tag_regex _file_path_to_datatype_dict",
    },
    "enb.log": {
        "enb._console.log": ("ConsoleLogReporter LogLevel Logger core core_active debug debug_active error error_active get_level "
            "info info_active log logger message message_active report_level_status show_banner verbose "
            "verbose_active warn warn_active"),
    },
    "enb.misc": {
        "enb._misc": ("BootstrapLogger CircularList ExposedProperty RELEASE_GROWTH_FACTOR RELEASE_MIN_RSS_BYTES Singleton "
            "_rss_after_last_release capture_usr1 escape_latex release_free_memory remove_argparse_action "
            "split_camel_case"),
        "enb.tools": "class_to_fqn get_all_subclasses get_defining_class_name get_node_ip get_node_name",
    },
    "enb.parallel": {
        "enb.parallel": ("FallbackFuture ProgressiveGetter fallback_get fallback_get_completed_pending_ids fallback_init "
            "get get_completed_pending_ids init parallel parallel_fix_dill_crash "
            "share shutdown_pool"),
    },
    "enb.parallel_ray": {
        "enb.parallel": "chdir_project_root is_parallel_process is_ray_enabled is_remote_node remote_project_path",
        "enb.parallel._ray": ("CLUSTER_FILTERS_VARIABLE CLUSTER_HEAD_CPUS_VARIABLE "
            "CLUSTER_HEAD_IP_VARIABLE CLUSTER_NODES_VARIABLE COHORT_PREFIX DEFAULT_RAY_TEMP_DIR "
            "GROUP_RESOURCE_AMOUNT GROUP_RESOURCE_DEMAND GROUP_RESOURCE_PREFIX HeadNode LOW_SPACE_FRACTION "
            "LOW_SPACE_GB MANAGED_PROJECT_DIR MAX_FILTERED_NODES NODE_WAIT_SECONDS SPREAD_THRESHOLD_VARIABLE "
            "STALE_SESSION_SECONDS _cohort_files _head_node _put_shared _ray_cli_present "
            "_ray_disabled_warning_issued _ray_present _shared_puts clean_stale_sessions clear_shared_puts "
            "cluster_cpu_count cluster_filters cohort_files dataset_relative_path default_pattern entry_matches "
            "filter_cohorts fix_imports get get_completed_pending_ids group_resources head_start_command init_ray "
            "managed_head_ip nodes_snapshot normalized_pattern not_managed_message parallel_decorator "
            "path_matches row_resources stop_ray wait_until_nodes_joined warn_if_low_space"),
    },
    "enb.persistence_store": {
        "enb.tables._storage": ("BLOCK_CACHE_BYTES COMPRESSION COMPRESSION_LEVEL DEFAULT_BLOCK_ROWS FORMAT_VERSION FSYNC KIND_BINARY "
            "KIND_BOOL KIND_FLOAT KIND_INT KIND_NULL KIND_STRING LEFTOVER_AGE_SECONDS LOCK_NAME MANIFEST_NAME "
            "MAX_BLOCK_BYTES ParquetStore StoreCorruptedError StoreLockedError _ARROW_TYPES _binary_to_csv_text "
            "_identity _is_null_value _log_warning _nan_valid_csv_text _nan_valid_float_array "
            "_nan_valid_text_to_arrow _open_stores _pid_alive _release_all_writers _sigterm_to_exit "
            "_stores_holding_lock _stringify arrow_to_frame cast_array forget_store get_open_store get_store "
            "install_sigterm_exit join_kinds pandas_dtype_name series_to_arrow with_large_types"),
    },
    "enb.plotdata": {
        "enb.analysis": ("AxisTicks BarData ContourData ErrorLines Histogram2D=MatrixData HorizontalBand HorizontalLine HorizontalLines=HorizontalLine "
            "LineData LineSegment ParetoFront PlottableData=Element PlottableData2D PlottableDataXYZ Rectangle "
            "ScatterData StepData SurfaceData Table=TableData VerticalLine VerticalLines=VerticalLine get_available_styles "
            "get_local_styles get_matlab_styles"),
        "enb.analysis.draw": "_LevelFormatter",
    },
    "enb.plugin.installable": {
        "enb.plugins": ("Installable PipInstallError get_installable_by_name import_all_installables install "
            "list_all_installables"),
        "enb.plugins.installable": "InstallableMeta TAG_ALIASES tag_to_description",
    },
    "enb.plugin.plugin": {
        "enb.plugins": "Plugin PluginJava PluginMake",
    },
    "enb.plugin.template": {
        "enb.plugins": "Template",
        "enb.plugins.template": "MetaTemplate",
    },
    "enb.progress": {
        "enb._console.progress": ("ConsoleReporter FITTED_BARS HEAT_STOPS HOST_BARS HOST_NAME_WIDTH MIN_BAR_WIDTH SUMMARY_BARS "
            "TIME_ICON WIDEST_FIGURE _ClassProperty _FlexRenderable _JobsProgressColumn _NodeBlocks "
            "_ProgressColumn _ProgressTextColumn _RowProgressBar _RowProgressColumn _RowView _SeparatorColumn "
            "_TimedPanel _flex_column console_reporter fitted_width format_bytes heat_style host_line "
            "host_name_markup is_progress_enabled labeled_bar segmented_bar summary_line usage_bars"),
    },
    "enb.project": {
        "enb._cli.project": ("BUILD_CACHE_MAX_AGE_DAYS BUILD_HASH_NAME CONTAINER_FILE_NAME CONTAINER_MEMORY_FRACTION "
            "CONTAINER_OOM_SCORE_ADJ CONTAINER_PROJECT_DIR DEFAULT_SYMLINK_SCAN_DEPTH DEPENDENCIES_FILE_NAME "
            "ENB_IMAGE_HISTORY_RE ENB_SOURCE_DIR_NAME ENB_SOURCE_MARKER_NAME ENB_SOURCE_TOP_FILES "
            "FIRST_RUN_MESSAGE FORBIDDEN_MOUNT_ROOTS HARMLESS_BUILD_OUTPUT_RE LOCAL_BUILD_CACHE_ROOT "
            "MAX_SCAN_DIR_ENTRIES MAX_STEP_LINE MAX_SYMLINK_MOUNTS MEMORY_LIMIT_UNAVAILABLE_MESSAGE "
            "NVIDIA_CDI_SPECS NVIDIA_DEVICE NVIDIA_TOOLKIT_MESSAGE PROJECT_DEPENDENCIES_HASH_NAME RUN_DIR_NAME "
            "RUN_ROOT_NAME SCAN_NOTICE_SECONDS SHM_RAM_FRACTION SKIPPED_SCAN_DIRS STAGE_RE STAGE_SELECTOR_RE "
            "STEP_RE _call_with_cluster _copy_enb_source _copy_if_different _create_cluster "
            "_dependencies_file_text _dist_installed _enb_install_info _enb_requirements _enb_source_files "
            "_enb_source_fingerprints _enb_src_fingerprint _engine_output _file_sha256 _is_inside _list_images "
            "_refuse_misplaced_stage _remove_subdirectories _requirements_from_setup _select_by_stage_name "
            "_write_enb_source_marker _write_if_missing _write_project_dependencies_hash add_project_pip_modules "
            "build_inputs_hash build_is_up_to_date clean_all_projects clean_project create_container_definition "
            "default_shm_size_args discard_previous_build find_engine gpu_args host_ram_bytes host_swap_bytes "
            "image_exists image_id image_name list_stages local_build_context local_build_dir manual_requirements "
            "memory_args memory_limit_unavailable_reason merge_dependencies pinned_dependencies "
            "project_run_dir prune_old_build_contexts refresh_enb_source remove_all_images remove_replaced_image "
            "run_build run_commands run_project select_stages short split_run_args stage_name symlink_mounts "
            "sync_project_dependencies touch_stages write_build_hash"),
    },
    "enb.ram_budget": {
        "enb.tables._ram_budget": ("BIG_ROW_BYTES CGROUP_TARGET_FRACTION ESTIMATE_MARGIN EXTRAPOLATION_SCALE FIRST_ROW_ATTRIBUTE "
            "FOOTPRINT_ATTRIBUTE HOST_FLOOR_FRACTION METER_CACHE_SECONDS MIN_QUEUED_ROWS MIN_TYPICAL_SAMPLES "
            "MemoryMeter MemoryModel PEAKS_MARGIN PROBING_ROWS QUEUED_ROWS_PER_WORKER RAMP_SECONDS REPORT_PERIOD "
            "RETAINED_ATTRIBUTE SAMPLER_ATTRIBUTE SAMPLE_AFTER_SECONDS SAMPLE_PERIOD SWAP_HEADROOM_FRACTION "
            "TYPICAL_ATTRIBUTE TYPICAL_RATIO_WEIGHT UNMEASURED_BIG_ROW_SCALE _RowMemorySampler _child_pids "
            "_deprecation_issued _process_memory _read_int _unshared_ram available_ram_bytes "
            "dispatch_within_budget process_tree_memory ray_note_issued result_details result_footprint "
            "run_measured validate_parameters"),
    },
    "enb.render": {
        "enb.analysis": "render_plds_by_group render_plds_by_panel",
        "enb.analysis.draw": ("NO_MARKER_NAMES REMOVED_OPTIONS STYLES_WITH_GRID _adjust_subplot_position _apply_styles "
            "_apply_xkcd_style _combine_groups _draw_grouped_legend _draw_row_clusters _get_color_by_group_name "
            "_get_global_extrema _get_groupname_axis_tuples _get_sorted_group_names _get_y_lims _has_xyz_data "
            "_place_global_y_label _render_plottable_data _render_xyz_figure _save_figure _set_title "
            "_shared_legend _style_grid_defaults _update_axes _update_axis_labels _update_axis_limits "
            "_update_legend_count _update_ticks_and_grid _warned_removed_options _xyz_legend_handles color_cycle "
            "ignore_removed_options line_style_cycle marker_cycle panel_letter panel_title pattern_cycle"),
    },
    "enb.reporting": {
        "enb._console.reporting": ("LogMessage ProgressSnapshot Reporter Reporters Status TableProgress _HostUse _NodesThread _Readings "
            "_USAGE_CACHE_SECONDS _get_node_monitor_class _ray_node_root cpu_usage create_progress "
            "default_reporters emit_log node_sample ram_reserved_fraction system_usage"),
    },
    "enb.sets": {
        "enb.datasets": "FilePropertiesTable FileVersionTable HASH_ALGORITHM",
        "enb.datasets.files": "_is_inside_dir _replace_base_dir options",
        "enb.tables": "get_canonical_path",
    },
    "enb.settings": {
        "enb._console.settings": "Settings _display _lock _relative _shown settings show_once",
    },
    "enb.shared_frame": {
        "enb.parallel": "SharedFrame SharedHandle",
        "enb.parallel._shared_frame": "_FILE_PREFIX _TOKEN_KEY _arrow_column _is_list_of_numbers_column _pid_alive remove_orphaned_files",
    },
    "enb.tcall": {
        "enb.tools": ("InvocationError _check_output_group _kill_group _running_groups get_status_output_time "
            "get_status_output_time_memory kill_running_calls"),
    },
}

#: The module that defines the names that NAMES gives through a package (used when a name is assigned or patched)
DEFINED_IN = {
    "enb._plotjob": {
        "enb.analysis._plotjob": "FacetConfig PlotBatchError PlotConfig PlotJob PlotResult",
    },
    "enb.aanalysis": {
        "enb.analysis._plotjob": "FacetConfig PlotBatchError PlotConfig PlotJob PlotResult",
        "enb.analysis.analyzers.base": ("Analyzer AnalyzerSummary PlotRequest WorkerOutcome columnname_to_labels get_groupby_str "
            "is_family_grouping render_all"),
        "enb.analysis.analyzers.colormap": "ScalarNumeric2DAnalyzer ScalarNumeric2DSummary",
        "enb.analysis.analyzers.dict_numeric": "DictNumericAnalyzer DictNumericSummary HistogramKeyBinner",
        "enb.analysis.analyzers.joint": "ScalarNumericJointAnalyzer ScalarNumericJointSummary",
        "enb.analysis.analyzers.scalar": "ScalarNumericAnalyzer ScalarNumericSummary",
        "enb.analysis.analyzers.surface": "ScalarNumeric3DAnalyzer ScalarNumeric3DSummary",
        "enb.analysis.analyzers.two_numeric": "TwoNumericAnalyzer TwoNumericSummary",
        "enb.analysis.latex": "LATEX_TABLE_STATISTICS LatexColumn write_latex_table",
        "enb.tables.columns": "clean_column_name",
    },
    "enb.atable": {
        "enb._misc": "get_defining_class_name",
        "enb.tables.columns": "ColumnProperties clean_column_name column_function get_class_that_defined_method redefines_column",
        "enb.tables.keys": ("Sample get_canonical_key_path get_canonical_path indices_to_internal_loc internal_loc_to_index "
            "normalize_numpy_locs unpack_index_value"),
        "enb.tables.table": ("ATable=Table COHORT_COLUMN ColumnFailedError CorruptedTableError MetaTable NO_COHORT SummaryTable "
            "check_unique_indices declared_tables default_csv_support_path get_all_input_files "
            "persistence_folder_of"),
    },
    "enb.compression": {
        "enb.compression.experiments": ("CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults GeneralLosslessExperiment GenericFilePropertiesTable "
            "LosslessCompressionExperiment"),
    },
    "enb.compression.codec": {
        "enb.compression.codecs": "AbstractCodec LosslessCodec LossyCodec NearLosslessCodec PassthroughCodec",
        "enb.compression.experiments": "CompressionResults DecompressionResults",
    },
    "enb.compression.compression": {
        "enb.compression.experiments": ("CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults GeneralLosslessExperiment GenericFilePropertiesTable "
            "LosslessCompressionExperiment"),
    },
    "enb.compression.fits": {
        "enb.compression.wrappers": "FITSWrapperCodec WrapperCodec",
        "enb.datasets.files": "FilePropertiesTable FileVersionTable",
        "enb.datasets.formats.fits": "FITSVersionTable astropy_fits",
    },
    "enb.compression.icompression": {
        "enb.compression.codecs": "AbstractCodec LosslessCodec LossyCodec NearLosslessCodec PassthroughCodec",
        "enb.compression.experiments": ("CompressionException CompressionExperiment CompressionResults DecompressionException "
            "DecompressionResults GeneralLosslessExperiment GenericFilePropertiesTable "
            "LosslessCompressionExperiment LossyCompressionExperiment"),
        "enb.compression.metrics": "SpectralAngleTable StructuralSimilarity",
        "enb.compression.wrappers": ("FitsWrapperCodec=FITSWrapperCodec GiciLibHelper JavaWrapperCodec LittleEndianWrapper PGMWrapperCodec "
            "PNGWrapperCodec QuantizationWrapperCodec ReindexWrapper WrapperCodec"),
        "enb.datasets.formats.fits": "FITSVersionTable",
        "enb.datasets.images": "dump_array_bsq load_array_bsq",
        "enb.tables.columns": "ColumnProperties column_function",
    },
    "enb.compression.jpg": {
        "enb.datasets.formats.jpg": "JPEGCurationTable",
        "enb.datasets.formats.png": "PNGCurationTable",
    },
    "enb.compression.pgm": {
        "enb.compression.wrappers": "PAMWrapperCodec PGMWrapperCodec WrapperCodec",
        "enb.datasets.formats.pgm": "PGMCurationTable PPMCurationTable read_pam read_pgm read_ppm write_pam write_pgm write_ppm",
        "enb.datasets.formats.png": "PNGCurationTable",
    },
    "enb.compression.png": {
        "enb.compression.codecs": "LosslessCodec",
        "enb.compression.wrappers": "PNGCodec PNGWrapperCodec WrapperCodec",
        "enb.datasets.files": "FileVersionTable",
        "enb.datasets.formats.png": "PDFToPNG PNGCurationTable pdf_to_png png_to_raw raw_path_to_png render_array_png",
    },
    "enb.compression.tarlite": {
        "enb.compression.tarlite": "TarliteReader TarliteWriter tarlite_files untarlite_files",
    },
    "enb.compression.wrapper": {
        "enb.compression.codecs": "AbstractCodec NearLosslessCodec",
        "enb.compression.experiments": "CompressionException CompressionResults DecompressionException DecompressionResults",
        "enb.compression.wrappers": "JavaWrapperCodec LittleEndianWrapper QuantizationWrapperCodec ReindexWrapper WrapperCodec",
    },
    "enb.declarative": {
        "enb.analysis.plots": ("Analysis Bars=MeanBars Boxplot CDF Colormap Contour DictLine=Line Histogram Line PlotSpec Scatter Surface "
            "Table=JointTable known_plot_options"),
        "enb.datasets.dataset": "Cohort Dataset DatasetError declared_datasets",
    },
    "enb.isets": {
        "enb.datasets.formats.fits": "FITSVersionTable",
        "enb.datasets.formats.png": "PNGCurationTable raw_path_to_png render_array_png",
        "enb.datasets.images": ("BandEntropyTable HistogramFullnessTable1Byte HistogramFullnessTable2Bytes "
            "HistogramFullnessTable4Bytes ImageDistributionTable ImageGeometryTable ImagePropertiesTable "
            "SampleDistributionTable dtype_float_tags dtype_integer_tags dtype_tags dump_array dump_array_bil "
            "dump_array_bip dump_array_bsq entropy file_path_to_geometry_dict iproperties_row_to_geometry_tag "
            "iproperties_row_to_numpy_dtype iproperties_row_to_sample_type_tag iproperties_to_name_tag "
            "kl_divergence load_array load_array_bil load_array_bip load_array_bsq mutual_information"),
        "enb.datasets.versions": "BILToBSQ BIPToBSQ DivisibleSizeVersion ImageVersionTable QuantizedImageVersion ReindexedVersion",
    },
    "enb.misc": {
        "enb._misc": "class_to_fqn get_all_subclasses get_defining_class_name get_node_ip get_node_name",
    },
    "enb.parallel_ray": {
        "enb.parallel._ray": "chdir_project_root is_parallel_process is_ray_enabled is_remote_node remote_project_path",
    },
    "enb.plotdata": {
        "enb.analysis.draw": ("AxisTicks BarData ContourData ErrorLines Histogram2D=MatrixData HorizontalBand HorizontalLine HorizontalLines=HorizontalLine "
            "LineData LineSegment ParetoFront PlottableData=Element PlottableData2D PlottableDataXYZ Rectangle "
            "ScatterData StepData SurfaceData Table=TableData VerticalLine VerticalLines=VerticalLine get_available_styles "
            "get_local_styles get_matlab_styles"),
    },
    "enb.plugin.installable": {
        "enb.plugins.installable": ("Installable PipInstallError get_installable_by_name import_all_installables install "
            "list_all_installables"),
    },
    "enb.plugin.plugin": {
        "enb.plugins.plugin": "Plugin PluginJava PluginMake",
    },
    "enb.plugin.template": {
        "enb.plugins.template": "Template",
    },
    "enb.render": {
        "enb.analysis.draw": "render_plds_by_group render_plds_by_panel",
    },
    "enb.sets": {
        "enb.datasets.files": "FilePropertiesTable FileVersionTable HASH_ALGORITHM",
        "enb.tables.keys": "get_canonical_path",
    },
    "enb.shared_frame": {
        "enb.parallel._shared_frame": "SharedFrame SharedHandle",
    },
}

#: Names of the plots and of their elements that changed, in the modules of RENAMED_IN
RENAMED = {"Bars": "MeanBars", "DictLine": "Line", "PlottableData": "Element", "Histogram2D": "MatrixData",
           "HorizontalLines": "HorizontalLine", "VerticalLines": "VerticalLine"}
RENAMED_IN = ("enb.analysis", "enb.analysis.draw", "enb.analysis.plots")

#: Elements of several lines that are now elements of one or several: they were black by default
PLURAL_LINES = {"HorizontalLines": "y_positions", "VerticalLines": "x_positions"}

#: What `enb.<name>` gave for these names: modules of enb.compression
TOP_MODULES = {name: f"enb.compression.{name}" for name in ("icompression", "fits", "png", "jpg", "pgm", "tarlite")}

#: Kinds of plot whose modify= parameter was removed
PLOT_KINDS = frozenset(("Scatter", "Line", "DictLine", "Boxplot", "Histogram", "CDF", "Bars", "MeanBars", "Colormap",
                        "Surface", "Contour", "JointTable", "Image"))

#: Plot kinds that `enb` exported (`Table`, which is now the table class, is handled apart)
TOP_PLOT_KINDS = frozenset(("Scatter", "Line", "DictLine", "Boxplot", "Histogram", "CDF", "Bars", "Colormap",
                            "Surface", "Contour"))

#: What replaces an old module that is used as an object (when it is not the only module of NAMES)
MODULE_OBJECTS = {
    "enb.atable": "enb.tables", "enb.aanalysis": "enb.analysis", "enb.declarative": "enb.analysis",
    "enb.plotdata": "enb.analysis", "enb.render": "enb.analysis.draw", "enb._plotjob": "enb.analysis._plotjob",
    "enb.sets": "enb.datasets", "enb.isets": "enb.datasets", "enb.experiment": "enb.experiments",
    "enb.compression.codec": "enb.compression", "enb.compression.compression": "enb.compression",
    "enb.compression.icompression": "enb.compression", "enb.compression.wrapper": "enb.compression.wrappers",
    "enb.compression.tarlite": "enb.compression.tarlite",
    "enb.compression.png": "enb.datasets.formats.png", "enb.compression.pgm": "enb.datasets.formats.pgm",
    "enb.compression.fits": "enb.datasets.formats.fits", "enb.compression.jpg": "enb.datasets.formats.jpg",
    "enb.misc": "enb.tools", "enb.tcall": "enb.tools", "enb.parallel_ray": "enb.parallel", "enb.log": "enb.logger",
    "enb.plugin": "enb.plugins", "enb.plugin.installable": "enb.plugins.installable",
    "enb.plugin.plugin": "enb.plugins.plugin", "enb.plugin.template": "enb.plugins.template",
}

#: Names of the old module enb.log that were methods of the logger
LOGGER_METHODS = frozenset(("get_level", "log", "core", "error", "warn", "message", "verbose", "info", "debug",
                            "core_active", "error_active", "warn_active", "message_active", "verbose_active",
                            "info_active", "debug_active", "show_banner", "report_level_status"))

#: Old modules whose names that are not listed in NAMES are still where they were
UNCHANGED_PACKAGES = frozenset(("enb.compression", "enb.parallel"))

#: The module that has the code of an old module, for the names that the latter imported (e.g. to patch them in a test)
MAIN_MODULES = {
    "enb.atable": "enb.tables.table", "enb.aanalysis": "enb.analysis.analyzers.base",
    "enb.cluster": "enb.parallel._cluster", "enb.log": "enb._console.log", "enb.parallel_ray": "enb.parallel._ray",
    "enb.persistence_store": "enb.tables._storage", "enb.plugin.installable": "enb.plugins.installable",
    "enb.progress": "enb._console.progress", "enb.project": "enb._cli.project",
    "enb.ram_budget": "enb.tables._ram_budget", "enb.reporting": "enb._console.reporting",
    "enb.shared_frame": "enb.parallel._shared_frame", "enb.tcall": "enb.tools",
    "enb.sets": "enb.datasets.files", "enb.isets": "enb.datasets.images", "enb.experiment": "enb.experiments",
    "enb.declarative": "enb.analysis.plots", "enb.plotdata": "enb.analysis.draw", "enb.render": "enb.analysis.draw",
    "enb.compression.wrapper": "enb.compression.wrappers", "enb.plugin.plugin": "enb.plugins.plugin",
    "enb.plugin.template": "enb.plugins.template",
}
IMPORTED_BY_MODULES = frozenset(("enb", "options", "logger", "os", "sys", "time", "shutil", "subprocess", "socket",
                                 "np", "pd", "pq", "psutil", "ray", "rich", "dill", "math", "re", "tempfile", "plt"))

#: Modules that `import enb` does not load: code that uses them needs to import them
LAZY_MODULES = ("enb._cli.cli_help", "enb._cli.project", "enb.parallel._cluster", "enb.tables._row_context")

#: Names that `enb` exports itself
SHORTCUTS = {"enb.tables.Table": "enb.Table", "enb.experiments.Experiment": "enb.Experiment",
             "enb.datasets.Dataset": "enb.Dataset", "enb.analysis.Analysis": "enb.Analysis",
             "enb.analysis.plots.Analysis": "enb.Analysis", "enb.datasets.dataset.Dataset": "enb.Dataset",
             "enb._stages.run_stage": "enb.run_stage"}

#: New names of the sections of the .ini files
INI_SECTIONS = {"enb.log.Logger": "enb.logger", "enb.progress.ConsoleReporter": "enb.progress"}
INI_PREFIXES = {"enb.aanalysis.": "enb.analysis."}

#: Strings that are valid as they are (they are also names of .ini sections)
UNCHANGED_STRINGS = frozenset(("enb.progress", "enb.logger", "enb.settings"))

DOTTED = re.compile(r"(?<![\w./\\-])enb(?:\.[A-Za-z_]\w*)+")


def _parse_table(table: dict) -> dict[str, dict[str, tuple[str, str]]]:
    """{old module: {old name: (new module, new name)}} from NAMES or DEFINED_IN."""
    result = {}
    for old_module, groups in table.items():
        entries = result[old_module] = {}
        for new_module, names in groups.items():
            for item in names.split():
                old_name, _, new_name = item.partition("=")
                entries[old_name] = (new_module, new_name or old_name)
    return result


NEW_PLACES = _parse_table(NAMES)
DEFINITIONS = _parse_table(DEFINED_IN)
OLD_MODULES = frozenset(NEW_PLACES) | {"enb.plugin"}


def _is_private(path: str) -> bool:
    return any(part.startswith("_") and not part.startswith("__") for part in path.split("."))


def _renamed(path: str) -> str:
    """The path with the present name of a plot or element that was renamed."""
    for module in RENAMED_IN:
        if path.startswith(module + "."):
            name, dot, tail = path[len(module) + 1:].partition(".")
            if name in RENAMED:
                return f"{module}.{RENAMED[name]}{dot}{tail}"
    return path


def resolve(path: str, assigned: bool = False) -> tuple[str, str | None] | None:
    """The new form of an old dotted path that starts with `enb.`, and a remark about it (or None). Return None if the
    path is not an old one.

    :param assigned: True if the path is assigned or patched: the module that defines the name is then needed.
    """
    result = _resolve_modules(path, assigned)
    if result is not None:
        return _renamed(result[0]), result[1]
    renamed = _renamed(path)
    return None if renamed == path else (renamed, None)


def _resolve_modules(path: str, assigned: bool) -> tuple[str, str | None] | None:
    """resolve() for the names that moved from one module to another."""
    parts = path.split(".")
    if len(parts) < 2 or parts[0] != "enb":
        return None
    if parts[1] in TOP_MODULES:
        parts = TOP_MODULES[parts[1]].split(".") + parts[2:]
    elif parts[1] in TOP_PLOT_KINDS:
        return ".".join(["enb", "analysis"] + parts[1:]), None
    for length in range(len(parts), 1, -1):
        module = ".".join(parts[:length])
        if module in OLD_MODULES and module != "enb.settings":
            break
    else:
        return None
    rest = parts[length:]

    def finish(new_path: str, remark: str | None = None) -> tuple[str, str | None] | None:
        if remark is None and _is_private(new_path) and not _is_private(path):
            remark = f"{path} is private now ({new_path}): it may change without notice"
            if new_path.startswith("enb.tables._storage"):
                remark += "; Table.load_saved_df(keys=..., columns=...) loads chosen rows and columns"
        return None if new_path == path else (new_path, remark)

    if not rest:
        new_modules = list(NEW_PLACES.get(module, {}).values())
        target = MODULE_OBJECTS.get(module) or (new_modules[0][0] if new_modules else module)
        result = finish(target)
        if result and module in ("enb.parallel", "enb.compression"):
            return None
        return result and (result[0], result[1] or f"the module {path} is used as an object: check that "
                                                      f"{result[0]} has what is needed from it")
    name, tail = rest[0], rest[1:]
    if module == "enb.plugin":
        return finish(".".join(["enb", "plugins"] + rest))
    if module == "enb.log" and (name in LOGGER_METHODS or name == "logger"):
        return finish(".".join(["enb", "logger"] + ([] if name == "logger" else [name]) + tail))
    if module == "enb.parallel_ray" and name == "init_ray":
        return finish(".".join(["enb", "parallel", "init"] + tail),
                      "init_ray() became enb.parallel.init(), which only starts ray if it is enabled")
    if name not in NEW_PLACES.get(module, {}):
        if (name in IMPORTED_BY_MODULES or assigned) and module in MAIN_MODULES:
            return finish(".".join([MAIN_MODULES[module]] + rest))
        if module in UNCHANGED_PACKAGES:
            return None
        return path, f"{path}: {name!r} is not a known name of the old module {module}; not rewritten"
    new_module, new_name = (DEFINITIONS.get(module, {}) if assigned else {}).get(name) or NEW_PLACES[module][name]
    new_path = f"{new_module}.{new_name}"
    if not assigned:
        new_path = SHORTCUTS.get(new_path, new_path)
    return finish(".".join([new_path] + tail))


def rewrite_ini_section(section: str) -> str | None:
    """The new name of an .ini section, or None if it did not change."""
    if section in INI_SECTIONS:
        return INI_SECTIONS[section]
    for old_prefix, new_prefix in INI_PREFIXES.items():
        if section.startswith(old_prefix):
            return new_prefix + section[len(old_prefix):]
    return None


def rewrite_text(text: str) -> str:
    """Rewrite the old dotted paths found in a comment or a string."""

    def replace(match: re.Match) -> str:
        path = match.group(0)
        section = rewrite_ini_section(path)
        if section is not None:
            return section
        if path in UNCHANGED_STRINGS or path.endswith((".ini", ".py", ".html", ".rst", ".csv")):
            return path
        result = resolve(path)
        return result[0] if result else path

    return DOTTED.sub(replace, text)


def _is_plot_call(node: ast.AST | None, chain: ast.AST) -> bool:
    """True if `node` is a call of `chain` with the arguments of the old plot kind Table (three columns)."""
    return isinstance(node, ast.Call) and node.func is chain \
        and (len(node.args) == 3 or any(isinstance(a, ast.Starred) for a in node.args))


def _chain(node: ast.AST) -> list[str] | None:
    """['a', 'b', 'c'] for the expression a.b.c, or None if it is not a chain of names."""
    names = []
    while isinstance(node, ast.Attribute):
        names.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    names.append(node.id)
    return names[::-1]


class PythonRewriter:
    """Rewrite one python source."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.tree = ast.parse(source)
        self.data = source.encode("utf-8")
        self.line_starts = [0]
        for line in self.data.split(b"\n"):
            self.line_starts.append(self.line_starts[-1] + len(line) + 1)
        #: (start, end, new text), in bytes of the utf-8 source
        self.edits: list[tuple[int, int, str]] = []
        self.remarks: list[tuple[int, str]] = []
        self.parents = {child: parent for parent in ast.walk(self.tree) for child in ast.iter_child_nodes(parent)}
        #: Local name -> the old module (or "enb") it is bound to
        self.aliases: dict[str, str] = {}
        #: Those of the aliases whose import statement stays
        self.kept_aliases: set[str] = set()
        #: True if some rewritten statement imports enb inside a block or a function
        self.nested_import_enb = False
        #: Modules of LAZY_MODULES that the rewritten code uses
        self.lazy_needed: set[str] = set()
        #: Local names to be renamed: {old: new}
        self.renames: dict[str, str] = {}
        #: Local name of an imported element of several lines -> its former name
        self.plural_lines: dict[str, str] = {}
        #: Names imported from enb (local names)
        self.imported: dict[str, str] = {}
        self.needs_enb = False
        self.enb_name = None

    # -- helpers ---------------------------------------------------------------------------------------------------

    def span(self, node: ast.AST) -> tuple[int, int]:
        return (self.line_starts[node.lineno - 1] + node.col_offset,
                self.line_starts[node.end_lineno - 1] + node.end_col_offset)

    def text_of(self, node: ast.AST) -> str:
        start, end = self.span(node)
        return self.data[start:end].decode("utf-8", "replace")

    def remark(self, node: ast.AST, message: str) -> None:
        self.remarks.append((node.lineno, message))

    def bound_names(self) -> set[str]:
        """Names that the file defines or assigns."""
        names = set()
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                names.add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.arg):
                names.add(node.arg)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                names.update(a.asname or a.name.split(".")[0] for a in node.names)
        return names

    def is_shadowed(self, node: ast.AST, name: str) -> bool:
        """True if a function around node binds `name` itself."""
        while node in self.parents:
            node = self.parents[node]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                arguments = node.args
                if any(a is not None and a.arg == name for a in arguments.posonlyargs + arguments.args
                       + arguments.kwonlyargs + [arguments.vararg, arguments.kwarg]):
                    return True
                if any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id == name
                       for n in ast.walk(node)):
                    return True
        return False

    def calls_name_as_plot_kind(self, name: str) -> bool:
        return any(isinstance(n, ast.Name) and n.id == name and _is_plot_call(self.parents.get(n), n)
                   for n in ast.walk(self.tree))

    # -- imports ---------------------------------------------------------------------------------------------------

    def rewrite_imports(self) -> None:
        top_level = set(self.tree.body)
        self.has_import_enb = any(isinstance(n, ast.Import) and any(a.name == "enb" and not a.asname for a in n.names)
                                  for n in self.tree.body)
        used = self.bound_names()
        nodes = sorted((n for n in ast.walk(self.tree) if isinstance(n, (ast.Import, ast.ImportFrom))),
                       key=lambda n: (n.lineno, n.col_offset))
        emitted_import_enb = self.has_import_enb
        # A module-level statement that becomes `import enb` also serves the nested ones
        self.has_import_enb = self.has_import_enb or any(
            n in top_level and "import enb" in (self.import_statements(n) if isinstance(n, ast.Import)
                                                else self.from_statements(n, used))[0] for n in nodes)
        self.aliases, self.kept_aliases, self.renames, self.remarks, self.needs_enb = {}, set(), {}, [], False
        self.plural_lines, self.imported = {}, {}
        for node in nodes:
            if isinstance(node, ast.Import):
                statements, changed = self.import_statements(node)
            else:
                statements, changed = self.from_statements(node, used)
            if not changed:
                continue
            if node in top_level:
                kept = []
                for statement in statements:
                    if statement == "import enb":
                        if emitted_import_enb:
                            continue
                        emitted_import_enb = self.has_import_enb = True
                    kept.append(statement)
                statements = kept
            elif "import enb" in statements:
                if self.has_import_enb:
                    statements = [s for s in statements if s != "import enb"]
                else:
                    self.nested_import_enb = True
            start, end = self.span(node)
            line_start = self.line_starts[node.lineno - 1]
            indent = self.data[line_start:start].decode("utf-8")
            if "#" in self.data[start:end].decode("utf-8"):
                self.remark(node, "the comments inside this import statement were removed")
            if indent.strip():
                new = "; ".join(statements) or "pass"
            elif statements:
                new = ("\n" + indent).join(statements)
            elif node in top_level or len(getattr(self.parents[node], "body", [])) > 1 \
                    and node in self.parents[node].body:
                # The whole line goes, with its newline
                new, start = "", line_start
                end_of_line = self.data.find(b"\n", end)
                if end_of_line >= 0 and not self.data[end:end_of_line].strip():
                    end = end_of_line + 1
            else:
                new = "pass"
            self.edits.append((start, end, new))

    def import_statements(self, node: ast.Import) -> tuple[list[str], bool]:
        statements, changed = [], False
        for alias in node.names:
            name, asname = alias.name, alias.asname
            if name == "enb":
                self.enb_name = self.enb_name or asname or "enb"
                self.aliases[asname or "enb"] = "enb"
            old = name.startswith("enb.") and (name in OLD_MODULES or name == "enb.settings") \
                and not (name in UNCHANGED_PACKAGES)
            if name in RENAMED_IN and asname:
                self.aliases[asname] = name
                self.kept_aliases.add(asname)
            if not old:
                statements.append(f"import {name}" + (f" as {asname}" if asname else ""))
                continue
            changed = True
            if asname:
                self.aliases[asname] = name
                self.needs_enb = True
            statements.append("import enb")
        return list(dict.fromkeys(statements)), changed

    def from_statements(self, node: ast.ImportFrom, used: set[str]) -> tuple[list[str], bool]:
        module = node.module or ""
        if node.level or not (module == "enb" or module.startswith("enb.")):
            return [], False
        parts = module.split(".")
        if len(parts) > 1 and parts[1] in TOP_MODULES:
            module = ".".join(TOP_MODULES[parts[1]].split(".") + parts[2:])
        groups: dict[str, list[str]] = {}
        statements, changed = [], module != node.module
        for alias in node.names:
            name, asname = alias.name, alias.asname
            local = asname or name
            full = f"{module}.{name}"
            if name == "*":
                target = MODULE_OBJECTS.get(module, module)
                if target != module:
                    changed = True
                    self.remark(node, f"star import of {module}: now from {target}, check that nothing is missing")
                groups.setdefault(target, []).append("*")
                continue
            if module == "enb" and name in TOP_MODULES:
                full = TOP_MODULES[name]
            if module == "enb" and name == "settings":
                groups.setdefault("enb", []).append(local if local == name else f"{name} as {local}")
                continue
            # A package that stays: it is still the way to reach its former modules (or renamed names)
            if full in UNCHANGED_PACKAGES or full in RENAMED_IN:
                self.aliases[local] = full
                self.kept_aliases.add(local)
            # A module of the old layout
            if full in OLD_MODULES and full not in UNCHANGED_PACKAGES:
                changed = True
                self.aliases[local] = full
                self.needs_enb = True
                statements.append("import enb")
                continue
            new_module, new_name = module, name
            if module == "enb":
                if name in TOP_PLOT_KINDS:
                    new_module = "enb.analysis"
                elif name == "Table":
                    if self.calls_name_as_plot_kind(local):
                        new_module, new_name = "enb.analysis", "JointTable"
                    elif not any(isinstance(base, ast.Name) and base.id == local
                                 for n in ast.walk(self.tree) if isinstance(n, ast.ClassDef) for base in n.bases):
                        self.remark(node, "enb.Table is now the table class; the plot kind of the same name is "
                                          "enb.analysis.JointTable")
            elif module == "enb.settings":
                new_module = "enb"
            elif module == "enb.log" and (name == "logger" or name in LOGGER_METHODS):
                if name == "logger":
                    new_module = "enb"
                else:
                    changed = True
                    self.aliases[local] = full
                    self.needs_enb = True
                    statements.append("import enb")
                    continue
            elif module in OLD_MODULES:
                result = resolve(full)
                if result is not None:
                    target, remark = result
                    if remark:
                        self.remark(node, remark)
                    if target == "enb.parallel.init" and name == "init_ray":
                        new_module, new_name = "enb.parallel", "init"
                    elif target != full:
                        if target.startswith("enb.") and target.count(".") == 1:
                            new_module, new_name = "enb", target.split(".")[1]
                        else:
                            new_module, _, new_name = target.rpartition(".")
                        # `from` imports take the name from its public package, not from the `enb` shortcut
                        if f"{new_module}.{new_name}" in SHORTCUTS.values():
                            new_module, new_name = NEW_PLACES[module][name]
            new_name = _renamed(f"{new_module}.{new_name}").rsplit(".", 1)[1]
            changed = changed or (new_module, new_name) != (module, name)
            self.imported[local] = name
            if name in PLURAL_LINES:
                self.plural_lines[local] = name
            if new_name != name and not asname:
                if new_name in used or new_name in self.renames.values():
                    self.remark(node, f"{name} is now {new_name}, which this file already uses: it is imported as {name}")
                else:
                    self.renames[name] = new_name
                    local = new_name
            groups.setdefault(new_module, []).append(new_name if local == new_name else f"{new_name} as {local}")
        for new_module, names in groups.items():
            statement = f"from {new_module} import {', '.join(names)}"
            if len(statement) > 110:
                statement = f"from {new_module} import ({', '.join(names)})"
            statements.append(statement)
        return list(dict.fromkeys(statements)), changed

    # -- uses ------------------------------------------------------------------------------------------------------

    def replace_node(self, node: ast.AST, names: list[str], new_path: str) -> None:
        """Replace the source of a chain of names by new_path, which starts with `enb`."""
        found = re.sub(r"[\s()\\]", "", self.text_of(node))
        if found != ".".join(names):
            self.remark(node, f"{'.'.join(names)} should become {new_path}: rewrite it by hand")
            return
        if names[0] in self.aliases and self.aliases[names[0]] == "enb":
            root = names[0]
        else:
            root = self.enb_name or "enb"
            self.needs_enb = True
        start, end = self.span(node)
        self.edits.append((start, end, root + new_path[3:]))
        self.lazy_needed.update(m for m in LAZY_MODULES if new_path == m or new_path.startswith(m + "."))
        if root == "enb":
            self.drop_later_local_imports(node)

    def drop_later_local_imports(self, use: ast.AST) -> None:
        """A function that has `import enb` of its own cannot use `enb` before it: remove such an import if it comes
        after a rewritten use, and have the module import enb."""
        function = use
        while function in self.parents:
            function = self.parents[function]
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Import) and node.lineno > use.lineno and len(node.names) == 1 \
                        and node.names[0].name == "enb" and not node.names[0].asname:
                    parent = self.parents[node]
                    line_start = self.line_starts[node.lineno - 1]
                    start, end = self.span(node)
                    if len(getattr(parent, "body", [])) > 1 and node in parent.body \
                            and not self.data[line_start:start].strip():
                        self.edits.append((line_start, self.line_starts[node.lineno], ""))
                    else:
                        self.edits.append((start, end, "pass"))
                    self.needs_enb = True

    def rewrite_uses(self) -> None:
        handled = set()
        # patch.object(module, "name"), setattr(module, "name", value): the module that defines the name is needed
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Call) and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) \
                    and isinstance(node.args[1].value, str):
                function = _chain(node.func) or []
                if function[-2:] != ["patch", "object"] and function[-1:] not in (["setattr"], ["delattr"]):
                    continue
                names = _chain(node.args[0])
                if not names or names[0] not in self.aliases and names[0] != "enb":
                    continue
                old = ".".join([self.aliases.get(names[0], "enb")] + names[1:])
                result = resolve(f"{old}.{node.args[1].value}", assigned=True)
                if result is None or result[0] == f"{old}.{node.args[1].value}":
                    continue
                new_module, _, new_name = result[0].rpartition(".")
                if new_name != node.args[1].value:
                    self.remark(node, f"{old}.{node.args[1].value} is now {result[0]}: rewrite it by hand")
                    continue
                self.replace_node(node.args[0], names, new_module)
                handled.update(ast.walk(node.args[0]))

        for node in ast.walk(self.tree):
            if node in handled or not isinstance(node, (ast.Attribute, ast.Name)):
                continue
            if isinstance(self.parents.get(node), ast.Attribute):
                continue
            names = _chain(node)
            if names is None:
                continue
            root = names[0]
            if root not in self.aliases and root != "enb":
                if isinstance(node, ast.Name) and root in self.renames:
                    start, end = self.span(node)
                    self.edits.append((start, end, self.renames[root]))
                elif root in self.renames:
                    base = node
                    while isinstance(base, ast.Attribute):
                        base = base.value
                    start, end = self.span(base)
                    self.edits.append((start, end, self.renames[root]))
                continue
            if self.is_shadowed(node, root):
                continue
            if isinstance(node, ast.Name) and (root not in self.aliases or self.aliases[root] == "enb"):
                continue
            old = ".".join([self.aliases.get(root, "enb")] + names[1:])
            assigned = isinstance(node.ctx, (ast.Store, ast.Del))
            if old == "enb.Table":
                if _is_plot_call(self.parents.get(node), node):
                    self.replace_node(node, names, "enb.analysis.JointTable")
                elif isinstance(self.parents.get(node), ast.Call) and self.parents[node].func is node \
                        and self.parents[node].args:
                    self.remark(node, "enb.Table is now the table class; if this is the plot, use "
                                      "enb.analysis.JointTable")
                continue
            result = resolve(old, assigned=assigned)
            if root in self.kept_aliases and (result is None or result[0] == old):
                continue
            if result is None:
                if root != "enb" and self.aliases.get(root) != "enb":
                    self.replace_node(node, names, old)
                continue
            new_path, remark = result
            if remark:
                self.remark(node, remark)
            if new_path == old and (root == "enb" or self.aliases.get(root) == "enb"):
                continue
            # A direct instance: enb.tables.Table(...) cannot be mistaken for the old plot kind
            if new_path == "enb.Table" and isinstance(self.parents.get(node), ast.Call) \
                    and self.parents[node].func is node:
                new_path = "enb.tables.Table"
            self.replace_node(node, names, new_path)

    def rewrite_calls(self) -> None:
        """The arguments that changed in the calls of plots and elements."""
        for node in ast.walk(self.tree):
            names = _chain(node.func) if isinstance(node, ast.Call) else None
            if not names:
                continue
            if len(names) == 1:
                name = self.plural_lines.get(names[0]) or self.imported.get(names[0])
            else:
                name = names[-1] if names[0] == "enb" or names[0] in self.aliases else None
            if name in PLOT_KINDS:
                for keyword in node.keywords:
                    if keyword.arg in ("modify", "modify_axes"):
                        self.remark(node, f"{keyword.arg}= was removed: give the function as "
                                          f"extra=[enb.analysis.Custom(function)]; it runs after everything else")
            if name not in PLURAL_LINES:
                continue
            for keyword in node.keywords:
                if keyword.arg == PLURAL_LINES[name]:
                    start = self.span(keyword)[0]
                    self.edits.append((start, start + len(keyword.arg), keyword.arg[:-1]))
            if len(node.args) > 1:
                self.remark(node, f"{name} is now {RENAMED[name]}, whose arguments after the first have another "
                                  f"order: give them by name")
            arguments = [*node.args, *(keyword.value for keyword in node.keywords)]
            if arguments and len(node.args) < 6 and not any(k.arg in (None, "color") for k in node.keywords):
                # They were black by default
                end = max(self.span(argument)[1] for argument in arguments)
                self.edits.append((end, end, ', color="black"'))

    def rewrite_strings_and_comments(self) -> None:
        text_lines = self.source.split("\n")

        def offset(position: tuple[int, int]) -> int:
            line, column = position
            return self.line_starts[line - 1] + len(text_lines[line - 1][:column].encode("utf-8"))

        string_types = {tokenize.STRING, tokenize.COMMENT, getattr(tokenize, "FSTRING_MIDDLE", tokenize.STRING)}
        code_spans = [(start, end) for start, end, _ in self.edits]
        for token in tokenize.generate_tokens(io.StringIO(self.source).readline):
            if token.type not in string_types:
                continue
            start = offset(token.start)
            if token.type != tokenize.COMMENT and re.search(r"from enb[. ].*import|\w\.ATable\b", token.string) \
                    and not token.string.lstrip("rbuRBU").startswith(('"""', "'''")):
                self.remarks.append((token.start[0], "this string seems to hold code, in which only the full "
                                                    "`enb.` names are rewritten: check it"))
            # The token text is used to find the paths, so doubled braces of f-strings do not shift them
            for match in DOTTED.finditer(token.string):
                new = rewrite_text(match.group(0))
                if new == match.group(0):
                    continue
                if match.group(0) == token.string.strip("rbuRBU")[1:-1]:
                    # The whole string is a path, as in patch("enb.atable.name")
                    result = resolve(match.group(0), assigned=True)
                    if result and rewrite_ini_section(match.group(0)) is None:
                        new = result[0]
                before = start + len(token.string[:match.start()].encode("utf-8"))
                after = before + len(match.group(0).encode("utf-8"))
                if self.data[before:after].decode("utf-8", "replace") != match.group(0) \
                        or any(before < e and s < after for s, e in code_spans):
                    continue
                self.edits.append((before, after, new))

    def ensure_import(self) -> None:
        """Add the import statements that the rewritten code needs and does not have."""
        additions = []
        if self.needs_enb and not (self.has_import_enb or self.enb_name or self.nested_import_enb):
            additions.append("import enb")
        imported = {a.name for n in ast.walk(self.tree) if isinstance(n, ast.Import) for a in n.names}
        additions += [f"import {module}" for module in sorted(self.lazy_needed - imported)]
        if not additions:
            return
        position = 0
        for node in self.tree.body:
            is_docstring = isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and not position
            if is_docstring or isinstance(node, (ast.Import, ast.ImportFrom)) and node.col_offset == 0:
                if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "enb" \
                        and "import enb" in additions:
                    break
                position = self.line_starts[node.end_lineno]
            else:
                break
        position = min(position, len(self.data))
        self.edits.append((position, position, "".join(f"{statement}\n" for statement in additions)))

    def run(self) -> str:
        self.rewrite_imports()
        self.rewrite_uses()
        self.rewrite_calls()
        self.rewrite_strings_and_comments()
        self.ensure_import()
        data = self.data
        limit = len(data) + 1
        for start, end, new in sorted(set(self.edits), key=lambda e: (e[0], e[1]), reverse=True):
            if end > limit:
                self.remarks.append((data[:start].count(b"\n") + 1, "overlapping changes: check this line"))
                continue
            data = data[:start] + new.encode("utf-8") + data[end:]
            limit = start
        new_source = data.decode("utf-8")
        ast.parse(new_source)
        return new_source


def rewrite_python(source: str) -> tuple[str, list[tuple[int, str]]]:
    """Return the new source and the remarks (line number, message)."""
    try:
        rewriter = PythonRewriter(source)
        new_source = rewriter.run()
    except (SyntaxError, ValueError, tokenize.TokenError) as ex:
        if not DOTTED.search(source) and "from enb" not in source:
            return source, []
        return source, [(getattr(ex, "lineno", None) or 1, f"not rewritten, it could not be processed: {ex}")]
    return new_source, sorted(set(rewriter.remarks))


def rewrite_ini(source: str) -> tuple[str, list[tuple[int, str]]]:
    """Rewrite the names of the sections (and the paths mentioned) of an .ini file."""
    lines, remarks = [], []
    for number, line in enumerate(source.split("\n"), start=1):
        match = re.match(r"^(\s*\[)([^\]]+)(\].*)$", line, re.DOTALL)
        if match:
            section = match.group(2)
            new = rewrite_ini_section(section)
            if new is None and section.startswith("enb.") and section not in UNCHANGED_STRINGS:
                result = resolve(section)
                if result is not None:
                    new = result[0]
                    remarks.append((number, f"section [{section}] renamed to [{new}]: check that it has an effect"))
            lines.append(match.group(1) + (new or section) + match.group(3))
        else:
            lines.append(rewrite_text(line))
    return "\n".join(lines), remarks


def project_files(root: str, skipped: list[str]) -> list[str]:
    """The files of root that are rewritten. The skipped folders that have python files are appended to `skipped`."""
    if os.path.isfile(root):
        return [root]
    found = []
    for folder, folder_names, file_names in os.walk(root):
        kept = []
        for name in sorted(folder_names):
            path = os.path.join(folder, name)
            if name.startswith(".") or os.path.isfile(os.path.join(path, "pyvenv.cfg")) \
                    or os.path.isfile(os.path.join(path, "config", "enb.ini")):
                continue
            if name in SKIPPED_FOLDERS:
                if name != "__pycache__" and any(f.endswith(PYTHON_EXTENSIONS) for _, _, files in os.walk(path)
                                                 for f in files):
                    skipped.append(path)
                continue
            kept.append(name)
        folder_names[:] = kept
        found.extend(os.path.join(folder, name) for name in sorted(file_names)
                     if name.endswith(PYTHON_EXTENSIONS + (".ini",)))
    return found


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", maxsplit=1)[0])
    parser.add_argument("paths", nargs="+", help="project folders (or single files)")
    parser.add_argument("-n", "--dry-run", action="store_true", help="show the diff and change nothing")
    options = parser.parse_args(arguments)

    changed, remarks, skipped, count = [], [], [], 0
    for root in options.paths:
        if not os.path.exists(root):
            parser.error(f"{root} does not exist")
        for path in project_files(root, skipped):
            if os.path.islink(path):
                remarks.append((path, 1, "symbolic link: not followed"))
                continue
            try:
                with open(path, "r", encoding="utf-8", newline="") as input_file:
                    original = input_file.read()
            except (OSError, UnicodeDecodeError) as ex:
                remarks.append((path, 1, f"not read: {ex}"))
                continue
            count += 1
            crlf = "\r\n" in original
            source = original.replace("\r\n", "\n") if crlf else original
            rewrite = rewrite_ini if path.endswith(".ini") else rewrite_python
            new_source, file_remarks = rewrite(source)
            remarks.extend((path, line, message) for line, message in file_remarks)
            if new_source == source:
                continue
            changed.append(path)
            if options.dry_run:
                sys.stdout.writelines(difflib.unified_diff(
                    source.splitlines(keepends=True), new_source.splitlines(keepends=True), path, path))
            else:
                with open(path, "w", encoding="utf-8", newline="") as output_file:
                    output_file.write(new_source.replace("\n", "\r\n") if crlf else new_source)

    print(f"\n{len(changed)} of {count} files {'would be ' if options.dry_run else ''}rewritten.")
    for path in changed:
        print(f"  {path}")
    if skipped:
        print("\nSkipped folders that have python files (pass them as arguments to rewrite them):")
        for path in skipped:
            print(f"  {path}")
    if remarks:
        print("\nTo check by hand:")
        for path, line, message in remarks:
            print(f"  {path}:{line}: {message}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
