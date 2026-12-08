This folder contains the default style configuration files of enb.
Their format is compatible with matplotlib's rc files.

You can install your custom style files by copying them into the root
of your project(s). 


Available here: `single_column` and `two_columns` (font sizes for documents with those layouts), `slides`, and `ieee`
(Times-like 8 pt text inside the plots, embedded TrueType fonts and thin lines, for IEEE publications). Choose one with
`style_list = ["ieee"]` in the `[enb.aanalysis.Analyzer]` section of an enb.ini, or with the `style_list` attribute of an
analyzer; combine it with `fig_width = 3.5` (one column) or `7.16` (full page width), `show_grid = True` and
`show_subgrid = True`.
