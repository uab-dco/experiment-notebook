Default `enb` project structure:

- `datasets/`: enb will look for test samples here by default. Samples may be arranged in any desired subfolder
  structure, and symbolic links are followed.
- `plugins/`: folder where enb plugins can be installed. It contains an `__init__.py` file so that plugins can be
  imported from the code. Run `enb install --list` to obtain a list of available plugins.
- `output/`: created by enb. The stored tables are in `output/persistence/` (one `<Table>.parquet/` folder per table,
  so that a run only computes what is missing), and the plots of each script, with the tables behind them, in
  `output/<script name>/`.

Please visit https://miguelinux314.github.io/experiment-notebook `enb`.