> # enb CHANGELOG
(An explanation of the version numbering system is provided at the bottom of this document).

# Current development version v2.0.0-dev

- **Change (console):** once some row of a stage has failed, every table of the list of tables (live box and final box) and of the table lines of `-vv` has a field `Failed rows` with the number of its rows that failed (in red if not zero); without failures nothing changes
- **Fix (`enb run`):** the final box with the stages and tables is drawn again at the end of the run (it was lost with the one-screen change), and `enb check` no longer warns that `get_df()` was never called
- **New (reports):** the kit `paper-arxiv`, a one-column preprint for arXiv (which has no official template) on the community `arxiv.sty` of https://github.com/kourgeorge/arxiv-style (MIT license, kept with its copyright notice in `style/LICENSE-arxiv-style`), with natbib references
- **Fix (Windows):** the default folders of the options are written relative to the project also when the project is on another drive than the one of the working folder
- **Fix (Windows):** the path of the program of a wrapper codec is quoted (it may have spaces), the `relative_path` of the file tables has no drive and uses `/` as on every system, paths with `/` keep their form when the base folder is replaced, and an experiment with the CSV in the current folder (or in `os.devnull`) can be created
- **Fix (macOS):** the settings showed `/var`, `/tmp` and `/home` folders under `/private` or `/System/Volumes/Data`, where the names of other users were not hidden
- **Fix (Windows):** tables computed as the script ends (no `get_df()`) failed with `NameError`: the processes of the pool did not get the imports of the script
- **Fix (Windows):** the processes that compute the rows get the options of the script, also those changed while it runs (they start by importing it again, so they only had those of the command line and `.ini` files)
- **Fix (Windows):** the stage of the native C and Rust templates keeps what runs the experiment under `if __name__ == "__main__":`, as Windows needs
- **Fix (Windows):** the codecs that convert to PNG, PGM, PAM or FITS, or to little endian, and `pdf_to_png` failed with `PermissionError` on their temporary files; `enb install` failed to pip-install requirements such as `jinja2>=3.1.2`; the PNG codec no longer needs the `file` command
- **Fix (Windows):** a dataset, output or temporary folder on another drive than the project no longer raises (`path is on mount 'C:', start on mount 'D:'`): such paths are kept absolute. The paths stored as row keys use `/` on every system
- **Fix (Windows):** the admission of rows by the memory of each ray node needed `fcntl`, which Windows does not have
- **Fix (Windows):** text files (ini files, tables, records) are read and written as UTF-8, not with the code page of the system, and the output of other programs that is not valid text no longer raises
- **Fix (Windows):** tables failed as their rows finished (`os.getuid`), and when the performance counters were disabled (swap). What differs between operating systems is now in one place (`enb._platform`), and commands are timed without GNU `time` on Windows and macOS
- **Fix (terminals):** the Linux console, the old Windows console and outputs that are not UTF-8 get characters that they can show (`ENB_GLYPHS` = full, basic or ascii to choose).
- **Fix (Python 3.10):** tables computed as the script ends (no `get_df()`) failed when nothing had imported `pandas` support of `pyarrow` before.
- **Fix (analysis):** statistics of dictionary values that are true and false failed with some versions of `scipy`.
- **New (CI):** the core of enb is tested on Linux, macOS and Windows; the documentation says what works where
- **Change:** the repository moved to https://github.com/uab-dco/experiment-notebook and its documentation to https://uab-dco.github.io/experiment-notebook ; the addresses in the code, the docs and the plugin downloads follow
- **Change (live box):** with a single machine there is one speed line, with its plot in all the width: the line of the machine no longer repeats the speed and its plot
- **Change (`enb run`):** one screen for the whole run: it is taken before the first stage and given back when the stages and reports are done (or one fails, or on Ctrl-C), instead of going back and forth at every stage. The log and summaries of the stages are printed then, in order
- **Change (live box):** the CPU limit of F5 can be raised over `--cpu_limit`, up to all the CPUs of this machine: the local pool of processes grows with it (with ray it is still the CPUs that ray has in the node)
- **Fix (live box):** lowering the CPU limit while rows that use no measurable memory run now applies within about half a second; the whole table used to be queued in the pool at once, and so the new limit did nothing until it ended
- **Change (CLI):** `enb report` without a command lists the reports and one line with the commands (`enb report -h` has the details), instead of the whole help after the list
- **Fix (logger):** a message that does not end with a newline is flushed at once also when it goes to a captured stream
- **Change (live box):** with several machines there is no line with the total throughput (the sum of their speeds): each machine has its own
- **Fix (CLI):** a script (or `enb`) stopped with Ctrl-C ends as killed by SIGINT after its cleanups (status 130 in a shell, so `make` and scripts that call it stop too), not with status 1
- **Fix (CLI):** in the list of stages, the checkbox of a group of stages is under those of the stages
- **Fix (analysis):** the fields of the `index` of a table count as columns when `enb check` and `enb report` verify the plots (a plot of `Table(index=["system", "workers"])` against `workers` was refused as "not a column of the table")
- **Fix (CLI):** `enb check` (and a script run in check mode) compares the reports with the plots of all the stages, as `enb report build` does, so a report that was just built is no longer shown as "out of date" when several stages declare plots
- **Change (CLI):** in the help screens, the examples of a box share one comment column (also after an example with a long command), and the `enb clean` example says what it removes
- **New (reports):** your own kits are kept in folders that you add once, `enb report kits add <folder>` / `remove` (option `report_kits_dir` in your user `enb.ini`), so your institution's templates are always listed and usable by `enb report new`; `enb install custom-kits <dir>` copies three examples (LaTeX report, Beamer slides, Markdown report, with a logo and a colour in their `style/`) to adapt
- **Change (reports):** `\enbfigure`/`\enbtable` options are read as `key=value` (`caption`, `label`; the rest go to `\includegraphics`; the last value wins; captions may hold commas, brackets and `\cite`), the scanner no longer misses references after a `]` in a caption nor takes the body of your own macros for a reference, `\enbplot` is an alias of `\enbfigure`, `\enbframes` is gone (Beamer slides write their frames and use `\enbfigure`), and Markdown has captions: `{{figure ref | Caption}}`, `{{table ref | Caption}}` (a figure or table without one is only the image or the table; `{{gallery ref}}` has the title of each plot)
- **Change (CLI):** Ctrl-C ends `enb` with one line and status 130 (also while enb is imported), never with a traceback
- **New (reports):** `enb report` is the place for everything about the documents of a project (reports, slides and papers), which are folders `report/<name>/` with any name you like. The same pieces serve all of them:
    - *Kits:* `enb report new <kit> <name>` copies a template into `report/<name>/` (`enb report kits` lists them): `report-latex`, `report-md` (PDF and a single HTML page, with pandoc), `slides-beamer`, `slides-md` and the papers `paper-ieee`, `paper-ieee-conf`, `paper-acm`, `paper-elsevier` and `paper-arxiv`. The text is yours (`main.tex`, `slides.tex`, `report.md`) and everything that gives the document its look is in the `style/` folder of the kit (title block and authors, class or theme, templates), so that restyling means editing files there. Nothing in a kit names enb. Your own kits (your institution's templates, with logos and their own `buildDoc.sh`) are folders in `report_kits/` of the user configuration folder, and any template folder can be a kit; `report.ini` remembers how a report is built. `enb init [dir]` makes a project to complete (a stage with sample data, a stage with a table and its plots, `report/results` and `report/slides` from the kits `report-latex` and `slides-beamer`, with TODO marks) and never overwrites a file that exists. The documents that enb used to generate (`report/default_report` and `report/default_slides`) and `enb install default-report` are gone: the kits replace them.
    - *Plots by key:* every plot has a short key `<stage>:<name>` (the stage script that declares it and the `name` of the plot, or its kind and columns), printed by `enb report list [reference]`. A reference is an exact name, a unique prefix or a glob (`perf:*`), with optional `[group=codec]` filters (keys: `group`, `columns`, `type`, `analyzer`, `title`; an unknown key is an error that lists them), `[type=line]` to pick among plots of the same data, and `/variant` for one figure or table of a plot that draws several (by its column, a unique start of it or its position); when no key matches, the name of the figure file works too. Your LaTeX and Markdown choose plots and tables with the macros that `\input{_generated/enbplots}` loads (`\enbfigure`, `\enbtable`, `\enbgallery`, ... with `caption={...}` for floats) and `{{figure ref}}`, `{{table ref}}`, ... (resolved copies in `_generated/`, which enb rewrites; your sources are never touched). Without declared plots, each file found in the output folder can be chosen by its name. `enb report check` verifies the references (file and line) without building and warns about keys that depend on the order of the script (two plots with the same kind and columns and no `name=`); a wrong reference stops the build of that report.
    - *Movable folders:* a LaTeX report is self-contained: the plots and tables that its references choose are copied into `report/<name>/_generated/files/`, so the folder compiles with any TeX distribution and no enb (Overleaf by upload, Git or Dropbox; edit there, bring the changes back, build again to refresh the figures). Every kit adds a `.gitignore` for what LaTeX writes and for `.enb-built`.
    - *Where it is built:* with the LaTeX and pandoc of the machine or, if it has none or with `--container`, in a shared container `enb-docs:<hash>` (one per machine, defined in `<user config dir>/docs/`, never in a project; the project is mounted without the `:Z` label); `enb report docs [status|build|remove]` manages it and `--host` never uses it.
    - *In `enb run`:* when its last stage ends, `enb run` builds the reports in parallel, only those whose inputs changed (their files, `style/` included, and the plots and tables that their references choose; remembered in `report/<name>/.enb-built`), in a box of its own with the stages done and a row per report. A failing report does not stop the others but makes `enb run` end with status 1. The stages tell what they produced in `.enb/manifests/`; `run_reports = False` turns it off. `enb check` lists each report with the state of its last build (from that same file, not from the times of the files).
    - *Output:* tables are centered and keep their size unless wider than the line; captions of tables go above; the labels are `fig:<key>` and `tab:<key>` (with `-<variant>` for the several of a plot); file names with `%`, `#`, `&`, `$`, `~`, `^` or spaces work in LaTeX and Markdown; in the HTML page, figures with the same file name in different folders are different images.
- **Change (`enb report` commands):** `enb report` lists the reports with their kit and state (`built` with the path of the PDF, `out of date`, `never built` or `failed`); `enb report build [name ...]` (also `enb report <name>`, only when `report/<name>/` exists) is the same engine as `enb run`: incremental, it writes `.enb-built` (a failed build too), and `--force` builds even what did not change. `enb report` and `enb init` reject options that they do not know (`enb report -v` was a build); a word that is neither a command nor a report is `unknown command or report 'x'` with a suggestion, without running the stage scripts; `build`, `help` and `all` are not names of reports, nor are names with spaces or path separators; the commands find the project from a subfolder of it. The help of `enb report` and `enb report list` has the grammar of references with examples, `enb report kits` shows the folder of your own kits and the `style/` folder of each kit, `enb report new` says where the style is and shows an example for the format of the kit, and long examples in the help boxes have their description on their own line. Warnings at build time are prefixed with `warning` as in `check`.
- **Change (`enb run`):** when enb runs from a source tree, the copy of its code is one per version, shared by all the projects (`<user config dir>/src/<hash>/`, linked from `run/enb_src`), instead of about 160 MB per project, and the local build context uses hard links to it; the copies that older versions made in each project become links the next time you run, and the shared copies that no project uses are deleted (`enb clean`, `enb clean --all` too)
- **Change (project layout):** a project without the folders `persistence/`, `plots/` and `analysis/` at its root keeps everything that its stages produce in `output/`: the raw results in `output/persistence/`, and the plots and their tables side by side in `output/<script>/`; the reports are in `report/` (new option `report_dir`). A project that already has any of the former folders, or that sets `persistence_dir`, `plot_dir` or `analysis_dir`, keeps using them
- **Change (live screen):** the plots of the speed show the whole run, autoscaled, by default (`all`); F7 goes through the fixed spans (1m ... 1d) and back to `all`.
- **Change (plots, tables):** the default title of a plot is made of the labels of its columns and grouping (`PSNR dB vs bits per pixel, by codec`) instead of the Python call; labels that enb makes from column names keep acronyms and units as written (`PSNR`, `MSE`, `dB`, `MB`, see `enb.tables.DISPLAY_WORDS`); the columns of the experiments (`task_label`, `task_apply_time`, `family_label`, `param_dict`) have labels, and the efficiency columns of the compression experiments got theirs (the keyword was misspelled)
- **Fix (`enb run`):** a run ends with one box (the stages and, under them, the reports) instead of a box per stage and an empty one; `enb run` gives the container the source tree that is running (PYTHONPATH) and not the installed one; the project of the reports is named after its folder, not `/work`.
- **Fix (plots, tables):** in the titles made of the labels, a unit or acronym in the middle keeps its case (`Seconds vs KiB read`, `Gain vs Hz`; they were `kiB`, `hz`), and a word of a column name that is already in capitals is not replaced by a unit (`MS_ssim` is `MS SSIM`, not `ms SSIM`).
- **Change (live screen):** the log has a horizontal scroll bar (`▬` thumb) in its last row, under the messages, when some message is wider than the area, besides the vertical one in the right border when there are more lines than rows
- **Change (RAM gate, ray):** the gate is conservative by default: a row is expected to need the 90th percentile of the peaks of its kind (it was the median) and the peak is reserved in full (`aggressiveness` 0, it was 0.6), because many rows that started together had their peaks at the same time, the node swapped and the rows per hour fell to a fifth. A node that moves data to or from its swap at more than 16 MiB/s starts no row, and if that lasts 20 s its youngest row is killed and computed again (`Tuning.swap_stop`). The aggressiveness can be changed while the stage runs with F8 (RAM packing), for all the machines or one, like the CPU and memory limits
- **Fix (live screen, ray):** the status that the ray autoscaler prints in the driver (resources, pending demands) goes to the debug level instead of the log of the screen; the time that remains is not estimated until the first row of each worker has ended (4 rows in 18 minutes with 41 workers were "+25d11h")
- **Fix (plots with `facet_by`):** with `facet_legend="each"` the legends inside the panels no longer take space from the layout: when they were larger than the panels (several groups) the panels collapsed (matplotlib warns, and enb turns the warning into an error)
- **Change (live screen):** the list of the current stage: the title and the bars of the tables start at the same column; the title has a bar `Progress: 2/3 tables` and, over the columns of the times, the `Save in` bar when it applies; the bar of the table that runs says `Progress: 6/40 rows (15%)` with what it does (`Measuring`, `Loading`...) at its left, in the colors of the bar, and the ones of the tables that are done say `Complete`. Under the table, its description, the fields that its rows report (`enb.tables.report`) and then the datasets with the speed and the nodes right under them. The workers that may run are the same green as the ones that work (bold), and those left out by a cap are an outline in gray
- **Fix (live screen):** the list of the current stage keeps its layout between two tables (it used to switch for a moment to the format of the finished tables, with a bordered box, which flickered), the save bar keeps its place next to the title, and the plot of the speed of a single machine starts at the left edge of the box
- **Change (live screen):** the table that runs is a row of the current stage, from the moment it starts: its spinner, its name, then in all the width that is left its `Progress 03/40 (7%)` bar, and its times at the right end (the clock icons of all the lists are one under the other; the stages whose times are not known use their room for the description). The bar of the time to the next store is next to the title of the current stage, after `x/y` (the tables done of those planned) and the time of the stage. Under it, after a blank row, come what the table does, its `Dataset`s (`Datasets` if there are several; each cohort says its number of `sampl`) and the lines of the nodes with their speed, with no border. The plots of the speed have no label of their time scale: the bottom line has `▁▃▅ 10m [F7]`, which F7 cycles
- **Change (live screen):** the checkbox and number of a stage have a blank at each side, and those of the stage that runs, or of a stage that is verified (by the check in the background) to have part of its rows stored, are a small bar in the style of the others; the shortcut of the log level is `log level [Ins]/[Del]`; the model of the RAM of the rows is in the title of the RAM column, `RAM (≈ 13.1MB+   0.38w)` (no colors, a fixed width; `x` instead of `·w` where the column is narrow), starting with the defaults (`0B+1.00x`, what the rows are assumed to need), and it also follows the rows of the local pool, not only those of the nodes of a cluster
- **Change (live screen):** the plots of the speed have their bottom line (the axis of the time) in all their width, also where there is no data yet, so that their extent is always known
- **Change (live screen):** the box of the table starts with its description, then a blank row and a `Dataset` row with one bar per cohort that it computes rows of, as wide as its samples weigh (not narrower than its name), saying `name (samples · size)` and filling as its rows are done, then a blank row and the progress, whose bar says `Rows 50/96 (52%)` (the row count is not written before it any more); the checkbox and number of the stage that runs are its bar (bright and bold the done part, dark the rest); the spinner (green) is before the name of the table in its title, which no longer says `Table:`; the model of the RAM of the rows (from `-v`) is `RAM scale ≈ A + B·x`, in the box of the machines, centered under the RAM and swap columns; the title of the log has the letters of the levels with the name of the threshold between square brackets, and the shortcuts are written as `action [Key]` (none in bold) in the bottom border, which also has `log level [Ins] [Del]`; the title of the log has no keys, and the scroll keys are not written anywhere
- **Change (live screen):** the table of the machines has a new bar, `IO`, before the disk one: the fraction of the time that the busiest disk of the machine had I/O in progress (what `iostat` calls `%util`), to tell workers that wait for the disk; the `Disk` column is now called `Space`, and the workers that are available but have no row are purple outlined squares instead of filled ones
- **Change (failed rows):** why a row failed is written to the log as soon as it is seen (the first three of each machine, then when they reach 10, 100, ...), and the line of the model of the box of the table (`-v`) tells how many rows failed; a node of a ray cluster that lacks a file that a row reads (not all the data is in every node) no longer fails the row: it is computed again in the head, with a warning
- **Change (log of the live screen):** each row has the letter of its level (`C`, `E`, `W`, `M`, `V`, `I`, `D`, in the color of that level) instead of `[warn]`, `[err]` and `[info]`; `Insert` and `Delete` show the messages of the next or the previous level (from `core` to `debug`, whatever the verbosity of the console), the letters in the title of the log tell which are shown; `Left` and `Right` scroll the messages sideways, `Home` and `End` go to the first column and the last one of the lines shown, and `Ctrl+Home` and `Ctrl+End` to the oldest and the newest line
- The line with the model of the RAM of the rows is shown from `-v`
- **Change (stage checklist):** the stages have no bar: the checkbox and the number of the stage that runs are bold in proportion to what is done (their first characters), what is done keeps its time, the time of the stage that runs is a bar next to the title `Current stage`, the stages of a group are less indented and the descriptions have the room that the bars had
- **Change (descriptions of the tables):** the description that is shown for a table without a `description` attribute is the first paragraph of the docstring of its class, not only its first line
- **Fix (stopping a run):** the rows that finished since the last periodic store (every `save_period` seconds) are stored when a table is interrupted with Ctrl-C or fails, instead of being computed again in the next run
- The RAM gate reserves for each row between its peak and the RAM that rows of its kind use on average (the peaks of the rows rarely coincide), and less of that difference after recent evictions (each counts for less as time passes), so that evictions do not cost more than the parallelism they add; the ratios are kept in the model that the nodes share and that survives restarts
- The adaptive chunks are about a day of rows long (`CHUNK_SECONDS`) and have at least 20 rows per worker, so that the table is deployed continuously: the workers that wait for the last rows of a chunk are a small fraction of its time, and the rows are stored every `save_period` seconds within a chunk, whatever its size
- **Change (continuous deployment):** the first chunk of a table has all its rows (up to 131072), so that the rows are given to the workers as they free up and stored every `save_period` seconds, and the workers never wait for each other at the end of a chunk (`CONTINUOUS_FIRST_ROWS`)
- With `-v`, the box of the table has one more line with the model of the RAM of the rows that the head has learned: `RAM ≈ A + B·x` (x is the input size), with A (the part of the RAM that does not depend on the input) and B (the RAM per byte of input) in colors of their own and marked for a few seconds when they change, the rows it rests on, the biggest input measured and the fraction of its peak that a row uses on average
- The memory editor (F6) of the live screen starts at 90 % of the RAM when there is no limit, instead of at the end of the range (RAM and swap)
- The messages of ray that are printed (those that are not minor) have no `(task pid=..., ip=...)` prefix or colors: only the message, with the node in brackets if it is not this machine, as a message (a warning if it came from the error output)
- Tables that report their progress to a tracker without cohort methods (e.g., a custom one) no longer fail
- **Fix (blocks of the workers):** all the blocks of the CPUs of a machine are the same glyph (`■`) and only the color tells the state (green running, yellow waiting for memory, purple allowed but idle, dark gray left out by the limit): fonts draw the filled and the outlined squares in different sizes, so that they did not look like one row
- **Change (debug log of the RAM gate):** with `-vv`, each row that starts in a node says why it could start (its expected RAM, what the running rows still take, the room and the floor, or that there was no floor and the limits of the node), and each time the limits of F5 and F6 are sent to the nodes, which limits each one got
- **New (what the nodes learn of the RAM is kept):** `enb run` of a cluster keeps the peaks that the finished rows needed in `~/.config/enb/run/<project>/ram_model` (with the container definition, so `enb clean` removes it) and gives them to every node of the next run, which no longer starts with the ramp-up of 2 rows at a time for the rows that are known. Every 30 seconds the nodes also get what the others learned: a node that ran few rows of a kind no longer takes them for unknown and reserves `min_ram_scale` times their input for each (which held the small nodes of a cluster to one or two big rows while the head, with many finished rows, ran 24)
- **Fix (rows lost with a ray gate):** a row whose worker or machine died (e.g. killed for using too much RAM, or evicted by its node) was counted as done on the screen and was only started again when all the rows of the chunk were done, so the rows per second could be many times the real ones and the rows were not computed for hours. The head now starts it again at once (up to 3 times in a row; after that it is reported lost when the rows are collected, as before), does not count it as done, and logs a warning per lost row
- **New (configuration of each stage):** a `.ini` file named as a script of the project but with the extension `.ini` (`s1_tune.ini` next to `s1_tune.py`) is the configuration of that stage only: the other scripts do not read it, and the stage reads it after all the others (the `enb.ini` of the installation and of the user, and the other `.ini` files of the project, which are the configuration of all the stages), so it can change what they set. `enb run` runs a stage whose `.ini` file gives `ssh_cluster_csv_path` the value `None` (or an empty one) in this computer only: the nodes of the cluster do not join it, so none of their CPUs is used; the box shows each stage with its own options.
- **Change (end of the run):** the box that ends the stage has a table of what each machine did (the average of its workers and of its CPU, the rows it computed and its rows per second, over all the tables of the stage) instead of its CPU count, and no `Current stage` section: the stages are the summary of the experiment. Only if a single stage was run, its tables are below the stages (`Tables`) with the same bar and time format.
- **Change (log rows, ray):** the rows of the log have the number of the stage that wrote them (`s3.4`, not its name) after the time and a column for the criticality of the message: empty for the default messages, `[err]`, `[warn]` and `[info]` for those levels (`+00:01:05 s3.4 [warn] ...`; errors and warnings are colored, debug messages dim, the rest regular). What the processes of ray print in the head is only written to the debug log if it is minor: a node that left, a row that is tried again, warnings and information (what is severe, or printed by the code of the rows, is as before).
- **New (limits while the stage runs):** `F5` (CPU limit) and `F6` (memory limit) open an editor in the place of the log: up/down choose all the machines or one of them, left/right change the value (a CPU, or 5% of the RAM, per key press), Enter applies and Esc cancels. The limits apply to the stage that is running, to the rows that start after the change (with the local pool, the dispatcher reads them at every step; with ray, the head writes them in the gate folder of each node, which the rows that wait there read), and are not recorded: the next run starts with the options. A limit for all the machines replaces those of each one. The memory limit of a machine cannot be over its RAM plus its swap (as a fraction of the RAM: 100% without swap, 150% with swap as big as half the RAM), so the editor shows `at most` for each machine. The CPUs of the machine rows and the mark of the memory limit in their bars follow the new values. With the local pool the CPUs cannot go over the processes of the pool, and nothing is limited if `memory_limit` is 0.
- **Fix (`enb check`):** it no longer prints, after each checklist, the warning that a table was initialized but its `get_df()` was never called: the script stops at the first computation, so the tables after it are not used by design.
- **Fix (stage file edited while it runs):** reading the source of a column function at the end of a run, to record its fingerprint, failed with a `tokenize.TokenError` if the file had been edited since the run started, and the rows that had been computed were not saved. A source that cannot be read now only means that no fingerprint is recorded for that column.
- **Change (what drives the dispatch):** the only controls of the rows that wait for memory or CPUs are now the memory limit and the CPU limit: the `memory_limit` and `cpu_limit` options, those columns of the cluster CSV, and the F5/F6 editors of the live screen, which start from the CSV values (e.g. 90% and 33% for a machine with a `ram_floor` of 0.1 and 0.67) and change them while the stage runs. The options `ram_gate`, `ram_gate_floor`, `ram_gate_percentile`, `ram_gate_evict`, `min_ram_scale` and `input_ram_scale` no longer exist (an `.ini` entry prints a warning and has no effect): enb tunes that part inside, so that the memory limit is reached (the median of the peaks of finished rows decides what a row needs, and rows are evicted only as a safety net). The `min_ram_scale` parameter of a table remains, as a lower bound until rows of its kind finish.
- **Fix (RAM gate with `ram_gate_percentile` below 100):** `min_ram_scale` no longer overrides what the finished rows measured: once 10 rows of the kind and input size finished, the chosen percentile of their peaks is what a row is expected to need (before, a `min_ram_scale` above what rows really used, e.g. 16 for rows of 8 to 11 times their input, held back rows with most of the RAM free). With the default percentile of 100, nothing changes. The debug log (`-vv`) now says every minute what a row waits for (the RAM it is expected to need, the CPU limit or the ramp-up rule).
- **New (live fields of a table):** `enb.tables.report(crashes=3, ...)` called by a task while its row runs shows those fields under the description of the table in the live screen, combined by the table in `Table.on_live` (the rows that run now, about once per second) and `Table.on_row_done` (each row that finishes), which set `Table.live`; by default the numeric fields are added up. Works with the local pool and ray clusters (each node tells the head), is display only and never stops the run.
- **Change (rows line of the machines):** `Rows:` is right-aligned with the names of the machines, its colon in their last column, and the total of rows is over the cohorts (a column of its own, blank for the machines that have none), with the rows done over the rows of each machine.
- **Fix (colors in tmux and in the container of `enb run`):** the live screen drew with the 16 colors of the terminal in tmux (TERM `screen`, `tmux`) and inside the container (where the engine sets TERM=xterm): the purple was blue and the yellow and green the bright ones. `enb run` now gives the container the TERM and COLORTERM of the host, and the screen asks for 256 colors in tmux and screen (true color if COLORTERM says it).
- **Change (list of stages):** the bar of each stage is wider and has its time inside, centered like the bars of the machines (its percentage while it has no time yet), instead of the percentage and the time in two columns after it, which leaves room for more of the description. A group of stages (`2 stages`, collapsed or not) says how many in the column of the names, not in that of the descriptions; its bar is the progress of all of them.
- **Fix (`enb run`, cluster of a stage):** the cluster file that the `.ini` file of the stage selects with `ssh_cluster_csv_path` is used by `enb run` to start the nodes (before, only the one of `enb.ini` or of the command line was, and the stage got it in the command line, overriding its own). Stages that select different files get a warning and the cluster of `enb.ini`.
- **Change (screen):** the title of the list of stages in the box is `Stages` (not `Experiment stages`).
- **Change (speed plots):** the time that a speed plot spans is written in the color of the plot, after a `↔`.
- **Change (CPU of the machines):** the CPU bar of each machine is the use of the whole machine, not only that of enb's workers. When a node loses the mount of the project, the debug log tells how its two programs ended.
- **Change (machines not in the cluster yet):** the state of a machine that is joining, building, etc. is centered in what its line has left, where its bars will be.
- **Change (stages not run):** the stages that this run does not run are no longer dim and crossed out: they keep the color of the theme, like the stages to come, with their estimated progress bar.
- **New (`ram_gate_evict`):** with ray, a node that is about to run out of RAM (under 3% available, with another row running) kills the row that most exceeds what it was expected to need, else the youngest, with its worker and the programs it runs (one per 15 seconds, never the only row); the head computes it again, planned for at least the memory that it had needed until 20 rows of its kind and input size finish. Off by default; with a low `ram_gate_percentile` the rows use the RAM of the node at the price of some rows computed twice.
- **New (`ram_gate_percentile`):** with ray, the gate of each node can plan the rows for a percentile of the peaks that the finished rows of their kind and size needed (`--ram_gate_percentile 80`; default 100, the largest, as before), instead of the largest peak: when a few rows need much more than the others, many rows were held back and RAM stayed unused. It is used once 10 rows of the kind and size finished, and the peak of a running row no longer raises what the others of its kind are expected to need.
- **Change (limits while the stage runs, `memory_limit` 0):** with the local pool, the rows of a table whose `memory_limit` is 0 (unlimited) are also started by the dispatcher, a few more than the workers at a time (as with a memory limit), instead of all at once, so that a CPU limit set with F5 applies to them; their memory is not planned. A memory limit set with F6 on such a table plans the rows within it from then on (with ray, the nodes hold the rows that wait in their gate). The memory editor shows `unlimited` for it, and going past the maximum makes it unlimited again.
- **Change (limits editor, CPUs):** the CPU limit of a machine goes at most to what may run there: the processes of the local pool (`cpu_limit`, or all the CPUs) or the CPUs that ray has in the node (its `cpu_limit` in the cluster CSV), not all the CPUs of the machine, which a higher value silently left as they were; each row of the editor tells that maximum (`at most 8 CPUs`), and its value at first is what applies now. The machine rows of the box show the CPUs of the limit within that maximum too. With ray and the `ram_gate` option off, the nodes cannot apply the limits: the title of the editor says so.
- **Change (limits editor, small screens):** when not all the machines fit in the rows of the log, the editor follows the selected one and its title tells which it is (`3/12`); the keys are written at the right of the title only if they fit (shorter, `Enter apply  Esc cancel`, in narrow screens). The editor also takes the place of the log when the log is not inside the box.
- **Change (ray, limits):** once the user set a limit, the head also sends the limits to the nodes that join the cluster later (a node that was lost and joins again has a new gate folder), within a few seconds (`WATCH_SECONDS`) of joining.
- **Change (ray, limits):** a row that a node hands back after waiting for its turn is started again in the node with most free CPUs under the CPU limit that the user set for each node, so that it is not sent to a node that the limit keeps full.
- **New (gate folder of a node, `ENB_RAM_GATE_DIR`):** the environment variable `ENB_RAM_GATE_DIR` of a node (of the process that starts its ray workers) is the folder where its rows coordinate, instead of `/tmp/enb_ram_gate_<uid>`, so that several nodes can run in the same machine (the tests run a real cluster of two nodes like that, `test_limits_ray.py`, skipped where ray cannot start).
- **Change (dataset, limits and file of the table in the boxes):** the top box has no `dataset`, `cpu limit` and `mem limit` rows (the limits are in the machines): the dataset is in the box of the table that uses it (`dataset scenes,masks · 3,120 samples · 4 GB`: the names of its cohorts or `all`, the number of samples and their size), under the description of the table and with a blank row before the progress. When the machines of a cluster run different parts of the dataset (the `datasets` column of the cluster CSV), each machine line has the names of what it runs after its name, and the progress bar and the plot are shorter to make room. A regular expression in that column can have a name, `lowres=^raw/low`, which is what the boxes show (they never show the expression; `custom` if it has no name). The title of the table box is `Table: Name`; with `-vv` it has the file and the line that run it between brackets (`[s1_tune.py:83]`).
- **Change (tables of the stage):** the name and description of a table that is done are in the darker green of its checkbox, not in neutral.
- **Change (machine table):** the labels of the columns (`Workers`, `CPU`, `RAM`, `Swap`, `Disk`) are centered over what they name: the percentage of each bar (which is centered in it whatever its digits) and the count and blocks of the workers together. The header was one character to the right of the bars.
- **Change (machine table with a cluster):** the CPU limit of a machine (`cpu_limit` in the cluster CSV, or `F5`) is the most workers it has (the first two figures of `x/y/z`), but its blocks are all the CPUs of the machine: those over the limit are the `z` left out, after the mark of the limit. Before, a machine with `cpu_limit` 8 showed 8 blocks. The CPU limit set with `F5` cannot be over the CPUs that ray gave to the workers of the machine.
- **Change (rows of the table):** with the lines of several machines below, the line of the rows has `Rows:` and the total of rows right-aligned with the names of the machines, and the rows done so far right-aligned with the rows that each machine computed (it was `Rows: 14/80`). In a narrow box, where there is no room for that, it is still `Rows: 14/80`.
- **Change (screen):** the log is a section of the box of `enb run` (`Log`, in bold; with the keys that scroll it, `↑ PgUp  PgDn ↓`, in gray at the right end of its title, only when the log does not fit) with a thick scroll bar when it can be scrolled, the keys that change something while the run goes on (from F5 on: `F5` and `F6` for the CPU and memory limits, see the next entry, and `F7`, the time that each character of the speed plots stands for) are written in the bottom border of the box, and the subtitle of the stages is `Stages`.
- **Change (speed plots, table box):** the plots of the speed stand for a round time (10 minutes at first; F7 changes it: 1, 5, 10, 15 and 30 minutes, 1, 3, 6 and 12 hours, 1 day), so that every character is the same time over all the experiment: the plot begins with one character and grows to the left, with the axis (the underline) only where there is data, until it has all the width; then it follows the last part. That time is written after the plot (`10m`), in one line only. The title of the box of the table is `Table:` in a neutral hue and then the name of the table in its color.
- **Change (machines table):** the machines of the box have no "Cluster"/"Machine" subtitle: a row of labels (`Node`, `Workers`, `CPU`, `RAM`, `Swap`, `Disk`) is over their columns, and the bars are lines that fill with the percentage centered inside (the name is no longer written in each). The mark of the limit is fixed (it does not blink): in the workers, between the CPUs that may run and those that the limit leaves out, and in the memory bar (in the swap bar if the limit is over 100%). The dot and the state of a node in error are a darker red. The machine that runs the stage is marked with a square and the other nodes with a (larger) dot.
- **Change (settings of the box, times, plots):** the box of the run has no "Configuration" subtitle. How often the results are saved is only in the progress boxes. Times of a day or more are written with days (`1d02h`, `2d 03h 05m 10s` in the bars). The plots of the speed are underlined: the axis of the time, also where there is nothing to draw yet.
- **Change (plots, compact box, memory limit in the `enb run` box):** while `enb run` waits for the nodes of the cluster to join (or for ray to start), the box of the run is shown in its screen instead of a line of its own above it: the wait for the nodes is the first line of its Cluster section, above the machines (the head and the nodes with their state and for how long), where they are shown once joined, and ray starting is the running step of the current stage; with several machines and the box above, each machine's line has the plot of its speed in all the width after its name, rows and speed text, and the line of the whole computation only has its speed text (a single machine keeps the plot of the whole computation); when the width does not let all the CPUs of the machines be shown as blocks, the last displayable ones are `···`; the plot of the speed is made of blocks of seven heights (`▁▂▃▄▅▆▇`, never the full block, so that the plots of two rows do not touch; zero and the part of the time that has no data yet have no block). With the stages compacted the box also shows what the stage that runs does (if it fits in two rows) and, inside the progress box, what the table does. The box of `enb run` tells the memory limit of each machine (`memory limit 85%`, `33 GB RAM, limit 80%`) instead of the floor of the RAM that stays free (`ram_floor` of the cluster file is still read, as the former form of `memory_limit`).
- **Change (machines, current stage):** a `+` joins the RAM and swap bars of a machine; the mark of the memory limit never covers the percentage of its bar (it is drawn next to it); the label of the CPU bar is as wide as `CPU:100%` and starts in the same column whatever its digits; the limiter `|` of the memory bars (one for the memory limit, in the RAM or the swap bar) is in bold, blinks in the live box (three seconds period: the character of the bar is drawn in its place half of it) and at its exact position, replacing what is there (also the label); the CPU, swap and disk bars have one line character at each side of their label, never more, and the swap and disk labels do not move either (`Swap:  7%`); the CPU bar has a bold neutral gray instead of the heat colors and its label does not move (`CPU:  5%`, `CPU:100%`); with the stages compacted the running table is only named by the title of its box; each machine line starts with its name, then `x/y/z` (CPUs in use, idle, and left out by the CPU limit: green, purple and dim in the regular text color, right-aligned so that the slashes line up) and the blocks of its CPUs (green filled, purple filled and a dim outline in the regular text color), with no `workers` label and no `N CPUs` or `N machines` in the title. The CPU, swap and disk bars have a width that fits their label (three lines at each side), the RAM bar is the one that takes the rest of the line, and in narrow lines the swap and disk have less padding, then `Swp`/`Dsk`, before any bar is dropped. The progress box of the table that runs takes the place of its row in the steps of the `Current stage` (bold subtitle), at the whole width, with the name of the table at the left of its title, the times at the right and what the table does inside, in a few rows, followed by a blank row; the two columns of the current stage are gone. The headings of the sections are in bold instead of underlined. `Starting the parallel workers` is only logged at the debug level.
- **Change (labels, dataset row, stages not run):** the labels of the bars have the figure right after the name and one blank at each end (`CPU:5%`, `Jobs:7/12`), with no extra blanks around them that would cut the line of the bar. The dataset row of the box tells what the folder has (`3,120 files`, the cohorts and their files, or `folder not found`) instead of `all files`. The stages that this run does not run are dim and crossed out.
- **Change (workers, plots, alignment):** the CPUs of each machine are drawn together in its line as blocks (filled: running, outlined: allowed but unused, dim: left out by the CPU limit) with the label `workers X/<allowed CPUs>`, and no `N CPUs` label. The plot of the speed is a thin line (`⎽⎼─⎻⎺`) and the bar of the next save says `Save in 4m12s` (whole seconds) and is a bit wider. The progress box of the table inside the box does not repeat the name of the table. The descriptions of the stages start in the same column, the clocks (and the times that remain) have their icon in one column, and the description of the stage or table that runs scrolls, repeating, if it does not fit. The table that runs has no bar or times in the list of steps when its progress box is in the box, and the times of that box follow its title, at the left. In the list of stages only the stage that runs is bright green; the names and descriptions of the others have the color of their checkbox (the bars and times are as before). What runs has the dots of a snake that turn instead of an empty checkbox in the lists of stages and steps, the figure of a bar is next to its name with no blank in between (`CPU:5%`), and the bar of the stage that runs in the list of stages follows the progress of its tables.
- **Change (layout of the box):** the title is `enb @ <project folder>`, with the folder in bold. The stages have a row each of the whole width of the box (without cutting their descriptions) and, apart under them, the steps of the current stage and the table that is computed. The workers of each machine are in its line in the `Machine`/`Cluster` section, as blocks (one per CPU) with their count before the bars of CPU, RAM, swap and disk, so the lines of the hosts in the progress of the table only have the host, its rows and its speed. A memory limit of 0 (or `off`) is shown as `unlimited`.
- **Change (dataset in the configuration, line plots):** the `Configuration` part of the box has a `dataset` row for each dataset folder, with the cohorts that are chosen and their files (or `all files`). The plots of the speed are lines of blocks of eight heights (`▁▂▃▄▅▆▇█`), one sample per character and 14 of them, instead of braille dots.
- **Change (sections by titles, machines without role):** the box of the run is divided by underlined titles (`Configuration`, `Cluster` or `Machine`, `Stages`, and `Log` in the screen of `enb run`) instead of lines. The table that runs is in the `Stages` part, with its own box and no `current table` label or section, also when the stages are compacted. The machines are not marked `head` or `node` any more: the head has a larger dot (`●`) than the others (`•`), both with the color of their state.
- **Fix (startup messages in the log):** `Starting the parallel workers...` and the other waits of the start (`-v`) are logged once per process, not with every table, and not at all in the screen of `enb run`, where the box shows what the run does.
- **Fix (compact box in terminals with room):** with the descriptions of the stages, the column of the stages could take more than half of a terminal of about 120 columns, the table did not fit beside the steps (it needs 72) and the box was compacted to one row of stages although the terminal had the height. The column of the stages is now at most what leaves the 72 columns to the table.
- **Change (title of the live box):** the title of the box of the run (the one with the settings, the machines and the stages, live and final) is `Experiment` (no color) followed by the project folder in bold, instead of `enb`. The box of `enb run` keeps its title.
- **New (estimated progress of the stages and tables, option `estimate_progress`):** in the live box of `enb run`, the stages (also the groups `X`) and the tables of the current stage have a small bar and percentage of how much of their rows are already in the persistence. It is estimated without computing anything: each table that runs records the rows that it needs in `persistence/_stage_estimates.json`, tied to the content hash of the stage script (a change of the script drops its record), and the bars are the rows of the Parquet manifests over those. A stage that has no record yet is checked once in the background, by running its script in check mode (as `enb check` and `enb report` do) in a single process with the lowest priority and a time limit, which only learns the tables whose rows are known from their datasets; the run is not delayed. The running table's bar is its live progress. `estimate_progress = False` turns it all off (no file, no check).
- **Change (compacted stages show the running table):** when the box has the stages in one row (the terminal is too short for the columns), the table that is running is a section `current table` of the box, if it fits, instead of a box below it. The final box has the stage that ended as done.
- **Change (descriptions, aligned clocks, table at the bottom):** the checklist of stages shows, after the name of each stage, the first line of its docstring (gray when the stage is not run), and the steps of the current stage show what each table accomplishes: the new class attribute `Table.description` (a short sentence, also settable on an instance) or, if it is None, the first line of the docstring of the class itself. In the steps, the clocks are right-aligned and the time expected to remain (`+24s`) is a column of its own, also aligned. In a wide terminal the table that is computed is at the bottom of its column, which is at least 8 rows tall so that the box does not change its height with the number of machines.
- **Fix (output captured by other code is not logged):** `print(..., file=out)` and `print` under `contextlib.redirect_stdout` write to that stream instead of the log. dill disassembles functions with `dis.dis` while it captures the standard output, and that disassembly was shown in the log (a block of `LOAD_FAST` lines).
- **Change (stage titles):** the section of the stages has no title in the border; its column headings (`stages`, `current stage`, `current table`) are bold in the regular color, and the number, name and detail of the stages that this run does not run are gray like their checkbox.
- **Fix (image of `enb run` per project folder):** the name of the container image was made only from the name of the project folder, so two projects in folders with the same name on one machine (e.g. two `exp/`) shared it and one run replaced the image of the other. It now ends with a short hash of the folder's real path (`enb-run-exp-1a2b3c4d`). The first run of each project builds its image again under the new name.
- **Change (`enb run` messages in its box):** the box of `enb run` has the lines that it used to log before and after it (`the enb source in ... changed, updating the copy`, `starting <stage> in the container...`) as rows of its own; when a live box is cleared they are logged, as before, with `-v`.
- **Change (screen for `enb run`):** with `-v` or more in a terminal, a stage run by `enb run` uses the alternate screen of the terminal for its progress, so that nothing of the live box is left in the scrollback and it is always drawn from the top line, with the same size. At the bottom there is a log area with the messages, each with the time since `enb run` started (`+00:12:34`), that can be scrolled with PgUp, PgDn, Home and End. When the stage ends the screen is given back and the terminal gets the log, one line per table (with `-vv`) and one for the stage (with `-v`) with their time and number of rows, and the final box. In a wide terminal (about 150 columns) the table that is computed is a third column, `current table`, next to the stages and the current stage. `live_screen = False` (or `--live-screen=False`) draws the progress in the scrollback as before.
- **Change (jobs as blocks):** in the live box the jobs of each machine are not a bar but a block per CPU, `■■■■□□□□ 4/8`: full for those that run, `▣` for those that have a CPU but wait for memory, and empty for the idle ones. With more CPUs than room, a character is a group of CPUs and its height is the share of them that run (`▁▂▃▄▅▆▇█`); the group size is the same for all the machines, so the lengths are proportional to their CPUs.
- **Change (the box of the settings, compacted):** the first section of the live box has `enb` and the absolute path of the project folder (`enb run` gives it to the stage in `ENB_PROJECT`, else it is the working folder) in its title, and then only what says how the run computes: `save` (how often the results are stored), `limits` (CPUs and memory) and, if they are not the default, the `options` (cohort, quick, force, render only). The datasets, plots, analysis and persistence folders and the cluster file are not listed any more, since they are those of the script. The machines come after it, then the stages, and the time of the group of the running stage (`3` when `3.4` runs) is not shown.
- **Change (CPU, RAM, swap and disk in the machines, progress box in the current stage):** the box of the live progress (with `-v` or more, in a terminal) has the CPU, RAM, swap and disk bars of each machine in its line of the first section (one machine is listed too), next to its state. The progress box of the table is at the bottom of the `current stage` column, so it is narrower, and it keeps the rows bar, the `Save` bar, the speed and the jobs of each host; in a terminal that is too short or too narrow for it, it is drawn below the box as before. The box of `enb run` and of the tables without the live box are unchanged.
- **Change (checklist colors and layout, `enb run` box):** the current stage or step is bright green and does not blink, the ones done in this run are a darker green. The stage tree and the steps of the current stage are two columns with a divider and the headings `stages` and `current stage`; the running table has the time expected to remain after a `+` next to its time. The box of `enb run` (container and machines) is cleared when the stage starts or the run is interrupted, so that no box of it is left on the screen (also not a half drawn one); the machines that did not answer are then logged as warnings.
- **Change (save countdown):** the `Save 4m12s`, with a line of the bar always left at each side of it countdown is a bar of its own, set apart from the bar of the rows by a space and aligned with the disk bars of the hosts below it: its text is the time remaining until the next store, and its amber fill is the part of that time that has already elapsed since the last store (it is no longer the fraction of the batch computed, and has no `|` mark).
- **Change (progress box):** the names of the hosts are right-aligned in their column, and the line plot of the speed is before its `12.35 rows/s` text (it is shown from 120 columns; narrower, only the text).
- **New (names of the stages, convention for the docstring):** the checklist of stages shows, after the number of each stage, its name (the file name without the number and `.py`). The convention for projects, written in `doc/agent_guide_experiments.md` and in the agent skill (`enb_skill.md`): the first line of the docstring of every stage is a short, descriptive sentence of what it does. The compacted form shows the name of the current stage only.
- **New (checklist of the steps of a stage, `enb.step`):** the settings box that stays above the progress of the running table has a `steps` row with a checkbox for each thing that the stage does: the tables that are computed (listed when they start), the tables and plots of the analyses that the script declares (listed as soon as they are declared, so that the boxes that are still empty are seen, and what `enb.run_stage` does when the script ends) and the code in `with enb.step("name"):`. `enb.steps()` has them as data (`kind`, `label`, `detail`, `state`, `seconds`, `runs`). Checked boxes are green, the current one blinks, the ones to come are regular and the discarded stages gray. The stages use checkboxes too, in a tree: the groups `X` of stages `X.Y` are one row each (with their time and number of stages), and only the group of the current stage is expanded. Where the terminal has the height, the tree is on the left and the steps of the current stage on its right, one row each with the times after a clock, aligned (`☑ 0  ⏱ 2m05s`); else all the stages and steps are in one row, without times. The box is made of the sections machines (cluster), run (settings) and stages, in that order, with the progress of the current table below it; the box of the end of the stage keeps the section of the cluster. With this checklist (in a terminal, with `-v` or more) the progress box of a table that ends is cleared instead of left behind, and when the stage ends the box is written once with everything that was done. A table that runs inside a column function, or in a worker, is not listed.

- **Change (`enb run` box, container and machines):** while the container is built the box has a bar with the step that is running (`━━━━━━──────  25%  step 3/12: RUN pip install`), and the machines are quantified: their CPUs (`8 of 12 CPUs` if the cluster file limits them), RAM with its floor (`33 GB RAM, 20% free`) and NVIDIA GPUs, read from each machine by ssh once it answers (the head is read locally). Machines that do not answer keep the configured values. The images that the nodes build while the stage runs have no steps to show yet: their state is in the progress box.

- **Fix (`enb run` stalled in silence):** after the box of `enb run` there was no sign of what the stage waited for while it started. From `-v`, a line says that the container starts, and in the stage a line with a spinner and the seconds says what is waited for before the first table shows its progress: starting ray and the nodes of the cluster that have joined (`Waiting for the nodes of the cluster to join (1 of 2)  12s`). The line goes away when the wait is over; without a terminal each text is logged once.

- **Change (settings box, stages and cluster):** with `-v` or more, in a terminal, the box of the settings is no longer written once at the start: it stays above the progress box of the running table (the one report that is live), drawn again with it, so it follows `enb.config.options` and the state of the machines. Its border has no stage name. It starts with a checklist of the stages of the project with the time that each took: the ones already run have a checked box, the current one blinks, the ones still scheduled are in the regular font and the ones that this run does not run are gray (a group of three or more `X.*` that are all discarded is just `X`). `enb run` gives each stage script the plan and the times in the variables `ENB_STAGES`, `ENB_STAGE`, `ENB_STAGE_TIMES` and `ENB_STAGE_STARTED` (a stage run by hand shows the stage scripts next to it as discarded). With a cluster, a section lists its machines with a dot (green when in the cluster), role, CPUs and state. Without a terminal the box is written once, as before, with the stages.

- **Change (progress box, batch bar):** a small bar at the end of the line of the rows, over the disk bar of the lines of the hosts, shows the batch (chunk) that is being computed, with the time until its results are stored (`save in 4m12s`). What the table is doing when it does not compute rows (loading, saving, preparing, measuring, RAM full or low) is written in this bar instead of in the bar of the jobs, which only counts the jobs now. It is left out of narrow boxes.

- **New (statistics where every group weighs the same, `weight_by`):** `weight_by=<column>` (with `weight_mode="group"`, the default, or `"group_means"`) in the plots of `enb.Analysis`, in `ScalarNumericAnalyzer` and in `ScalarNumericJointAnalyzer`: the rows pooled in each statistic (a group, "All", a cell of a joint table) are split by the value of that column and every part weighs the same, however many rows it has. The mean is the mean of the means of the parts; the standard deviation is that of the rows with those weights, corrected for weights so that it is the usual one when the parts have the same size (`"group"`), or that of the means of the parts (`"group_means"`). Histograms and CDFs add each row with its weight, the median is NaN and the extra statistic `<column>_groups` has the number of parts. The boxplot, the histogram with counts and the other analyzers refuse the option instead of ignoring it. See "Statistics in which every group weighs the same" in the documentation.

- **Change (`enb run` output, `-v` and more):** one box, redrawn in place while the container is checked or built and the nodes of the cluster are checked, replaces the many messages of those steps (container up to date, the dataset entries of each node, the firewall rules, checking the nodes, running the stage). When the stage starts the box stays as a record of what was booted: the container and the machines as configured (CPUs, RAM floor, which datasets), with a note on the node that did not answer. The firewall rules are only in `enb run --dry-run` (and the debug level). The messages of the nodes that build or receive the image while the stage runs are at the debug level: the progress box of the stage shows the state of each node live. Where the output is not a terminal the box is printed once, when the stage starts.

- **Change (settings box):** the box of the settings that a stage shows no longer lists the machines of the cluster (their state went stale: the progress box shows it live) and writes the plots and analysis folders in full instead of `plots/…`. The datasets filters of the nodes are shortened when they are long (`only mhdc, aviris_moffett, sparks, … (6)`).

- **New (`memory_limit`, one value for the memory of the rows):** the memory that rows may use is given by a single option, `--memory_limit` (also the `memory_limit` parameter of tables and experiments, and a `memory_limit` column of the cluster CSV): a percentage of the RAM (`90%`, the default), a fraction (`0.9`) or a size (`24GB`, `512M`). Above the RAM (`120%`) the swap may be used up to the limit; `0` or `off` disables it. In `enb.ini` write `memory_limit = 90%%` or the fraction. `ram_fraction` (option and parameter) is its former name and keeps working; the `ram_floor` column too (a `memory_limit` of 1 minus it). Per machine in a cluster, only percentages and fractions can be given.

- **Change (progress panel):** the limit of the memory has one mark (`|`), in the bar where it falls: the RAM bar, or the swap bar if the limit is above the RAM. The swap bar of a limit within the RAM is dotted all along, without a second mark.

- **Change (progress panel):** the times in the top right corner (`43.0s ⏱+ 01m 02s`) keep a constant width: it grows with the longest text so far, and it does not shrink when the expected time goes or the digits get fewer, so the label does not move or flicker.

- **Change (`enb run` clusters):** a node that has to build its image no longer delays the first stage: the stage starts with the nodes that are ready, the progress box shows the builder as `building`, and it joins when its image is built (as nodes that were off join later). The head does not wait for it at the start either.

- **Change (cluster nodes build the image by default):** the `image_source` column of the cluster CSV is now `build` when it is empty: each node builds the image with its own engine (it needs internet access, and nothing is built again while the inputs do not change), so a row without the column never sends the image. Write `send` in that column for the nodes that the head should send its image to (before, that was the default). A node with its own `image` still gets neither.

- **Fixed (`enb touch`, `enb run`, `enb report`):** the number after the point of a stage is a whole number, so `s4.10_*.py` now comes after `s4.9_*.py` (it used to be read as 4.1 and came before). A selector such as `4.10` or `4.2-4.10` follows the same rule.

- **Change (progress panel):** the speed has its own column in every line of the box: `12.35 rows/s` (no "Speed:" label: the unit says it) and a line plot of it over the run, first in the line of the rows (the whole computation) and aligned below in the line of each host (what that host computed), all plots on the same scale (higher is faster). The rows bar no longer has the speed: it reads `Progress: 45.0%`, and the part of it that was loaded from persistence is a dotted line. The labels of the bars (jobs, CPU, RAM, swap and disk) have a fixed width whether the figures have 1 or 2 digits (`Jobs:  1/12`, `Jobs: 12/12`), so that they line up in all the lines. Narrow boxes (under 100 columns) have no speed column, and under 120 only its text.
- **Fix (progress panel):** the estimated remaining time no longer disappears when rows take longer than 30 s: it is estimated over a period that stretches with the longest wait for a row so far. Slow speeds are shown as time per row instead of `0.00 rows/s`. The remaining time is next to the elapsed one, in the corner of the box.

- **Fix (ray clusters):** a run no longer fails with `Network is unreachable` when a machine has no route to the internet. `enb` used to learn the address of each machine from its route to `8.8.8.8`; it now uses the address that ray was started with, and `enb.tools.get_node_ip` only reads the network interfaces.
- **New (splits of a plot):** the `splits` option of the plots (`enb.analysis.AxisSplit`) adds axes on the north, east,
  south and west sides of a plot, each with its own range and scale along one axis, e.g. a broken y axis with a box for
  the large values, or a box on the right for the tail of a histogram (see "Splits: a tail with its own scale"). Every
  axes is a whole box with a gap to the next one, and two small slashes in the middle of each gap mark the break
  (`break_marks`, default True); tick labels that would overlap are left out in any combination of sides. For
  now only for plots with all the groups in one axes: not with `facet_by`, `combine_groups=False`, cells of a `Grid`,
  nor surfaces, contours, colormaps and tables, which give an error.
- **Change (log messages, memory of the nodes):** with ray, nothing is printed about rows waiting for memory in their
  nodes (the documentation explains it, see "Memory of the nodes of a cluster").
- **Change (progress box, rows of each computer):** the rows computed by each computer are a number next to its name,
  aligned across computers, instead of a bar at the end of its line (once done, with the share and the failed rows;
  narrow boxes leave the share out). The label telling how many rows wait for RAM is gone: the jobs bars count the
  rows that compute, not those that wait.
- **Change (minor ticks and subgrid):** numeric axes keep their minor ticks and subgrid when they have custom ticks
  or tick labels, the same ones as without them. Discrete axes (text, true/false, names of groups) have none. The x
  axis of a column with `hist_label_dict` counts as discrete (and such plots no longer fail when no `x_tick_list` is
  given). `render_plds_by_group` takes `x_discrete` and `y_discrete` to say which axes are discrete.
- Histograms: `symmetric=True` (`histogram_symmetric`) puts 0 at the middle of a bin, whatever the bin width is.
- **BREAKING CHANGE (a value of the wrong type fails its row):** a row with a value of another type than its column
  (e.g., text in a column of numbers) is now a failed row: it is not stored, the other rows are computed and saved,
  and a later run computes it again. Before, `get_df` raised `ColumnEncodingError` when saving and the rows of that
  save were lost. The expected type is what the column properties declare (`object_class`, `has_dict_values`,
  `has_iterable_values`, `nan_is_valid`; before, e.g. a list in a dictionary column was accepted), else that of the
  stored values, else the most common one among the computed rows. It is also checked in tables that are not stored.
  `int` and `float` together are fine, and a column that returns numpy arrays in every row is still an error.
- **Change (failed rows: dependent tables are not computed):** a table that takes its input from a table with failed
  rows (`SummaryTable`, `dataset=`, `target_indices=`, the files of an experiment, the versions of a
  `FileVersionTable`) is not computed, and `get_df` returns it empty. It is known when the input is (derived with
  pandas from) the returned DataFrame, or its index; not when a script builds it in another way or a column function
  reads another table. The end of the script lists what was not computed and what was computed after the failure.
- **New (memory of the nodes of a ray cluster):** with ray, the rows of each node now wait while its memory is low,
  instead of running one per CPU whatever they need. One row per node always runs; another one starts only while the
  available RAM, minus what rows are still expected to allocate, stays above a floor (and `/dev/shm` is not almost
  full), one decision at a time. The floor is what `ram_fraction` leaves free (10% by default; with `ram_fraction` 1 or
  more the RAM is not looked at), or the new `ram_gate_floor` option; `--ram_gate False` turns it off. A row that waits
  long is started again, in another node if one has a free CPU. The jobs bars of the progress box count the rows that
  compute, not those that wait, and their waiting is not part of their time. See "Memory of the nodes of a cluster" in the documentation.
  Until what rows need is known, few run at once: 2 of a kind, twice as many for each one that finishes, and more
  only while the memory of the running ones does not grow (4 after 30 seconds, 8 after 90, 16 after 210...), so
  that rows that allocate their memory long after they start do not fill the node before that is seen. Rows of very
  different input sizes are each counted for what their own size needs, not for what the biggest running one holds.
- **New (`ram_floor` column of the cluster CSV):** the fraction of the RAM of one machine, the head included, that its
  rows keep free, e.g., a larger margin for a computer that is also used for other things. It holds back the rows of
  that machine even with `ram_fraction` 0 (`ram_gate False` still turns everything off), and it is a fraction of the
  physical RAM, also in a container. Machines without a value work as before. With `-v`, the box at the start shows the
  floor of each machine.
- **Spread bars:** `enb.analysis.Scatter` and `Line` of two numeric columns (and `TwoNumericAnalyzer`) take `x_spread=` and
  `y_spread=`: `"minmax"`, `"iqr"` or a pair of quantiles, instead of the bars of one standard deviation. They go through
  the point of each group, or through each point of a line (`x_spread` needs `targets=` or `target_param=`).
  `center="median"` places the points at the median. Infinite samples count: a bar that goes to infinity ends in an arrow
  at the edge of the axes, or where `spread_clip=` says. `enb.analysis.ErrorLines` accepts negative and infinite lengths.
- **Markers for some groups, lines for others:** `draw_as={"Simulation": "markers", "Model": "line"}` (also `"both"`, and
  `"*"` for every other group) in `Scatter` and `Line` of two numeric columns.
- **Reference lines that depend on the data:** the position of `enb.analysis.HorizontalLine` and `VerticalLine` (in
  `extra=`/`extra_plds`) may be a function of the dataframe of the plot (or of each panel), or, with `facet_by`, a dict
  panel value -> position.
- **Fix (group names in legends):** plots that draw the groups together (scatter, line, cdf, stacked histograms, ...)
  failed if no name of a group, series or key could be shown by matplotlib in a legend (the empty string, or a name that
  starts with `_`), and left out of the legend those that shared it with others.
- **Fix (baseline named with the empty string):** a `reference_group` (`baseline=`) called `""` was taken as no baseline
  in several places: no line at zero, `difference vs.` missing from the axis labels, the limits of the column applied to
  the differences, the output files named as those of the plot without baseline (overwriting it), and the baseline kept
  in horizontal bars and in joint tables with `show_reference_group` False.
- **Fix (joint table category named with the empty string):** the CSV and LaTeX tables named the column or row of the
  category `""` "All", so it could not be told from the global one. It keeps its empty name, as in the figure.
- **Fix (colormap without positions):** `ScalarNumeric2DAnalyzer` (colormap of three numeric columns) failed with a
  `TypeError` without rows, or if x or y had no finite value. It now draws an empty matrix, as it does when the data
  column has no value.
- **Fix (plots of lists and dictionaries without data):** `MeanBars` and `Boxplot` of empty (or all NaN) lists or
  dictionaries failed with "min() iterable argument is empty" instead of saying that there is no value to plot; a
  `Boxplot` of only infinite values failed too. If no row had a group (`group_by` a column without values), `MeanBars`,
  `Boxplot` and `Histogram` failed (`ZeroDivisionError`, "need at least one array"): they now draw an empty figure, as
  the other plots do.
- **Fix (empty key in the tables of histograms):** in the CSV and summary tables of the histograms of dictionaries with a
  series per key, the values of the key `""` had no key (a missing value).
- **Fix (analysis of a table without rows):** without `target_columns`, analyzers failed with an `IndexError` if the
  dataframe had no rows. The columns of a numeric type are now analyzed.
- **Fix (joint table without rows):** `ScalarNumericJointAnalyzer` still refuses a table without rows, saying that there
  is no category to tabulate instead of "max() iterable argument is empty".
- **Fix (`HistogramKeyBinner` with NaN or infinity):** a key that was NaN or infinite made it fail (`ValueError`,
  `OverflowError`), as did a `None` value; a single NaN value made all the relative frequencies NaN. Such keys are now
  outside the range, like the other keys out of it, and NaN and `None` values are not added.
- **Fix (`write_latex_table` with NaN or infinity):** the formats `"sci"` and `"d"` failed if a statistic was NaN or
  infinite (e.g. the standard deviation of a group of one row). It is now written as `nan`, `inf` or `-inf`, as the other
  formats do.
- **Fix (`Line` of only infinite values):** `enb.analysis.Line` of lists or dictionaries whose values were all infinite
  failed to draw ("Axis limits cannot be NaN or Inf"). It now draws an empty figure.
- **Fix (global cell of a joint table without values):** with `show_global_row` and `show_global_column`, the cell of all
  rows and columns showed 0 (in the figure and in the CSV and LaTeX tables) when there was no finite value at all. It is
  now empty, as the other cells.
- **Fix (boxplot of one numeric column):** for values of very small or very large magnitude (e.g. 1e-90 and 2e-90), or
  almost equal (e.g. 1e9 and 1e9 + 1e-6), the box, the median, the mean and the whiskers were all drawn at the first value
  of the group. A column that is only true or only false can now be drawn too, and drawing no longer leaves numpy set to
  warn instead of raising on floating point errors.
- **Fix (histogram of a group without finite values):** a group (or a column) whose values are all NaN or infinite, or
  without rows, got empty bars and a marker of the average and its deviation at 0. It now draws nothing, as the other
  plots of one numeric column do.
- **Fix (`sort_by_average` with numeric groups):** horizontal bars and boxplots of groups whose names are numbers (e.g.
  `group_by` a column of integers) failed with a `KeyError` when `sort_by_average` was True.
- **Fix (`enb.analysis.write_latex_table` with infinite values):** a group with infinite values raised a
  `FloatingPointError` (it only worked if a boxplot had been drawn before in the same process). The statistics that are
  infinite or undefined are now written as `inf` or `nan`.
- **Fix (`enb.analysis.Scatter`, `Line` and `TwoNumericAnalyzer`):** the analysis failed with a `FloatingPointError` when a
  column had only one finite value (e.g. one number and the rest NaN or infinite) or values of very small or very large
  magnitude (e.g. 1e-90 and 2e-90), with a `ValueError` for a column of type object mixing integers and floats, and for
  a table without rows.
- **Fix (correlations of `TwoNumericAnalyzer`):** NaN and infinite values were removed from each column on its own, so
  with them in different rows of x and y the correlations, slope and intercept were computed with pairs of different rows
  (wrong numbers, without any warning), and with them in only one column they were all infinite. Only the rows with both
  values are now used.
- **Fix (`enb.analysis.Scatter` and `TwoNumericAnalyzer`, group without finite values):** a group whose x or y values were
  all NaN or infinite got an average point, with its bars, with 0 as the missing average. No average is drawn for it now.
- **Fix (line render mode of `TwoNumericAnalyzer`):** with a NaN in the x column, the line did not follow the order of x
  (e.g. x = 3, NaN, 1, 2 was drawn in that order), and a table without rows raised an error. Rows without x are now left
  out of the line.
- **Fix (`average_identical_x` of `TwoNumericAnalyzer`):** one NaN y among the rows with the same x made their point NaN,
  so it disappeared from the line. The point is now the mean of the others, as in `enb.analysis.Line`.
- **Fix (`baseline=` in lines of integers):** `enb.analysis.Line` and `TwoNumericAnalyzer` with a baseline (reference
  group) failed with a `TypeError` for an integer y column whose baseline means are not integers.
- **Fix (`baseline=` with infinite values):** an infinite value in the reference group made its mean infinite, so a
  `Scatter` with a baseline had all its differences NaN and its y axis from 0 to 0, and a `Line` lost the points at that
  x. The baseline is now the mean of the finite values of the reference group.
- **Fix (`enb.analysis.Line` with `baseline=` and x values that are not those of the reference group):** an x that the
  reference group does not have (e.g. 1.01 when it has 1.0) raised a `KeyError`; it is now a `ValueError` that says which
  x of which group is missing. Rows without x, which have no baseline, are no longer counted in the statistics of the
  differences with their original y.
- **Fix (`enb.analysis.Colormap`, `Surface`, `Contour` of numeric columns):** values of very small or very large
  magnitude (e.g. 1e-90) in any of the three columns raised a `FloatingPointError`.
- **Fix (`enb.analysis.Colormap` of numeric columns with NaN values):** one NaN among the values of a bin left the whole
  bin empty, while the statistics of the table were those of the other values. A bin is now the mean of the values that are
  not NaN.
- **Fix (`baseline=` of `enb.analysis.Colormap`, `Surface`, `Contour`):** an infinite value in the reference group erased
  the differences of all groups; the baseline is now the mean of its finite values. A reference group that does not exist
  was ignored (the plot showed the values, not differences); it is now a `ValueError`.
- **Fix (colors of `enb.analysis.Surface` and `Contour` with `baseline=`):** the color range was that of the values before
  subtracting the baseline, not that of the differences that are drawn (e.g. differences from -1 to 29 were colored in a
  range from 10 to 40).
- **Fix (`enb.analysis.JointTable` with categories that are numbers):** with a baseline, the differences of numeric
  categories were all shown as 0 (or the baseline was ignored if given as a number); with numeric row categories, the "All"
  column was empty; and with a column mixing integers and floats the cells were empty. Categories are now compared as text,
  and the reference category may be given as a number or as text.
- **Fix (`enb.analysis.JointTable` of integers with a baseline):** differences that are not integers raised a `TypeError`.
- **Fix (`enb.analysis.JointTable` with a baseline, cells without it):** a cell whose row (or column) has no value in the
  reference category showed 0.000, as if it were equal to the baseline. It is now empty.
- **Fix (`ScalarNumericJointAnalyzer` with `x_header_list` or `y_header_list`):** the cell of the "All" row and column
  averaged all rows, including those of the categories left out of the lists, unlike the rest of that row and column.
- **Fix (LaTeX tables of `JointTable` with the "All" row):** the row was written twice.
- **Fix (`enb.analysis.Line` of dictionary columns and `DictNumericAnalyzer` with infinite values):** an infinite value
  raised an error. Infinite values are now left out of the statistics of their key, as in the plots of numeric columns.
- **Fix (`DictNumericAnalyzer` with empty cells):** a row without a dictionary (None or NaN) raised an `AttributeError`; it
  now has no keys, as in `enb.analysis.Line`.
- **Fix (`enb.analysis.HistogramKeyBinner`):** bins narrower than two decimals got the same name, and their counts replaced
  each other (lost counts); so did all the counts with `min_value == max_value`. The names now have as many decimals as
  needed. An empty dictionary with `normalize=True` gives zeros instead of a `ZeroDivisionError`.
- **Fix (`enb.analysis.Colormap` of dictionaries and `Histogram(style="heatmap")`):** they failed with an `AssertionError`
  whenever the matrix did not have as many columns as rows (e.g. three x keys and one y key), as did
  `enb.analysis.MatrixData` with such edges.
- **Fix (`enb.analysis.Histogram` of lists and dictionaries):** integers of a million or more held as floats, and true or
  false among numbers, raised a `KeyError`; keys that differ only after their sixth digit (e.g. 1000000 and 1000001 as
  floats) were added into one of them, leaving the other at 0.
- **Fix (`bin_width=` of histograms of lists):** values that differ only by rounding (e.g. 0.3 and 0.1 + 0.2) made a
  histogram without any bin. There is now at least one.
- **Fix (infinite values in lists and dictionaries):** `enb.analysis.MeanBars` and `Colormap` failed with a
  `FloatingPointError` when drawing infinite values, as did `Histogram` of dictionaries of dictionaries and `CDF` of counts
  with an infinite count. They are now left out, as in the histograms, boxplots and CDF of values.
- **Fix (infinite x values or keys):** `enb.analysis.Line` and `Scatter` of a true/false y failed with an infinite x, and
  `CDF` of lists with infinite values took infinite x limits (the start of its curve was not drawn). Axis limits and ticks
  are now those of the finite values.
- **Fix (`enb.analysis.Surface` and `Contour` of columns mixing integers and floats):** a column of type object holding
  integers and floats was refused as "not numeric", unlike in the other plots.
- **Fix (legend of labeled extra elements):** the entry of a labeled `HorizontalLine`, `VerticalLine`, etc. in `extra=` now
  goes after the groups (before, it was listed between the first and the second one), and it is in the shared legend of
  `facet_by` and `enb.analysis.Grid` (before, each panel drew a legend of its own over its title, and the shared legend
  did not list it).
- **Fix (`enb.analysis.Line` with text or true/false columns):** the rows of a group with the same x now make one point at
  the mean of their y, with a bar for their standard deviation, as in the lines of two columns of numbers (before, all the
  rows were joined). Of a true/false y, the point is the share of true, on an axis from 0 to 1, without a bar.
  `average_identical_x=False` joins all the rows, as before; `show_y_std=` hides or forces the bars.
- **New (cluster nodes can build the image themselves):** with `build` in the new optional column `image_source` of the
  cluster CSV (default `send`: the head sends its image, as before), `enb run` sends the node only the build inputs
  (Containerfile, `dependencies.txt`, enb) and the node builds the image with its own engine, with the base image digest
  and the version of every package that the head got, which are then checked. It is not built again while the inputs do
  not change. The node needs internet access, and the images are not bit-identical (system packages installed by a
  custom Containerfile may differ).
- **Fix (tables with `persist=False`):** when the rows were computed in several chunks, all of them were computed a second time
  at the end (a table without persistence took about twice as long, and more for many rows). Each row is now computed once.
- **Faster start:** `import enb` no longer loads scipy (it is loaded only when a statistic or a compression metric that needs it is
  computed), so scripts, `enb` commands and worker processes start about 0.3 s sooner and use about 55 MB less memory.
- **Fix (plots of an empty table or selection):** a plot whose table has no rows, or whose `where=` selects none, now
  fails with a message that names the plot and says so (before, an error from the statistics appeared). The other
  plots of the run are drawn as before.
- **Fix (`show_count` in plots):** `show_count=True` or `False` now writes or hides the number of rows of each group
  ("A (369)") in every kind of plot with groups, as documented in `enb.analysis.Scatter` and the others. Before, it was
  refused in `Scatter` and `Line` of two columns, and ignored with `facet_by` (there, the legend shows the rows of the
  group in all the panels). What is shown when the option is not given does not change.
- **Fix (`enb.analysis.Histogram` of numbers, one row per group):** the y label now says "Relative frequency" (or "Count"), like the histogram of dictionaries, instead of "Histogram".
- **Fix (`enb.analysis.Line` of a column of dictionaries):** the x axis, which shows the keys, is now labeled "Key" (it had no label).
- **Fix (plots with `facet_by`):** without `fig_width` and `fig_height`, the panels are now 3/4 as tall as wide
  whatever the size of the legend, titles and labels (before, with a legend of several rows they were squashed).
  Explicit sizes are respected exactly as before.
- **Fix (CSV export of bytes):** `export_csv` failed on a column whose cells are plain bytes. They are now written as the
  Python text of the bytes (e.g., `b'\x01\x01'`, readable with `ast.literal_eval`). Reading such a CSV file back
  gives that text, not bytes. `enb csv` still expects the encoded cells of dict/list/object columns only.
- **Fix (what a column may return):** a column that returns a numpy array made `get_df` fail with an obscure message
  about the "truth value of an array". It is now refused, in any column, with an error that names the table and the
  column (declared columns: the column and the value) and says to return a scalar, or a list (`array.tolist()`) in a
  column declared with `has_iterable_values=True`.
- **Fix (a column with values of different types):** a column that returned, e.g., numbers in some rows and text in
  others (or `True` and numbers) gave the original values the first time and text after being stored. The rows of the
  other type now fail (see above).
- **New (warning for stored results of edited columns):** the stored results of a table remember a fingerprint of the
  code of each column function. When a table is run and the code of a column has changed since its values were stored
  (or another table class with the same name shares the folder), one warning names the changed columns and how to
  compute them again (`-f`, or `--overwrite`); the stored values are still used, nothing is recomputed by itself.
  Whitespace, blank lines and comments do not count as changes, nor does the code that a column function calls.
  Stores written before this change have no fingerprints and never warn. Stores written now can still be read by
  earlier versions.
- **Fix (stored results, one file per row):** a row larger than a result file may be (4 MB) lowered the rows per file
  of its table for good, down to one. The rows per file now follow the size of the rows, and neighbouring small files
  are joined at each save (stores that are split already are regrouped the next time they are written).
- **Change (progress box, several computers):** with a ray cluster, the line of each computer, with the rows it has
  computed so far, is shown from `-v` (before, from `-vv`).
- **New (lines with target values):** `enb.analysis.Line(x, y, targets=[0.5, 1, 2], tolerance="10%", group_by=...)`
  draws, for each group and target, one point at the mean x and y of the rows whose x is within the tolerance (a number
  in x units, or a percentage of the target), with bars for the standard deviation on both axes.
  `target_param="target_bpppc"` gathers instead the rows by that parameter of their task (`param_dict`) or column, with
  no tolerance. Rows that are in no point, targets without rows and points that average different numbers of rows are
  reported.
- **Changed (`enb.analysis.Line` with repeated x):** the rows of a group with the same x are one point at their mean y,
  with a bar for its standard deviation, instead of a zigzag through all of them (`average_identical_x=False` for the
  zigzag). The older analyzer calls (`TwoNumericAnalyzer`) are not changed.
- **Fix (line plots of task families):** a row of a task that is in no family (e.g., a lossless codec) made the plot
  fail; those rows are now left out, and the experiment does not need `task_families` for these plots.
- **BREAKING CHANGE (plots: a class is named after what it draws):** every plot specification of `enb.Analysis` takes
  numbers, true/false, text, lists, dictionaries or pictures, or refuses them with `enb.analysis.InputTypeError` (the
  error names the column, its type and what is accepted). `DictLine` is removed (`Line("column")` draws a column of
  lists or dictionaries: the average per position or key over the rows that have it) and `Bars` is renamed `MeanBars`
  (also the start of its file names). The `...Analyzer` classes keep their names and behaviour.
- **Plot inputs:** `Scatter` of one list or dictionary column draws every value of every row as its own point. True/false
  and text are labelled positions (text only on x); rows on the same spot are countable blocks of dots with their number.
  `MeanBars` of true/false is the share of true. `Histogram` takes `mode="counts"` or `"pairs"` (required for
  dictionaries), `show="frequency"|"sum"|"mean"`, `bins=` or `bin_width=` (a narrower last bar shows its true share),
  `style="bars"|"stacked"|"heatmap"` and `order=`. `Colormap` also takes one column of dictionaries with (x, y) keys.
  `CDF` takes lists and `mode="counts"`. Pictures are refused by `Histogram` and `CDF`.
- **BREAKING CHANGE (plots):** a `Scatter` of two numeric columns draws one point per row, without the average of each
  group and its standard deviations (`show_x_std=True` or `show_y_std=True` brings them back). `MeanBars` start at zero
  and have their values written (`show_values=False` removes them). Histogram bars start at zero.
- **BREAKING CHANGE (plot elements):** `PlottableData` is renamed `Element`, `Histogram2D` is renamed `MatrixData`, and
  `HorizontalLines`/`VerticalLines` are removed: `HorizontalLine` and `VerticalLine` take one position or a list (their
  default color is not black). The `modify=` option of the plot specifications is removed: use
  `extra=enb.analysis.Custom(function)`, which runs on each subplot after everything else.
- **BREAKING CHANGE (no automatic note of clipped curves):** curves cut by `y_max` get no note unless asked for with
  `extra=enb.analysis.Callout(at="clipped")`.
- **New elements for `extra=`:** `Arrow`, `Text`, `Callout` (at="max", "min" or "clipped"), `Gap` (distance between
  two curves) and `Custom`. `HorizontalBand(style="gaussian")` fades from 1 to 3 sigma. All lines and arrows take
  `color`, `line_width`, `line_style` and `alpha`; `color=` is no longer ignored by some elements used in `extra=`.
- `tools/migrate_names.py` also rewrites the renamed plots and elements, and lists the uses of `modify=`.
- **BREAKING CHANGE (a failed row no longer raises):** when a column function raises (or does not set its value), the
  other rows of all chunks are computed and saved, and `get_df` returns the table without the failed rows instead of
  raising `ColumnFailedError`. A script with failed rows makes no plots, summaries nor reports, lists the failed rows
  at the end and exits with status 1 (so `enb run` stops before the next stage); running it again computes only those
  rows. New: `enb.tables.failed_rows()`, `has_failed_rows()` and `forget_failed_rows()` (for interactive sessions,
  where failed rows are not tried again until then). Before, the good rows of the failing chunk were lost.
- **Fix (rows lost with their worker or node):** a worker process that died (e.g., killed for using too much memory)
  left the table waiting forever. Now the row is computed again, locally and with ray (where enb, not ray's retry
  limit, does it), and fails for good when it is lost more than 3 times within 12 hours.
- **BREAKING CHANGE (`enb run` clusters: the project is mounted, not copied):** each node mounts the head's project
  folder, read and write, with sshfs in `~/.config/enb/mounts/` (`rsync` and `dpipe`/`vde2` are not needed anymore;
  `sshfs` is now needed in every node). Nothing else is mounted from the head: links that point outside the project are
  resolved in the node's own filesystem, so each node needs its copy of the linked data that it uses. The copies that
  earlier versions left in `~/.config/enb/remote/` of the nodes can be removed by hand.
- **New (`enb run` clusters: nodes are checked before the first stage):** a node that answers but is set up wrong stops
  the run before any stage, with the reason; one that does not answer is left out and retried.
- **New (`enb run` clusters: missing nodes join again):** a node that is off at the start, rebooted or unreachable,
  or that breaks during a stage, no longer stops `enb run` nor is left out: it is tried again after
  `ray_rejoin_seconds` (new option, 60; 0: once per stage), a wait that doubles up to 30 minutes. Whether a node is
  still there is what ray tells the head. Nothing is printed while a stage runs: the progress box shows the state of each missing node (`-v` or `-vv`).
- **New (one box at the start, `-v`):** what was printed when a run started (the `enb settings` block of `-vv`, and
  the messages about starting ray and the machines of the cluster) is now a single box, shown once with `-v` or more,
  before the first progress box: datasets, persistence, outputs, computing limits and, with a cluster, one line per
  machine with its CPUs, state and dataset filter. The messages about ray are in the debug log.
  `TableProgress.nodes` has a new key, `datasets` (the dataset filter of the node). Other reporters get the box as a
  `LogMessage` whose `data` holds what it shows.
- **New (`enb.report_table(title, rows)`):** shows a list of dictionaries as a table in a box of the same style, from
  `-v` and not after a failed row; other reporters get it as data.
- **Fix (progress box, output that is not a terminal):** what was printed after a progress box started on the line of
  its bottom border.
- **New (`enb run` clusters: missing nodes join again):** a node that is off at the start, rebooted, unreachable or
  cannot be set up no longer stops `enb run` nor is left out: while the stage runs it is tried again every
  `ray_rejoin_seconds` (new option, 60; 0: once per stage), and the nodes that joined are checked so that drops are
  noticed. Nothing is printed while a stage runs: the progress box shows the state of each missing node (`-v` or `-vv`).
  `TableProgress.nodes` now has one dict per node of the cluster CSV, also the missing ones, with `state`, `since`,
  `error`, `next_retry`, `rows`, `failed_rows` and `row_seconds` besides what it had. ssh connections and the other
  commands of `enb run` have time limits.
- **Fix (cluster selected or deselected by the script):** setting `enb.config.options.ssh_cluster_csv_path` after
  `import enb` (e.g., to `None` to run on this computer a script whose `enb.ini` selects a cluster) failed with
  `AttributeError: 'ray.ObjectRef' object has no attribute 'ready'`. Whether rows go to ray or to the local pool is now
  decided when they are started, and their results are collected by the engine that computes them.
- **New (progress box, `-v`: rows computed by each host):** the line of each host (this computer, and each node of a
  ray cluster) shows next to its name how many rows it has computed, and once done also their share of all the
  computed rows (`600 (75%)`). This is shown only with several computers, to compare them. Rows loaded from persistence are
  not counted, and rows with a failing column are counted apart (`| 2 failed`). Other reporters that call
  `TableProgress.watch_summary` get `rows`, `failed_rows` and `row_seconds` in `TableProgress.summary`, and
  `TableProgress.node_rows`.
- **Fix (wrong statistics):** a group with exactly two distinct values was summarized as if it were constant (e.g. the
  average of 30, 40, 30, 40 was 30, with std 0). Earlier releases have this bug too: regenerate such analyses.
- **Several plots in one figure:** `enb.analysis.Grid([[a, b], [c, d]], name=None, x_label=None, y_label=None)` draws
  ordinary plot specs in that arrangement, with one legend, shared axis labels written once and axes shared by columns
  with the same x and rows with the same y. `enb.analysis.Image("column")` shows a picture (an image path or an array)
  of the table, alone or as a cell.
- Every plot spec accepts `x_label=` and `y_label=`; `Scatter(..., fit=True)` draws the linear fit (`show_r=True` adds r to the legend).
- **BREAKING CHANGE (file names of `enb.Analysis`):** files are now short and say what is plotted,
  `plots/<script>/<kind>_<y>_vs_<x>[_by_<group>].pdf` (and `.png`; tables in `analysis/<script>/` with the same name).
  Plots that would collide get what tells them apart (or a short hash). The numbered subfolders (`2/`, `3/`) are gone,
  `name=` now sets the file name instead of a subfolder (two different plots of one analysis cannot have the same one),
  and specs with several columns write one table per column. Update the `\includegraphics` of your documents (or give
  `name=`) and delete the old figures; `enb check` lists the new paths. The files written by the analyzers' own
  `get_df` and `plan` keep their names.
- **Plain tables and `enb.Analysis`:** `dataset=` also takes any collection of values (`MyTable(dataset=range(2, 100))`),
  and `enb.Analysis(table)` works for a plain table, also right after `table.get_df(target_indices=...)`.
- **BREAKING CHANGE (module layout and class names; stored results are kept):** the modules were reorganized into packages and three classes were renamed. The former names are gone, with no aliases (the other entries of this version use them). Stored results are loaded as before: nothing is computed again, and no other class was renamed (persistence folders are named after the table classes). Importing `enb` is enough to use any public name below.

  **To migrate a project**, with `tools/migrate_names.py` of the enb repository (it only needs Python), after committing or copying your project:

      python3 tools/migrate_names.py --dry-run path/to/project   # show the changes
      python3 tools/migrate_names.py path/to/project             # rewrite *.py, *.enbt and *.ini

  It skips the `persistence`, `datasets`, `plots` and `analysis` folders, and lists what it could not rewrite safely. Installed plugins (the `plugins/` folder of a project) are rewritten too; installing them again with `enb install` also works.

  | Former name | New name |
  |---|---|
  | `enb.atable.ATable` | `enb.tables.Table` (also `enb.Table`) |
  | `enb.atable` (`SummaryTable`, `ColumnProperties`, `column_function`, `redefines_column`, `Sample`, errors, key helpers) | `enb.tables` |
  | `enb.sets`, `enb.isets` | `enb.datasets` |
  | `enb.declarative.Dataset`, `Cohort`, `DatasetError` | `enb.datasets` (`enb.Dataset` stays) |
  | `enb.compression.png`, `.pgm`, `.fits`, `.jpg`: reading, writing and curation tables | `enb.datasets` (modules `enb.datasets.formats.*`) |
  | `PNGCodec`, `PNGWrapperCodec`, `PGMWrapperCodec`, `PAMWrapperCodec`, `FITSWrapperCodec` (and `FitsWrapperCodec`), `GiciLibHelper` | `enb.compression` |
  | `enb.experiment` | `enb.experiments` (also `enb.Experiment`) |
  | `enb.icompression`, `enb.compression.icompression`, `.codec`, `.wrapper`, `.compression`, `enb.tarlite` | `enb.compression` |
  | `enb.aanalysis` | `enb.analysis` |
  | `enb.declarative`: plot kinds; `enb.Scatter`, `enb.Line`, `enb.DictLine`, `enb.Boxplot`, `enb.Histogram`, `enb.CDF`, `enb.Bars`, `enb.Colormap`, `enb.Surface`, `enb.Contour` | `enb.analysis.Scatter`, ... (`enb.Analysis` stays) |
  | `enb.Table`, the plot kind (`enb.Table` is now the table class) | `enb.analysis.JointTable` |
  | `enb.plotdata`, `enb.render` | `enb.analysis` (module `enb.analysis.draw`) |
  | `enb.plotdata.Table` | `enb.analysis.TableData` |
  | `enb.plugin` | `enb.plugins` |
  | `enb.tcall`; `get_all_subclasses`, `class_to_fqn`, `get_defining_class_name`, `get_node_ip`, `get_node_name` of `enb.misc` | `enb.tools` |
  | `enb.parallel_ray` (`is_ray_enabled`, `is_parallel_process`, `is_remote_node`, `remote_project_path`, `chdir_project_root`), `enb.shared_frame` | `enb.parallel` (`init_ray()` is now `init()`) |
  | `enb.log.warn`, `enb.log.info`, ..., `enb.log.logger` | `enb.logger.warn`, ..., `enb.logger` |
  | `enb.persistence_store`, `enb.column_encoding`, `enb.ram_budget` | private (`enb.tables._storage`, ...); to read stored rows use `Table.load_saved_df` |
  | the rest of `enb.misc`; `enb.cluster`, `enb.log`, `enb.progress`, `enb.reporting`, `enb.settings` (the modules), `enb.cli_help`, `enb.project` | private (`enb._misc`, `enb.parallel._cluster`, `enb._console`, `enb._cli`); `enb.settings(...)` stays |
  | `.ini` sections `[enb.aanalysis.<Class>]`, `[enb.log.Logger]`, `[enb.progress.ConsoleReporter]` | `[enb.analysis.<Class>]`, `[enb.logger]`, `[enb.progress]` (a former name in your `.ini` files gives a warning that names the new one) |

- **New (`Table.load_saved_df(keys=..., columns=...)`):** load only the rows with the given key values and/or only the given columns, reading just that part of the stored table.
- **Fix (synced folders):** files that a table's manifest does not list are deleted only after a week in the folder, so
  a block written on another computer is not removed when it syncs before its manifest.
- **Fix:** results CSVs with numpy scalar representations (written with numpy 2) can be imported, and a line plot whose
  values are all infinite no longer fails.
- **BREAKING CHANGE (row keys; stored results are kept):** the way rows are identified changed. Nothing is computed again: results stored by previous versions are found as before.
  - **The index of the returned tables is the key itself.** `get_df`, `load_saved_df` and `get_df(fill=False, all=True)` return a DataFrame indexed by the key values (it was an internal string such as `"('data/a.raw',)"` in an index named `__atable_index`), and a `MultiIndex` with unnamed levels for several key fields, so `df.loc["x"]`, `df.loc[(path, task_name)]` and `df.loc[path]` work. The key fields are still columns. **To migrate:** replace `df.loc[enb.atable.indices_to_internal_loc(x)]` with `df.loc[x]` (also on `Experiment.dataset_table_df`); do not use `df.index.name`, do not parse the index, and use `df.reset_index(drop=True)` to get a positional index (without `drop=True`, the unnamed index becomes a column that pandas names `index`, or `level_0`, `level_1`..., instead of `__atable_index`). `indices_to_internal_loc` only describes how keys are stored; it no longer looks at the disk.
  - **Only path fields are rewritten.** A path field's values are relative to the project root whether or not the file exists (relative paths are taken as relative to the root), and column functions receive that form. The file field of file tables and experiments, and the key of tables created with `dataset=`, are path fields; declare others with the class attribute `path_fields` (True for the first field, a name or a list of names) or the `path_fields=` argument. The values of other fields are never rewritten (before, any string that named an existing file or folder was). **To migrate:** a plain table without `dataset=` whose keys are paths (e.g. `get_df(target_indices=glob.glob(...))`) should declare `path_fields = True`, so that absolute and relative spellings give the same row and the stored results do not depend on where the project is.
  - **`sample` of tables with several key fields** (column functions and `ExperimentTask.apply`) is an `enb.atable.Sample`: a tuple, as before, that also has an attribute per key field (`sample.file_path`, `sample.task_name`) and, in experiments, `sample.task` (the task object) and `sample.file` (the file's row of the dataset table). Single-key tables receive the value itself.
  - **`Experiment.get_df(files=None, fill=None, overwrite=None, chunk_size=None, all=False, tasks=None)`** (and `fill`): `files` is the former `target_indices` (still accepted, deprecated); `tasks` selects tasks (objects or names); `all=True` returns every stored row with the stored file properties. Subclasses that override `get_df` and call it with `target_indices=` keep working. In `FilePropertiesTable` and `FileVersionTable`, `fill` now defaults to None as in `ATable` (compute unless `no_new_results`/`--render_only`; it was True), `FileVersionTable.get_df` accepts `all=True` and absolute paths, and both accept `progress_tracker`.
  - The group header of the LaTeX tables of `ScalarNumericJointAnalyzer` summaries no longer spaces out the letters of the group name.
- **Fix (several small bugs):** `enb.config.report_configuration()` raised `NameError`; installing a `make` plugin on macOS did not fall back to `Makefile.linux`; giving the same `group_description` to two options of a group failed an assertion, and the error of an invalid `@property_class` method was an `AttributeError`; a `set_` column function that returned a value failed the row instead of warning; `FileVersionTable.get_df` ignored `fill` and `fill(chunk_size=...)` of a version table raised `TypeError`; `PlottableData2D.shift_x` moved the y values; `LineData.render` and `HorizontalBand.render` failed without `axes`; `ErrorLines(cap_size=None, line_width=None)` raised `AttributeError`; an unsupported PNG data type raised `TypeError` instead of `ValueError`; `enb.isets.dump_array` only created the parent folders of `str` paths. The `get_df` methods of the tables are annotated as returning a `DataFrame` (not `DataFrame | None`).
- Type annotations were added to most function signatures of the library, and to the clear ones of the plugin codecs (no change of behavior).
- **Documentation (`sample`):** the manual, the templates and the front page name the second parameter of the column functions (and of `ExperimentTask.apply`) `sample` instead of `index`. It is passed by position, so existing code does not change.
- The `RAY_*` environment variables of the head (for example `RAY_local_fs_capacity_threshold`) are also set in the ray nodes' containers.
- **Change (options that were silently ignored now work or are rejected):** (1) these options of the plots declared with `enb.Analysis` had no effect and now reach the figure: `horizontal_margin`, `vertical_margin`, `legend_column_count`, `semilog_y_min_bound`, `semilog_y_base` (the base of a plot wins over that of its column), `group_row_margin`, `show_legend=False` on `enb.CDF`, `main_line_width` on `enb.Line`, and `bad_data_color` on `enb.Colormap`. (2) Options that a kind of plot never uses (e.g. `show_individual_samples` on `CDF`, `main_line_width` on `Scatter`, `y_min` on `Boxplot` or `Bars`, `semilog_y` or `show_grid` on `Surface` and `Contour`, any axis option on `Table`, `combine_groups=False` on `Boxplot`, `Bars` or `CDF`, `global_group_name` outside `Table`, `show_reference_group` without a `baseline`, `combine_groups` and others in a plot with `facet_by`) are now an error when the plot is declared, naming the option, instead of being accepted and ignored; giving an option the value that it has by default is still fine. `output_analysis_dir` is also accepted by `enb.Table` and `enb.DictLine`. (3) `no_new_results` (`--render_only`) now also applies to `Experiment` and `CompressionExperiment` (their `get_df(fill=...)` default is now None: fill unless `no_new_results`), and giving both `csv_dataset_path` and `dataset_info_table` is an error (the first was ignored).
- **Fix (figure size of the plots declared with `enb.Analysis`):** `fig_width` and `fig_height` of `enb.Scatter`, `Line`, `Boxplot`, `Histogram`, `CDF`, `Bars`, `Colormap` and `Table` were silently ignored (they only worked in facets, `Surface` and `Contour`): they now give the size of the figure of every plot, in inches. A plot that gives neither keeps the size it had (the height of `Bars` still grows with the number of groups, unless `fig_height` is given).
- **Change (missing dataset folder):** `enb.atable.get_all_input_files` (and so a table or experiment without `dataset=` whose dataset folder does not exist) raises `enb.declarative.DatasetError`, with how to fix it, instead of silently using the running script as the only sample.
- **Fix (configuration, `.ini` files):** the `.ini` value of `plot_dir`, `analysis_dir`, `base_tmp_dir`, `external_bin_base_dir`, `project_root` and `extra_ini_paths` was ignored (the option had a default in the code, so the file was never asked; `output_plots_dir` was a dead key); now the order is command line, then `.ini` files, then the default computed from the script's location (`None` in an `.ini` file means that default). `extra_ini_paths` in an `.ini` file lists further files to read (relative to that file's folder). The working dir of a script is its `project_root`; `~` is expanded in paths.
- **Fix (booleans):** `no_new_results = no` was read as true, and `--log_level_prefix False` as true; the boolean options of the command line and of the `.ini` files accept `true/false/yes/no/on/off/1/0` in any case and refuse anything else.
- **Fix (configuration errors):** an invalid value in an `.ini` file (`quick = yes`, a missing directory, ...) stops enb with one line that names the file, the option and the value (it was a traceback, or a usage dump); a lone `%` in an `.ini` file no longer crashes the import (the file is ignored with a warning that says to write `%%`; `100%%` is a literal `100%`). The count options (`quick`, `verbose`, `force`) given on the command line replace the value of the `.ini` file instead of adding to it.
- **Fix (command line):** enb no longer accepts abbreviations of its options, so that a script can have `--plot` while enb has `--plot_dir`; a misspelled enb option on the command line (`--persistence_dr`), an unknown key in the `[enb.config.options]` section of an `.ini` file, and `options.quik = 1` print a warning with a "did you mean" suggestion (naming the file for `.ini` files). Other arguments of the script are left alone.
- **Fix (`selected_log_level`):** it was overwritten by `verbose` and never took effect; it is now the level shown without `-v` (each `-v` shows one level more), also from `--selected_log_level` and the `.ini` files, and `warning` and `informative` are accepted as names of levels (`--selected_log_level warning` was a `KeyError`).
- **Fix (`preshutdown_wait_seconds`):** the wait before shutting ray down was always zero (the condition was inverted).
- **Fix (settings report, `-vv`):** paths are shown as they are used (relative to the project root; `~/...` for the home folder when outside of it, `/home/<user>/...` for other users), so the user name is never shown.
- **New (automatic `cohort` column):** every table built from an `enb.Dataset` created with named cohorts (`ATable(dataset=...)`, `Experiment`, the compression experiments, and their file properties tables; an experiment gets it from its file properties table) has a persisted string column `cohort` with the name of the cohort of the row's file, so that `enb.Analysis(table)` can use `group_by="cohort"`, `facet_by="cohort"` or `where=` on it without any code. A table has one row per file: a file that is in several cohorts gets the first cohort in declaration order (among those selected with `--cohort`); passing one cohort (`dataset=data["scenes"]`) gives its name to all rows. A dataset without `cohorts=` adds no column (stored tables and outputs do not change), and a `cohort` column defined by the table itself wins. The column is checked against the current cohorts in every run: if the cohorts were redefined after the rows were stored (another glob, a new or renamed cohort, a different order), only the `cohort` cells that changed are computed again and stored, never the other columns; a table stored before gets the column like any new column. It is listed by `enb check` and in `enb.Analysis(...).available_columns()`. New `Dataset.cohort_names()`, `Cohort.cohort_names()` and `Cohort.has_cohorts`.
- **Change (`ieee` style):** plots with this style have a grid and a subgrid by default (`show_grid=False`, `show_subgrid=False` remove them).
- **New (cohorts in the cluster file):** the `datasets` column accepts `cohort:name` (or `cohort:a|b`), the cohorts of the `enb.Dataset` of the script, besides a regular expression.
- **Change (packaging):** the git hooks and the generated `MANIFEST.in` are gone: `setup.py` packages the git-tracked files under `enb/`; `tools/contrib_sha256.py` updates the hashes of `contrib/`, and a test checks them.
- **Fix and new (`DictLine`):** the keys are plotted next to each other, in order, also when they are numbers (their default ticks, labelled with the keys, used to be misplaced); `x_by_key_value=True` places numeric keys at their value.
- **Fix (baseline plots):** line and scatter plots against a baseline were clipped to the `plot_min`/`plot_max` of the column, which hid the negative differences.
- **Documentation (getting started):** the compression-project tour (formerly "Tour B", `walkthrough_b`) is now the page `getting_started`, the first one of the manual (front-page button "Get started"); the concept-by-concept pages are the "Manual" section (`walkthrough`).
- **New (`dataset=` in the compression experiments):** `CompressionExperiment`, `LosslessCompressionExperiment`, `LossyCompressionExperiment`, `GeneralLosslessExperiment` and the other subclasses accept `dataset=` (an `enb.Dataset` or one of its cohorts), as `Experiment` and `FilePropertiesTable` already did. It behaves exactly as passing the same files as `dataset_paths` (same rows, same indices, same persistence); giving both raises a `ValueError`. The file properties table of the experiment (e.g. `ImagePropertiesTable`) receives the dataset too, and `enb check` and `enb.Analysis(experiment)` report it. A custom `dataset_info_table` class that does not take `dataset=` keeps working. Tour B of the manual uses `dataset=`.
- **Fix (declarative `get_df`):** `get_df(None, False)` and `get_df(fill=False, all=True)` of a table with a `Dataset` no longer fail (positional and keyword arguments are treated alike); the table remembered for `enb.Analysis(table)` is also updated by `get_df(overwrite=True)`, is not used when the class of the table defines its own `get_df`, and no longer travels with the table to the worker processes (nor into copies).
- **Fix (exit hooks):** the analyses that a unittest or pytest run declares are not drawn when that runner ends; the writer lock of a table that is computed while the script ends (e.g. by `enb.Analysis(table)`) is released instead of being left in `persistence/<Table>.parquet/`; the exit hook of the pool of workers is registered when enb is imported, so that it runs after the plots of the script are drawn.
- **Fix (plots):** `selected_render_modes` and `column_to_properties` given to a plot specification (options that were accepted and ignored) are refused when the plot is declared, with a message that says why. `copy.copy` and `copy.deepcopy` of an `enb.Analysis` raise a clear `TypeError` (they used to return a stand-in object), and what a worker receives in its place says what it is.
- **Fix (LaTeX tables of `enb.Table`):** the header row is followed by `\midrule`; it was followed by a second `\toprule`.
- **Fix (`python -m enb run -h`):** it shows the help of the command, as `enb run -h` does, instead of the options of the library.
- **Fix (`SystemExit` in a column function):** a `sys.exit()` inside a column function (also in the code of a codec or task that it calls) is a column failure (`ColumnFailedError`); it used to kill the worker, and `get_df` waited for its result forever.
- **Change (Python version):** `python_requires` is `>=3.10` (the code uses `X | Y` annotations; the documentation already said 3.10); `agent_guide_experiments.md` no longer says that a CSV is written when the process exits (use `enb csv`).
- **Change (`enb.Analysis(style=...)`):** it also takes a list (or tuple) of styles, composed from left to right (e.g. `style=["ieee", "ggplot"]`); before, a list was nested and failed. The manual's "Using styles" shows the same plot in six very different styles (a small gallery with arrows) and lists the available styles and color scales compactly (enb, matplotlib, seaborn).
- **Fix (tables of two categories, `enb.Table` / `ScalarNumericJointAnalyzer`):** a combination of categories without data (e.g. a row whose only data belongs to a category hidden with `x_header_list`) made the run fail with a `KeyError` or a `float('')` error when the global row or column was shown or when `highlight_best_row` / `highlight_best_column` was used; it is now an empty cell that is never highlighted. The manual shows the declarative form of the table with these options.
- **New (templates with native code):** `enb install native-c <dir>` and `enb install native-rust <dir>` (tag `native` in `enb install --list`) install a small C library (built with `make`) or Rust crate (a `cdylib` with no external crates, built with `cargo`), `ctypes` bindings that pass numpy arrays to it without copying (any dtype of eight, contiguity and byte order handled, return codes turned into exceptions, panics caught in Rust, GIL released), an `Experiment` and `ExperimentTask` whose columns call the kernels from enb's worker processes, a declarative script with plots, a micro-benchmark (native vs numpy vs pure Python), a self-check and a README with the ownership, thread and error-handling rules and how to adapt it to C++ or to PyO3. Without a compiler or `cargo` the installation still copies the files, says what to install, and the example falls back to numpy. New manual page "Native code (C, C++, Rust) in your experiments" (`native_code`).
- **New (option `--keep_removed_columns`):** by default, the stored columns that a table no longer defines are dropped from its persistence the next time rows are stored (columns that are added are always computed). With this option (or `keep_removed_columns = True` in an `enb.ini`) they are kept: rows stored later leave them empty and the stored rows keep their values. `enb check` tells which stored columns are no longer defined and what will happen to them.
- **New (`enb check` reports the state of the tables and the plots):** besides the datasets, `enb check` now tells, for every table of the script, what its persistence has stored (rows and size on disk; for tables with a dataset, how many of the rows that `get_df()` would compute are already stored; columns that are new or no longer defined; columns with empty cells that will be computed again), and lists the plots. Nothing is computed: only the manifest and the keys of the stored rows are read (`ATable.persistence_status()`, which can be called from any script). An `Experiment` no longer computes its file properties in check mode.
- **New (plots are validated when they are declared):** `analysis.plot(...)` raises `ValueError` right away for an unknown option (`legend_colum_count`, with a "did you mean ..." suggestion) or a column (also in `group_by`) that the table does not have, instead of failing after the table was computed. `enb check` reports the same problems for plots added in other ways.
- **New (plot `name=`):** every plot specification takes `name=`, the subfolder of the plots and analysis folders where its files go. Plots that would write the same files (e.g. two `Boxplot`s of the same column that differ in `where` or in `transform`) now get a folder of their own automatically (the name of the transformation or a number, logged at the info level) instead of silently overwriting each other.
- **Fix (declarative scripts):** `enb.run_stage()` no longer prevents the plots declared after it from being drawn at exit; a script that ends with `sys.exit(<error code>)` no longer runs its pending analysis.
- **`enb.settings()`:** the settings of a run as an object that reports itself (`print()`, `.as_dict()`): stage, datasets with their cohorts, persistence, outputs, computing limits and run switches. With `-v` it is shown in a box once before the first table. `Experiment(dataset=...)` and `FilePropertiesTable(dataset=...)` take the same `Dataset` or cohort as any other table.
- **Persistence is automatic for every table:** an `ATable` without `csv_support_path` now stores its rows in `<persistence_dir>/<ClassName>.parquet` (it used to store nothing), so rerunning computes only what is missing. `persist=False` (new argument) disables it; summary tables and analyzers are derived on the fly and are not stored by default. `csv_support_path` is no longer needed and stays for special cases.
- Documentation: an alternative tour, "Tour B" (`walkthrough_b`): one compression project in five sessions, linked from the walkthrough page, to compare with the existing one.
- **Plugins and the codec availability test:** a file taken from the download cache or from the network is checked against `contrib_sha256.csv` (looked up by the file name in its URL) and a bad one is discarded instead of used (a stale HTML page had been cached as the JPEG XL archive); the JPEG XL URL pointed to the wrong repository and branch; a plugin whose module cannot be imported no longer hides the whole plugin listing; `test-codecs` reports the plugins that failed to install, lists the codecs that cannot be created as never available, excludes LCFramework (its default combination is an exhaustive search) and draws taller rows with shorter y labels.
- **New (plots, `group_by` with several columns):** the groups are named "BZIP2 level 5, u16le" (`group_label_separator`, default `", "`) instead of the text of a tuple in row labels, legends and titles; `baseline=` and `group_name_order` accept a tuple, the label or the text of the tuple. With `group_layout="auto"` (default; `"flat"` keeps the previous layout) boxplots and bars are clustered by the first column (gap between clusters, one label per cluster, color by the other columns, one legend), scatter and line plots color by the first column and use a marker per value of the others, with two legends, and histograms of two columns become panels of the second (`facet_by`). One column is unchanged. Example: `doc/multi_group_by_example.py`.
- **New (plots, facets):** `facet_by="column"` (in `enb.Line`, `Scatter`, `Boxplot`, `Histogram`, `Bars`, `DictLine` and in `plan`/`get_df` of the analyzers) draws a grid of panels, one per value of the column, each with the series of `group_by`: same color and marker per group in every panel, shared axes, one legend above the grid and panel titles such as "(a) corpus = X". Options `facet_columns`, `share_x`, `share_y`, `panel_labels`, `facet_order` and `facet_legend` (see the Facets section of the analysis page). Without `facet_by` nothing changes.
- Documentation: the multisession panel of the front page explains `save_period` (results saved every 15 minutes by default, `--save_period` in seconds).
- **New (cohorts from iterables):** the cohorts of an `enb.Dataset` can be defined by an iterable of globs or paths (list, set, generator, pandas Series; relative to the root or absolute; a path named explicitly is included even if it is hidden) or by a function without arguments that returns one and is called every time the files are needed; an iterator or generator is read once.
- **New (option `--cohort`):** `enb run 1 --cohort scenes,masks` (or `cohort` in an `enb.ini`) restricts every `enb.Dataset` of the stage to those cohorts; a dataset that has none of the names is an error that lists its cohorts. A cohort chosen in the code (`data["scenes"]`) is not affected.
- **New (plots):** `enb.CDF(column, group_by=...)` (the `cdf` render mode of `ScalarNumericAnalyzer`, only drawn when selected) plots the empirical cumulative distribution of a column, one curve per group; `vary_line_styles=True` gives each group of a combined plot its own line style (solid, dashed, dotted...) so curves can be told apart in grayscale prints; `enb.plotdata.ParetoFront(x, y, x_better, y_better)` marks the non-dominated points of a trade-off plot. Proposal of further plot types with mock figures in `doc/plot_ideas.md`.
- **New (plots, z over two columns):** `enb.Surface(x, y, z, group_by=...)` draws a numeric column over two continuous numeric columns in a 3D axes (`kind="surface"` (default), `"wireframe"` or `"scatter"`; `elev=`, `azim=`, `z_min=`, `z_max=`, `alpha=`, `color_map=`), and `enb.Contour(x, y, z, group_by=...)` draws its iso-lines with labelled levels in a 2D axes (`levels=` a number or a list, `filled=True` for colored regions and a color bar, `label_levels=`, `label_format=`, `show_points=`): an efficiency profile that depends on two variables. Gridded and scattered samples work (they are triangulated; samples with the same (x, y) are averaged). With `group_by`, surfaces share the axes with transparency and iso-lines get one color per group; filled contours (and `combine_groups=False`) draw one panel per group with a shared color scale. Both are render modes (`surface`, `contour`) of the new `ScalarNumeric3DAnalyzer` (target columns `(x, y, z)`), built on the new plottable data `enb.plotdata.SurfaceData` and `ContourData`. `enb.Colormap` is unchanged. Example in `doc/plot_3d_example.py`.
- **Fix (plots):** the renderer took the largest x and y of the last plotted element instead of all of them (plots drawn without explicit limits could cut data off), and `modify=` was called several times on the same axes when the groups were combined.
- **Change (`enb install --list`):** the tag `image` is folded into `compression` (as `codec` and `data compression` were): the category list has one less entry, and `enb install --list image` still works as a filter.
- **Change (`test-codecs` template):** it finds the compression plugins again (it looked for the old tag `codec`, so after the tag rework it installed none), records which of them are privative (they need external downloads), and `test_all_codecs.py` draws one figure for the public codecs and another for the privative ones, sized to the number of codecs; the codecs that are not available for any data type are not drawn and are listed with their error in `analysis/never_available.txt`. The documentation page about the codecs describes both parts.
- **New (plots):** `enb.DictLine(column)` plots columns of dictionaries; every plot specification accepts `extra=` (one or a list of the elements of `enb.plotdata`, drawn in every subplot) and `modify=` (a function called with each matplotlib axes of the figure once it is drawn, to add anything else); the renderer takes it as `modify_axes=`.
- **New (stage names):** stages can be named `s<x.y>_*.py` or `stage<x.y>_*.py` (a project must not mix both: `enb run`, `enb check` and `enb touch` refuse it). `enb run search` runs the stage named `search` (`s1_search.py`) and, if several stages have that name, lists them with their numbers. Stages do not need `os.chdir` to the folder of the script: they run from the project root, where shared modules can be imported.
- **New (agent-friendly documentation and skill file):** new manual page "Using enb with an AI agent" (`agents`), linked from the Walkthrough and Installation pages: project layout, the declarative way to write experiments and plots, persistence and resuming, `enb check` / `enb run` / `enb csv` / `enb install`, resource limits, the progress box, common mistakes and what the declarative interface does not cover yet. The same rules, as instructions for an agent, are in a skill file (`SKILL.md` format, `name: enb`) installed with `enb install agent-skill <dir>` (for Claude Code: `.claude/skills/enb/SKILL.md`) and downloadable from the documentation (`_static/enb_skill.md`, refreshed from the template when the documentation is built).
- **New (declarative interface, `enb/declarative.py`):** a script declares what it needs and enb runs it. `enb.Dataset(root, cohorts={...})` names groups of files by glob (no cohorts: everything below the root; `-q` and "no files" errors are handled by enb; pass it, or a cohort such as `data["scenes"]`, as `dataset_paths` of an `Experiment` or as `dataset=` of any `ATable`). `enb.Analysis(experiment)` collects plots (`enb.Scatter`, `Line`, `Boxplot`, `Histogram`, `Bars`, `Colormap`, `Table`, with `group_by=`, `baseline=`, `where=`) and named pandas transformations (`analysis.transform("name", fn)`, selected with `transform="name"`); all the figures are drawn in one parallel batch. Nothing has to be called to run it: what was declared runs when the script ends normally (or with `enb.run_stage()`), except what you already computed by hand with `get_df()`. `enb check` runs the stage scripts in check mode: they stop where the first table would be computed, and the datasets they declared are verified. The previous `get_df(...)` calls of the analyzers still work.
- **New (CI):** `.github/workflows/tests.yml` runs the test battery on GitHub Actions (free for public repositories) on Linux (Python 3.10 and 3.13) and, as experimental jobs that do not fail the workflow, macOS and Windows. The installation page now starts with the working environment (Python, virtual environment, container engine, compiler, platforms), and the front page shows the operating systems next to the Installation button (macOS and Windows dimmed until they are supported).
- **Change (`enb install --list`):** without arguments it shows only the categories (tags) of the plugins and how many each has; `-v` lists the plugins of each category alphabetically; a query (e.g. `enb install --list zip`) lists the matching plugins, with their details (authors, URLs, ...) with `-vv`. The tags `codec` and `data compression` are now `compression`, and `project` is `template` (the old names still work in queries). The `Ignoring import error in plugin_...` messages are not shown any more.
- **Change (progress panel, done):** the line of each host once the computation is done shows only `Avg. Jobs`, `Avg. CPU` and `Peak RAM` (no swap). `TableProgress.summary` still has the peak swap.
- **Fix (colormaps):** the bins of `ScalarNumeric2DAnalyzer` colormaps without data were drawn as a value of zero (the lowest color); they are now empty (transparent, `no_data_color`). `bad_data_color` applies only to the values above the maximum.
- **Change (`enb install` updates the dependencies):** the pip dependencies of a plugin or template are installed with `pip install --upgrade`, so they are up to date. A pip failure now stops with `enb.plugin.PipInstallError` (a clean message in the CLI) that suggests doing the installation in a stage of its own.
- **Change (`enb.plugin.install` from scripts):** when the plugin is already present, the dependencies that are missing, or whose version does not satisfy the requirement, are installed (nothing is downloaded if they are fine); new parameter `update_dependencies` (default True). The page about stages documents installing in a separate `s0_install.py` stage.
- **Documentation:** the cluster page (`cluster_setup`) is rewritten for `enb run --ssh_csv`: requirements, the cluster CSV, running, data outside the project, firewall, troubleshooting and how to move from the former mechanism.
- **Change (former cluster CSV format removed):** a cluster CSV with the columns `head_ip`, `node_interface` or `head_interface` (one row per remote node, the head not included) is no longer read: it stops with an error that explains the current format (one row per node, the head included, with the columns `address` and `node_ip` and optionally `cpu_limit`, `datasets`, `image` and `engine`; the same file in every node). Remove those columns and add a row for the head.
- **Change (in-process cluster mode removed; use `enb run --ssh_csv`):** a script that is not started by `enb run` no longer starts a ray head and connects to the nodes of a cluster CSV itself (with `ssh`, `sshfs` and `dpipe`, using the columns `ssh_user`, `ssh_port` and `local_ssh_file`, and `enb.parallel_ray.RemoteNode`). If such a script gets a cluster CSV (`--ssh_csv`, `--ssh_cluster_csv_path` or `ssh_cluster_csv_path` in an `.ini` file), it stops at startup with a message that says to run it with `enb run <stage> --ssh_csv <file>`; set `ssh_cluster_csv_path = None` (or do not select a cluster) to run on one computer.
- **Change (option `no_remote_mount_needed` removed):** it only told the removed in-process mode not to mount the project with sshfs; `enb run` mounts the data of the nodes by itself. Remove it from the `.ini` files and command lines that set it. The cluster template (`enb install cluster-config`) now has the columns of the current format.
- **Documentation:** new navigation: front page with an at-a-glance section (code, figures, progress), a Walkthrough section (installation, first experiment, stages, experiments, analysis) and an Image processing and compression section; new "Live progress and reports" section.
- **Progress box:** with several hosts, the rows bar starts at the same column as the first bar of the host lines.
- **Documentation:** the built pages no longer contain the paths of the machine that built them; examples and tests use generic host names.
- **Documentation:** the front page shows an animated GIF of the live progress box (recorded from the real panel).
- **Fix:** installing a plugin with a version requirement such as `jinja2>=3.1.2` wrote a file named `=3.1.2` in the current folder (the pip command was not quoted for the shell) and installed the package without the version bound.
- **New `ieee` plot style** (`style_list = ["ieee"]`): Times-like 8 pt text inside the figures, embedded TrueType fonts and thin lines for IEEE publications; use it with `fig_width = 3.5` (one column) or `7.16`, `show_grid` and `show_subgrid`.
- **Fix:** `show_subgrid` raised `UnboundLocalError` when both axes had custom tick labels.
- **`enb install enb.ini` installs a short enb.ini** with the most common options (all commented out, including an IEEE snippet); `enb install enb.full.ini` installs the complete one (every option) as `enb.ini`. The experiment templates now install the short one instead of the complete file.
- **Fix (`-h` of every enb script crashed):** the help of `--ram_fraction` had an unescaped `%`, so `python script.py -h` raised `TypeError: %o format`. A test now formats the help of every option.
- **Fix (clean installs failed to write the `.tex` summaries):** `jinja2` is a core dependency again: pandas' `DataFrame.style`, used by every analyzer to write its `.tex` summary, needs it (it had been moved to the template plugin only).
- **Fix (options):** a leftover decorator made `GeneralOptions` lose its group decoration (it decorated an unused helper, `_str_to_bool`, which is removed).
- **Change (lighter core installation):** `h5py`, `sortedcontainers` and `astropy` are no longer core dependencies (`pip install enb` installs less). The plugins that need them declare them (`hdf5`: h5py; `jpeg`, `lcnl`, `mcalic`: sortedcontainers; `fpack`, `iraf_photometry` and the new `fits` plugin: astropy) and `enb install <plugin>` installs them and adds them to the project's `dependencies.txt`. `enb.compression.fits` (`FITSVersionTable`, `FITSWrapperCodec`) imports astropy only when it is used, and then asks to run `enb install fits` if it is missing.
- **New (styled help of the `enb` command):** the bare `enb` shows the same screen as `enb -h` (it was an argparse error) and exits with status 0. The help of `enb` and of every command is drawn in boxes with colors, like the progress box: the commands in categories, the syntax, arguments and options of each command, and examples; a usage mistake shows a boxed message followed by the card of the command used (status 2). `enb run -h` describes the options of `enb run`, the stage selector and the options of the scripts in separate sections.
- **Change (`enb install`):** plugins and templates are installed with `enb install <name> [dir]` and listed with `enb install --list [-v] [--exclude words] [filter ...]`. `enb plugin install` and `enb plugin list` still work, hidden and with a deprecation note.
- **Change (documentation front page):** a minimal, graphical front page with a hero, four feature cards (reproducible, persistent and disseminable experiments, with the container options of `enb run`; flexible, with image compression in focus; automatic plotting and stages; live reports, with a snapshot of the live progress box) and a row of links to the manual sections, instead of the long feature list.
- **Documentation:** new page "Running experiments in stages" (`enb run`, `enb touch`, `enb clean`).
- **Fix (progress box, swap and disk bars):** the swap and disk bars of a host have the same width whatever their current value (they fit a two-digit figure), so that the bars of all the hosts and updates line up; before, a host with a figure of a different length (e.g., `Swap: 6%` vs `Swap: -`) shifted the bars after it.
- **Change (cluster CSV of `enb run --ssh_csv`: one file for every node):** the file has one row per node, the head (the computer that runs `enb run`) included, with the columns `address`, `node_ip` and optionally `cpu_limit`, `datasets`, `image` and `engine`; the same file can be used in every node. The head is the row whose `node_ip` is an address of a network interface of this computer (no row, or several, stop `enb run` with a message). The columns `head_ip`, `node_interface` and `head_interface` are gone (the interfaces were only used in the ufw hints, which now give the peer address only); `engine` defaults to the podman of the node, or its docker if it has no podman; `cpu_limit` of the head row sets `ray_head_cpus` unless that option is given. The former format (one row per remote node) is not read anymore, see below.
- **Fix (`enb run` with a cluster and ray >= 2.61, token authentication):** the head failed to start with "Token authentication is enabled but no authentication token was found". `enb run` now makes a random token for each run (`RAY_AUTH_MODE=token`), gives it to the stage container (head) through a private file and to every node through ssh (standard input into a file of the node that only its user can read, never in a command line), and removes the files when the run ends. Ray's usage statistics and their 10 s prompt are disabled in the containers started by the cluster.
- **Fix (`enb run` with dangling symbolic links in the enb source):** the copy of enb's source made for the container no longer fails when a file under `enb/` is a symbolic link to a path that does not exist (e.g., a plugin binary link left over after moving a project): such links are skipped.
- **Change (global y label placement; `global_y_label_margin` removed):** the global y label of analyzer plots is always placed `axes.labelpad` points to the left of the widest tick label, whatever its width (the fixed distance of the old `global_y_label_margin` option, 15 by default, left a different gap, or an overlap, depending on the tick labels). The option no longer exists: old code or `PlotConfig`/`get_df`/`plan` calls that pass it, subclasses that define it and `enb.render.render_plds_by_group` calls keep working, since it is ignored with a warning (once per process); an ini key in `[enb.aanalysis.Analyzer]` produces the usual warning about an unknown attribute.
- **New (analysis tables per request):** `plan` and `get_df` of every analyzer accept `output_analysis_dir`, the directory where the csv and tex tables of that request are saved (like `output_plot_dir` does for the figures; `enb.config.options.analysis_dir` if None, and an empty string saves no tables). With it, requests with the same file names but different directories can be planned together and drawn by one `render_all`.
- **New (extra elements for engineering plots, through the analyzers):** `enb.plotdata.VerticalLines` and `HorizontalLines` draw many lines at once (positions in data units, spanning the axes or the fraction between `ymin`/`ymax`, `xmin`/`xmax`; one style per instance: `line_width`, `line_style`, `color`, `alpha`, `zorder`), and `enb.plotdata.AxisTicks` draws short marks on one side of the plot (e.g., the zero points on the bottom axis) with a `length` that is a fraction of the axes or in data units (`length_units="data"`, `start=` the value of that side). Give them to any analyzer in `plan`/`get_df` with `extra_plds=[...]`, together with the options that were already there: `x_min`, `x_max`, `y_min`, `y_max`, `x_tick_list`, `x_tick_label_list` (and the y ones), `legend_position`, `plot_title=""` (no title), `tick_direction`, `color_by_group_name`, `y_labels_by_group_name` (the legend texts when `combine_groups=True`), `fig_width`, `fig_height`. For thin lines without markers in `DictNumericAnalyzer`, set the instance attributes `main_marker = "None"` (new, `"o"` by default), `main_line_width`, `main_alpha`, `show_individual_samples = False`, `show_y_std = False`. A marker `"None"` is no longer replaced by the marker cycle when groups are combined in one subplot (it was, so it could not be turned off).
- **New (`enb clean --all`):** removes what `enb run` keeps for every project of the host: the `enb-run-*` images and the unnamed ones left by their builds (podman and docker), the local build contexts and the container definitions. Images used by a container are kept.
- **Fix (stray empty directories):** an absolute directory option (e.g. `--persistence_dir /data/results`) given to the `enb` command line tool, e.g. before `enb run` hands it to the stage, no longer creates empty directories somewhere else, relative to the working directory: the tool keeps absolute paths as they are (scripts still store them relative to their project root). Checking whether a missing directory can be created no longer creates anything (before, its missing parents were left behind).
- **Change (RAM-aware dispatch is less cautious), so that more rows run at once:** (1) only RAM counts as in use: what stays in swap, often for hours after a spike, no longer does (new rows still wait while the RAM is full); (2) what a row needs is measured above what its worker already held when it got it, not above what it held before its first row, which counted the memory that idle workers keep twice (the copy of the table that each row gets is included, and the first row of each worker only counts while nothing else is known); (3) if rows use less than their peak on average (now measured too), less than the sum of their peaks is planned for them, assuming they do not all peak at once, as far as half of the free swap can absorb it if they do (without free swap, the sum of the peaks, as before).
- **Change (progress panel, info level):** with several hosts, each line starts with the name of the host (for the head, its host name instead of `head`). When the box is done, the lines of the hosts have the average jobs and CPU and the peak RAM of each one (`Avg. Jobs`, `Avg. CPU`, `Peak RAM`; other interfaces get them, and the peak swap, from `TableProgress.summary`). The swap and disk bars fit their current labels, with the same padding around both.
- **Change (log messages):** each load of a table from its persistence logs a single message, at the debug level (it logged several, one or two of them at the info level). The progress box shows `loading` meanwhile, also while checking whether everything is already stored, and stays open while the complete table is loaded at the end.
- **Fix (progress):** the rows count now includes the stored rows of the chunk being computed. They only counted once the whole chunk finished, so after resuming a run the count could be far lower than what was stored (by tens of thousands of rows), and differ from run to run, as the chunks depend on the number of CPUs. Stored rows no longer count for the speed (and so for the expected time).
- **Change (memory spikes go to swap):** `enb run` containers may now use all the swap of the host beyond their RAM limit (before, none, so a spike killed the stage even with free swap). The RAM-aware dispatch counts swapped memory, in use and in what each row needed, so new rows wait after a spike and later estimates include it. With ray, its memory monitor is now really off (head and nodes) unless `--disable_swap` is given: the setting used before is ignored by current ray versions.
- **Fix (lost results):** the rows that finish are now stored every `save_period` seconds (900 by default; e.g. `--save_period 3600` for a longer one) also while their chunk is still being computed. Results were only stored when a whole chunk finished: the size of the chunks is estimated from the speed of the previous ones, so when later rows were much slower a chunk could take hours, and a run that was killed lost all of them.
- **Change (RAM-aware dispatch), generic for any table:** each row now measures in its worker the RAM it needed (the peak of the worker and the programs it runs, with shared memory divided among its processes), and enb learns from the rows that finish how much each kind of row needs: a fixed part plus a part proportional to the input size (`ATable.row_ram_key` gives the kind of a row; in experiments, the class of the task, e.g. the codec). Rows start while the RAM in use plus what the new row is expected to need stays within `ram_fraction` of the RAM of the machine (now 0.9 by default; within 97% of the memory limit of the container, if lower). While no row of a kind and size finished, only 2 run at once, a number that doubles every 30 s. This replaces the estimate of one ratio of RAM to input size, which a program that needs a fixed amount of RAM for any small input turned into factors of 90x and one row at a time. `min_ram_scale` is still the lower bound. `enb run` containers now get 95% of the RAM of the host as memory limit (it was 85%). With ray, rows are still not limited.
- **New (progress panel, `-vv`):** when the RAM that the rows may use is limited, the right end of the RAM bar is a faint dotted line in that proportion, with a `|` where it begins unless that would cover the label or its padding. The swap bar shows its part beyond the limit in the same way: all of it, or, with a `ram_fraction` over 1, from where the limit falls in the swap.
- **Change (progress panel, `-vv`):** the rows bar has the completion percentage inside, after only `Rows: x/y`. Below it, one line per host with all its bars, each label inside its bar: the jobs bar first (`Jobs: 17/24`, as wide as up to `999/999` needs), then CPU, RAM, swap and disk; swap and disk fit their labels and CPU and RAM take the rest. Without a ray cluster the RAM bar shows the effective RAM scale, `RAM (x4.4): 40%` (there is no `MScale` bar any more). While something other than computing rows happens, the jobs bar says it instead of the count (still filled by the running jobs): `loading`, `preparing`, `submitting`, `measuring` (waiting for the first rows of a new kind or size to learn their RAM), `saving` or `collecting`. While rows wait for RAM (the RAM that they may take is full, or the machine has little available), the count stays. All the bars, the rows bar included, have a dim outline with a color that grows in it, and the letters inside follow the color of the bar. In narrow terminals the last bars (disk, swap, RAM, CPU) are dropped.
- **New (reporting contract, `enb.reporting`):** what enb reports is separated from what shows it. Tables write the progress of their `get_df` calls into a `TableProgress` model (rows, speed, ETA, jobs, status, RAM scale, use of the machine, nodes of a cluster; `snapshot()` gives a copy with plain values), and the logger makes one `LogMessage` per message. Subclasses of `enb.reporting.Reporter` show or send both: add them for the tables with `ATable.progress_reporters` or `enb.reporting.Reporters.progress_factories`, and for the messages to `enb.reporting.Reporters.log` (each with its own `log_level`); remove those of the console to replace it. What rows log in worker processes is still printed by those processes. A reporter that fails is dropped with a warning. The console box is now `enb.progress.ConsoleReporter` (it was `ProgressTracker`; the `.ini` section of its colors is `[enb.progress.ConsoleReporter]`).
- **Fix (persistence):** reading rows from a store whose string or binary columns hold more than 2 GiB of data no longer fails with `pyarrow.lib.ArrowInvalid: offset overflow while concatenating arrays`: the rows are taken from `large_string` / `large_binary` columns (64-bit offsets).
- **Change (progress panel):** the rows bar (`-v` and `-vv`) now shows the speed in rows/s and the expected remaining time (`+⏱ 1m 02s`) centered inside it, the elapsed time is in the top right corner of the box (`⏱ 43.0s`), and every label of the bars is centered. At the `info` level (`-vv`) the panel also has the `Jobs` row (jobs bar with what is being done, e.g. loading, saving or collecting, and what it applies to, and a bar that spans the rest of the row with the CPU used by the experiment, this process and its workers, over the capacity of the machine) and the `MScale` row: the effective RAM scale (the larger of `min_ram_scale` and the measured one) in a bar as wide as the first column of the rows above, which grows logarithmically (1x, the default, fills half of it, full at 16x), and the RAM, swap and disk (of the project root) used as three bars that share the rest of the row, with their label and percentage inside; the CPU, RAM, swap and disk bars have a dim line along their whole width under the filled part. Bars are colored by the heat of their fill: blue, green (1x, or half), orange and red. The readings are taken at most once per second, not per row. Nothing changes at the default verbosity. Inside a container, RAM and swap are those of the host; the CPU bar counts only the processes of this host.
- **New (progress panel with a ray cluster, `-vv`):** when the cluster has remote nodes, the `Jobs` row becomes `head` (the jobs and CPUs of the head) and every remote node gets two rows below: its name (the `address` of the cluster CSV), its jobs bar and a CPU bar with what its workers use of its capacity, and its RAM, swap and disk (of `/tmp`, where ray spills) bars. `MScale` stays once, on the head. The nodes are read in the background every 2 s by one small ray actor per node; nothing changes without remote nodes.
- **Behavior change (RAM-aware dispatch):** `input_ram_scale` was renamed `min_ram_scale` (parameter of the tables and experiments, option and `enb.ini` entry): it is only a lower bound of the scale; the dispatcher measures the RAM used by the worker processes and uses the larger of both. `input_ram_scale` still works, with a warning. The measurement also covers small inputs that expand a lot (the RAM above idle that a worker uses is the cost of each row that starts afterwards), what is measured is kept for the next chunks of the same table, the ratio of big rows is no longer learned from the sum of many small ones, and a verbose message says when the RAM of the workers cannot be read (or with ray) so that only `min_ram_scale` applies.
- **Fix (garbage):** the nodes of an `enb run --ssh_csv` cluster remove the image that a new one replaced (they kept every old image, several GB each); the local build contexts of `enb run` (a copy of enb each) that no `enb run` used for 14 days are removed, and the cache dir follows `XDG_CACHE_HOME`; the tests of enb do not leave build contexts in the cache of the user anymore (they filled it with over 18 GB).
- **Fix (out-of-memory events):** (1) the RAM-aware dispatch of rows now measures the RAM used by the worker processes (above what an idle worker uses) and multiplies the weights of the rows by the largest ratio it finds between that and the input sizes of the running rows, so rows that need many times their input size (e.g. a k-means on a 5 GB scene) do not all run at once; until measured, rows whose input is 64 MiB or more count for at least 4 times their input size, and a row is held while the available RAM would fall below 5% of the total. (2) The worker processes give back to the operating system the memory they freed after a big row (`malloc_trim`), instead of keeping the peak. (3) `enb run` containers get `--oom-score-adj=1000` (if the host runs out of RAM, the kernel kills the stage first, not the services of the host, whose score is 200) and a memory limit of 85% of the host RAM with the same swap limit (so the stage fails inside its container instead of thrashing the swap of the host); if the container engine cannot set the memory limit (rootless podman without the memory cgroup controller) a warning says so and it runs without it. Any of those options given with `--engine-opts` is respected. The ray containers that `enb run --ssh_csv` starts in the nodes also get `--oom-score-adj=1000`.
- **Fix:** `enb run` crashed with a `NameError` (`target_dir`) instead of explaining the requirements when the image build of a first run failed.

- **Fix (disk use):** when `enb run` builds the image again, the previous image of the project (several GB, left without a name by the new one) is removed, unless a container still uses it; they used to pile up until the disk was full.
- **New (ray disk use):** when the head of ray starts, enb removes the `session_*` folders of the ray temp dir that belong to ray instances that are not running anymore (older than an hour; they keep spilled objects), and warns once if the disk of that folder has less than 10% or 20 GB free. New options `ray_temp_dir` (`--temp-dir` of the head; default ray's /tmp/ray: in a container use `--engine-opts '-v /big/disk/ray:/tmp/ray'` to put it on a big disk) and `ray_object_store_gb` (size of the object store of the head and the nodes started by `enb run`; the rest is spilled to the temp dir), both unset by default.
- **Fix (multi-host ray with `enb run`):** the persistence dir of the project (`persistence/`, or `persistence_dir` of an `enb.ini`/`--persistence_dir`) is mounted read only, with sshfs, in every node at the same path as in the head (`/work/persistence`), so rows that read tables of earlier stages from the persistence dir work on the nodes; the head remains the only writer. The nodes see the tables as they are when they read them (cached for a long time), so do not change a table that the rows read while a stage runs.
- **New:** option `ray_head_cpus` (`--ray_head_cpus N`, also in an `enb.ini`) sets the CPUs that the head of a ray cluster started by `enb run` offers for computation; 0 is allowed, so the head only coordinates and the remote nodes compute the rows (enb refuses, instead of waiting forever, a dataset entry that no node filter allows then). The adaptive chunk size counts the CPUs of the whole cluster.
- **Fix (multi-host ray):** the row indices of a table are the same on the nodes started by `enb run` as on the head (the canonical path of a dataset file was computed relative to the old sshfs mount point, giving keys like `../../../../work/datasets/...` and a `KeyError` in experiments), and `options.ssh_cluster_csv_path = None` is accepted (it used to raise a `TypeError`), so a script can disable the cluster selected in an `enb.ini`.
- **Fix (multi-host ray):** the head of a cluster started by `enb run` sends the tasks to the least used node (`RAY_scheduler_spread_threshold=0`) instead of filling itself up to 50% before using the others, so the nodes work from the start; the table, its data and the column functions are put in the ray object store once per batch of rows, not once per row (starting the rows was the bottleneck: the head cores were idle).
- **New: dataset filter of the nodes of a multi-host ray cluster.** The cluster CSV of `enb run --ssh_csv` has an optional `datasets` column with a regular expression (alternatives joined with `|`, e.g. `mhdc|aviris_moffett`; empty or `*` means every entry; quote the cell if it has commas) that is searched in the path of the dataset entries a node may run, relative to the base dataset dir (e.g. `raw/cohort2/landsat8_biome/a.raw`); an invalid expression is an error at startup. The rows of the other entries are never scheduled on that node (a custom ray resource per subset of nodes; the head runs everything; at most 8 remote nodes when a filter is used). A node whose data folder already exists is not mounted with sshfs (so a partial copy of the data can be placed at the same path), and the startup summary tells which node runs which filter.
- **Fix (progress panel):** with ray, the jobs bar shows the running jobs over the CPUs of the whole cluster (head and nodes, also those that joined later), not over the CPUs of the head host, and it is updated while the rows are being started (it stayed at 0 until all of them were submitted, which can take long with many rows).
- **Fix (multi-host ray with `enb run`):** the data folders are mounted in the nodes (`dpipe` was aborting with "cannot create pgrp" because it was started as a session leader), and the error of a failed mount now shows the output of dpipe/ssh and the status of `mountpoint`. The head waits (up to 300 s) until the nodes started by `enb run` joined, or were reported as failed, before the first chunk is dispatched, warns about the missing ones and logs the nodes and CPUs of the cluster. Rootless podman nodes run without `--userns=keep-id` (crun could not access the sshfs mounts with it).
- **Fix:** enb works with the current ray command line (tested with ray 2.58): the head and the nodes are started without the options that ray no longer has or needs (`--gcs-server-port`, `--redis-password`, `--ray-client-server-port`, which required `ray[client]`), and the workers of the nodes started by `enb run` get the project path of the nodes (`/work`) from the head.
- **Fix:** the `enb` command reads the `*.ini` files of the working dir (the project), not those of the folder of the `enb` executable, which are never the project's: e.g., `ssh_cluster_csv_path` in the `enb.ini` of the project is now used by `enb run` (it was only used with `python -m enb` or `--ini`).
- **Behavior change:** the default `ray_port_count` is 1000 (ports 11000-11999, as its documentation said; it was 500). `enb run` also starts the cluster (nodes, image, code, data mounts) when `ssh_cluster_csv_path` is set in an `enb.ini` of the project dir, not only with `--ssh_csv` among the script options; the path is relative to the project dir.
- **Fix:** `enb run` now copies the enb source again into the container definition (`enb_src`) when enb runs from a source tree (editable or local install) and its files changed since the copy was made, so the image is rebuilt with the enb that is being run instead of the one of the first run (a change only in modification times does not count). `enb run` also refuses, instead of running every stage, a stage selector or script name written after the values of script options (e.g. `enb run --ssh_csv c.csv --ray_port_count 1000 2.0`): the stage goes first, or after `--` to pass it to the scripts.

- **New: multi-host ray clusters with `enb run`.** When `--ssh_csv <cluster.csv>` (or `--ssh_cluster_csv_path`) is among the script options, `enb run` (on the host) makes the stage container the ray head (host networking, `ENB_CLUSTER_HEAD_IP` set, the CSV mounted at its path) and, once the head accepts connections, starts the same image on every node of the CSV with `ssh <address> <engine> run ... ray start --address <head_ip>:<ray_port>`, removing those containers when the stage ends. enb only runs `ssh <address>` (BatchMode=yes; host, port, user and keys come from the user's `~/.ssh/config`; at most 10 simultaneous connections; ssh connection failures are retried); the image is sent with `<engine> save | ssh <address> <engine> load` unless the node already has it, and the code of the project is copied with rsync into `~/.config/enb/remote/<project path with - as separator>/` of the node, mounted as `/work` as in the head, so rootless podman is enough; the folders that symbolic links of the project point to (datasets) and that do not exist in a node are mounted there read only from the host with sshfs through `dpipe` (package vde2, started by the host, with a long RAM cache) and bind-mounted at the same path. The CSV columns are `address, node_ip, node_interface, head_ip, head_interface` and optionally `engine` (default podman), `image` and `cpu_limit`; `enb run --dry-run` and the info messages show the commands and the ufw rules (`ufw allow in on <interface> from <peer ip> to any port <ray ports> proto tcp comment 'enb-ray'`) that the head and each node need, which enb never runs. The ray ports may not include 4664 or 4665. (The old behavior, ray head and sshfs-mounted nodes started by the script itself, was removed later in this version.) `ray` must be listed in the `dependencies.txt` of the project.
- **New:** `enb.aanalysis.write_latex_table(full_df, group_by, columns, output_path, ...)` writes a standalone booktabs `tabular` with one row per group and one column per `LatexColumn(column, statistic, format, header)`; the statistic (mean, median, min, max, sum, std, or range for a "min--max" cell) and the number format (e.g., `".1f"`, `"d"`, `"sci"`, or a callable) are chosen per table column, so one target column can appear several times; headers default to the `ColumnProperties` labels and rows to alphabetical order or `group_name_order`.
- The `enb run` messages about directories not scanned for symlinks because of `--symlink-depth` are `debug` messages (they were `verbose`).
- **Behavior change:** the container definition of `enb run` (Containerfile, dependencies.txt, enb_src) is no longer created in the project's `run/` folder: it is stored in `<user config dir>/run/<absolute project path with each / replaced by ->` (e.g., `~/.config/enb/run/-home-user-project`). The project's `dependencies.txt` is checked on every run and the image is built again when it changes. The `run/` folders that older versions created in projects are no longer used (delete them). New `enb clean`: removes the project's image, local build context and container definition.
- **New (analyzers): plan many figures, render them in one parallel batch.** `Analyzer.plan(...)` takes the
  arguments of `get_df` and only queues a request (it returns a `PlotRequest`; nothing is computed or drawn);
  `Analyzer.render()` computes all the requests planned in that analyzer, writes their tables and draws all
  their figures in one parallel batch, and `enb.aanalysis.render_all([analyzer, ...])` does the same for
  several analyzers at once (one task per figure, one progress panel; a failing request or figure does not
  stop the others, a `PlotBatchError` summarizes the failures at the end; Ctrl-C stops the pool). Both return
  the summary dataframes. `get_df` keeps its parameters and its result (same tables, pixel-identical PNG, same
  PDF content): it is now `plan` followed by the rendering of that one request (requests planned earlier stay
  planned). An analyzer destroyed with planned requests that were never rendered logs a warning. Column
  statistics shared by several requests of one batch (same dataframe object, grouping, reference group and
  modes) are computed once.
- **Breaking change (analyzers):** figures are now described by picklable `PlotJob` objects (the reduced data
  and its data-bound options: group order and colors, row labels, tick lists, extra plottable data) plus one
  `enb.aanalysis.PlotConfig` that holds only matplotlib rendering options and the output options
  `output_formats` (default pdf and png), `png_dpi` (default 300) and `deterministic_output`. All the old
  keyword names are still accepted by `plan`/`get_df` and routed to the right object; the rendering options
  can also be given as `plan(..., plot_config=PlotConfig(...))`. What breaks: PDFs no longer contain a
  creation date (`deterministic_output=False` restores it); analyzer attributes (`show_grid`, `main_alpha`,
  ...) are read when a request is rendered, not when it is planned; subclasses that override `get_df` should
  override `plan` instead (the `_prepare_request`/`_finish_request` hooks and `request.analyzer_state` hold
  per-request state), and `render_all_modes` returns a list of `PlotJob` instead of drawing; a failing figure
  raises `PlotBatchError` instead of the worker's exception; `enb.render.parallel_render_plds_by_group` is
  removed (`render_plds_by_group` stays); the render modes in the file names of multi-mode analysis tables are
  sorted (their order used to depend on the hash seed, and so did the order of the `*_render-*` columns of the
  summary).
- **Breaking change (analyzers):** `serial_summary` now chooses where requests are reduced: `None` (new
  default) is automatic (a single request, or tiny work, stays in the main process; otherwise the requests are
  reduced and drawn by workers), `True` forces the main process and `False` the workers. The summary rows of a
  request are always computed in the process that reduces it (no per-row pool tasks anymore). In workers, the
  dataframe is not copied into every task: it is shared once with `enb.parallel.share` (only the target,
  grouping, `task_name` and `family_label` columns; set `share_all_columns = True` in analyzers whose custom
  summaries read other columns), each worker reads only the columns it needs, and only the summary frame
  (without the `*_render-*` plottable data columns) comes back; tables are written by the main process in
  request order. `DictNumericAnalyzer` always reduces in the main process. Jobs and requests are sent with the
  standard pickle (about 10x faster than dill for plot data), with dill as the fallback.
- New `enb.parallel.share(df)` / `enb.shared_frame.SharedFrame`: shares a DataFrame with the workers without
  pickling it into every task. With the local pool the data are written once to an Arrow IPC file in the
  system temp dir (owner and size checked, random token, deleted on close, exit, Ctrl-C and, if the process
  was killed, by the next use) and each worker memory-maps it and reads only the columns it asks for
  (`handle.read(columns)`: 6 ms for 3 of 100 columns of a 100,000-row table, against 189 ms to unpickle the
  whole frame); with ray the Arrow bytes are put once in the object store. dtypes, index and column labels are
  preserved; columns of python objects travel pickled in the handle, and lists of numbers are stored as arrays
  (read back as python lists).
- New `enb touch` command: sets the modification time of the stage scripts `s<x.y>_*.py` of the working dir in the order in which `enb run` executes them (the first one is the oldest, one second apart), so that `ls -tr` lists them in execution order.
- `enb run`: when `run/` is created again (e.g., after deleting it), the previous image of the project and its local build context (`~/.cache/enb/run_build/`) are removed, so the container is built from the current enb source; and the files of `run/enb_src` (names, sizes and times) are part of the check that decides whether the image is up to date, so a changed `run/enb_src` also rebuilds it.
- New `all` parameter of `ATable.get_df` (default False; also in `FilePropertiesTable.get_df`): with `get_df(all=True, fill=False)` the complete persisted table is returned as stored, without scanning the dataset folder, computing anything or selecting rows. `target_indices` must be None and `fill` must be explicitly False (ValueError otherwise, also for `fill=None`).
- New `CompressionExperiment(..., skip_decompression=True)` (inherited by `LosslessCompressionExperiment`,
  `LossyCompressionExperiment` and other subclasses): decompression is never run, for stages that only need
  the compressed size (e.g. parameter tuning). `CompressionExperiment.DECOMPRESSION_DEPENDENT_COLUMNS`
  (`compression_ratio`, `lossless_reconstruction`, `compression_time_seconds`, `decompression_time_seconds`,
  `repetitions`, `compressed_file_sha256`, `compression_memory_kb`, `decompression_memory_kb`) are added to
  `ignored_columns`, same as setting them there by hand (they are all set by one column function, so none of
  them can be obtained without the others; `compressed_size_bytes`/`bpppc`/`compression_ratio_dr`/the
  entropy-efficiency columns, which do not need decompression, are unaffected). Default False: unchanged
  behavior.
- **Breaking change (default behavior):** `save_period`'s default is raised from 60 to 900 seconds (15
  minutes): saving every minute was excessive for most experiments. Checkpointing is still adaptive and still
  configurable with `--save_period=S` or the `save_period` entry of `enb.ini`.
- In the progress panel, the `Jobs` line shows a short gerund ("loading", "collecting", "saving") centered
  in the bar instead of the running/allowed jobs count while the main process is known to be busy with
  something that is not row computation (reading a chunk's already-stored rows from persistence, collecting
  the computed rows of finished workers, or writing a checkpoint), so those steps no longer look idle at
  "0/N". New `activity(name)` context manager of the progress for this (`enb.atable` uses it around its
  calls to `_load_rows`, `parallel.get` and `_checkpoint`).
- **Breaking change:** five confirmed-dead symbols removed (no callers anywhere in `enb`, and none in
  `~/Dropbox/work/projects` either): `enb.config.singleton_cli.ValidationTemplateNameAction`,
  `ListAddOptionsAction`, `ReadableFileAction` and `NonnegativeFloatAction` (orphaned `argparse.Action`
  subclasses, never wired into any CLI option); `enb.parallel_ray.is_ray_initialized()` (also buggy:
  it returned the bound method `ray.is_initialized` instead of calling it); `enb.atable.string_or_float`,
  `get_nonscalar_value` and `_is_nan_float` (superseded by `enb.column_encoding`); `enb.sets.parallel_version_one_path` and
  `version_one_path_local` (an unreachable two-function chain); `enb.compression.pgm.pgm_to_raw`,
  `ppm_to_raw` (unused siblings of the PNG conversion helpers actually in use; unrelated to the
  differently-implemented `ppm_to_raw` of the `template_ppm_to_raw` plugin, which is untouched).
- `jinja2` is no longer a core dependency: it is only needed by the `Template` plugin mechanism
  (`enb plugin install <a template> <dir>`), which now declares it as a `required_pip_modules` of
  `enb.plugin.Template` (installed automatically, same as `h5py`/`sortedcontainers` for their
  plugins) instead of being imported at `enb` import time. New `Installable.install_required_pip_modules()`
  factors out that pip-install + project-`dependencies.txt`-sync step so `Template.install()` (which
  does not call `super().install()`) can call it too.
- **Breaking change:** `enb.misc.LapTimer`, `enb.misc.csv_to_latex_tabular` and
  `enb.config.propagates_options` are removed (dead code: no callers anywhere in `enb`, confirmed with
  no callers in `~/Dropbox/work/projects` either).
- `enb plugin install` now also keeps the project's `dependencies.txt` (and, if present,
  `run/dependencies.txt`) in sync with a plugin's `required_pip_modules`: after installing them into
  the current (bare-metal) environment as before, any not already listed in `dependencies.txt` are
  appended there too, so a containerized `enb run` installs them as well, not just the environment the
  install command happened to run in. Nothing is created for a project that has no `dependencies.txt`
  yet (new `enb.project.add_project_pip_modules`).
- **Breaking change:** `enb.config.get_options()` (deprecated since v0.3.1, and a plain alias for
  `Options()`) is removed; use `enb.config.options` (or `from enb.config import options`) instead. The
  `deprecation` pip dependency, which existed only for this, is removed too.
- The `bitio` pip dependency, unused anywhere in `enb`, is removed.
- `sortedcontainers` is only used by the `lcnl`, `jpeg` and `mcalic` plugins, which now declare it
  themselves (`required_pip_modules`); it stays a core dependency for now (see the roadmap pin about
  plugins installing their own dependencies).
- The image is built from a local, non-network copy of `run/` (`~/.cache/enb/run_build/`), not from `run/`
  itself: building directly from a project mounted with sshfs (as enb projects commonly are) was both slow
  (every build re-reads `run/enb_src`, often well over 100 MB, over the network) and unreliable, because the
  container engine's own layer cache can miss on `COPY`/`RUN pip install` steps whose content did not change
  when the context is read from a remote file system. `run/.build.sha256` (the marker that lets the next
  `enb run` skip the build entirely when nothing changed) is now also written atomically (temp file + rename)
  and shielded from a Ctrl-C landing in the middle, so an interrupted build never leaves a missing or stale
  marker that forces a needless rebuild, and reinstall, next time.
- `enb run` fixes for projects on remote file systems (sshfs) and for edited dependencies: (1) the search for symlinks no longer stats every file (it uses the file types of the directory listing) and does not look inside the subdirectories of directories with more than 5000 entries (datasets); a verbose message is shown if it takes more than 3 seconds; (2) the image is not built again when `run/Containerfile` and `run/dependencies.txt` did not change since the last successful build and the image still exists (the 170 MB of `run/enb_src` were read in every build); (3) `run/dependencies.txt` is written again from the project's `dependencies.txt` (after enb's pins) whenever that file changes, keeping the old one as `run/dependencies.txt.bak`; edit the project's file, not the one in `run/`.
- **Breaking change:** `enb run`'s stage selector now understands stage groups: a bare integer (`0`, or `s0`)
  selects every substage of that group, including `s0_*.py` (previously it selected only the exact `0.0`
  substage); `x-y` (`0-2`, or `s0-2`) selects every substage of every group in that inclusive range. An exact
  decimal (`1.5`, or `s1.5`) still selects just that one substage, as before.
- `enb run`'s symlink scan now also resolves symlinks found inside an externally mounted directory (e.g. a
  dataset repo's own convenience link to another location), chaining as needed; each newly mounted root is
  searched with its own fresh `--symlink-depth` budget, same as the project itself. Previously only the
  first-level project symlink was mounted, and a further link inside it pointed to a host path the container
  never saw, dangling there even though the host could resolve it fine. A symlink that cannot be read (e.g. one
  inside an sshfs mount without its `follow_symlinks` option, which makes `readlink` fail with `EPERM` even
  though the entry is correctly reported as a symlink) is now a warning instead of crashing the scan.
- **Breaking change:** `enb run`'s `--opts` is renamed `--engine-opts` (it appends options to `<engine> run`,
  not to the stage scripts, and the old name read as if it did); `--opts` before the stage is now an error that names
  `--engine-opts` instead of being passed silently to the scripts of every stage. New `enb run --symlink-depth N` caps how many
  directory levels below the project root are searched for symlinks to mount in the container (default 2, the
  project root itself being level 0); directories past that depth are skipped with a verbose message naming how
  many and where. The scan also now skips `.venv`, `venv`, `node_modules`, `.tox`, `.pytest_cache` and
  `.mypy_cache` (in addition to `.git` and `__pycache__`), at any depth.
- `enb run` gives the containers the NVIDIA GPUs automatically when the host has one (`/dev/nvidia0`) and the NVIDIA container toolkit is set up: `--device nvidia.com/gpu=all` for podman (a readable CDI spec in `/run/cdi/nvidia.yaml` or `/etc/cdi/nvidia.yaml`) and `--gpus all` for docker. If the GPU is there but the toolkit is not, a warning explains how to install it. A `--device nvidia.com/...` or `--gpus` in `--engine-opts` replaces the automatic choice (e.g., `--engine-opts "--device nvidia.com/gpu=0"`).
- In the progress panel, the row progress bar is now in the `Rows` line and the elapsed/remaining time, in the `Jobs` line.
- `enb run` starts the containers with `--shm-size` set to 90% of the host RAM (only a ceiling, /dev/shm is used on demand): the default of the container engines, 64 MB, made big tables fail with "No space left on device" because enb keeps the row context in /dev/shm. New `enb run --engine-opts "<options>"` appends extra options to the `<engine> run` command (if they include `--shm-size`, theirs wins); `--dry-run` shows the final commands.
- The "Powered by enb vX" banner is no longer shown when enb is imported (`enb.log.show_banner()` still exists for scripts that want it). In the progress panel, the completion percentage is now shown in the rows line and the speed, in `rows/s`, in the jobs line.
- Rows that are stored but incomplete (e.g., a column added later, or a cell that is empty) are sent to the workers about 2x faster: the row's stored data is pickled with the standard pickler instead of dill (reruns of a 20,000-row table with one empty column: about 650-800 -> 1,450-1,700 rows/s).
- The messages of `enb.logger` (and `print`) that do not end with a newline are flushed at once.
- The progress panel shows `Jobs`, a small bar with the fraction of the allowed CPUs that are running rows, instead of the chunk count.
- New `ATable.fill()` and `Experiment.fill()`: compute and store, chunk by chunk, the missing rows (all of them with `overwrite=True`) without loading the complete table from the persistence afterwards; `fill` runs the `get_df` of its class, so that the dataset files are found in the same way, but skips the final load; the wait for the fsync at the end of `get_df`/`fill` is aborted at once by Ctrl-C or SIGTERM. SIGTERM now ends the process normally from the start of `get_df` or `fill`, not only after the first `get_df` ends, unless the program already has a SIGTERM handler.
- The setup messages of `enb run` (files created, source copied, first-run notice) are `debug`/`verbose` messages of `enb.logger`; dangling symlinks are warnings, and a missing stage or a failed stage are errors.
- **Behavior change:** the CSV files are no longer written automatically when the process exits: the persistence is the Parquet folder only, and the CSV export at exit is removed, together with the `write_csv` parameter of `get_df` and the `write_csv` option (SIGTERM still ends the process normally). New `enb csv [path ...]` (replaces `enb export-csv`) builds the CSV files of the persisted tables found in the given persistence folders, CSV paths or directories (the persistence dir by default), printing for each table `[block.parquet, ...] -> persistence_<Table>.csv (N rows)` and the duration. The CSV files are always created again.
- `enb run` reports through `enb.logger` and is quiet by default: at the verbose level (`-v`), the start of the image build, its end and each stage are announced by one line each; the details of the image build are shown at the debug level (one short line per step, `enb run: building the container, step 3/8: ...`, followed by the rest of the build output: podman/pip/apt), or as errors if the build fails (then without the harmless runc `can't raise ambient capability` warnings); a failing stage is reported as an error. The stages' own output is untouched.
- Big tables (5000 rows or more) announce, at the info level, the silent step after the rows are computed of writing the stored rows to disk (fsync).
- **Behavior change:** the rows of a table (e.g., an `Experiment`) that have to be computed are now dispatched with a RAM budget, to prevent out-of-memory events. The size of the input file of a row, times the new `input_ram_scale` parameter (default 1: one full copy of the file in RAM; 2: two copies; 0.5: half), is its weight; rows are started in order, but a new one only starts when the total weight of the running rows fits in `ram_fraction` (new parameter, default 0.8; 0 disables the limit) of the RAM available when the chunk starts (also limited by the cgroup memory limit, if any). A row always runs if it is the only one. Both parameters take their defaults from the new `--ram_fraction` / `--input_ram_scale` options (and `enb.ini` entries), and are accepted by `ATable`, `Experiment`, `CompressionExperiment` and their bundled subclasses; `ATable.row_input_bytes(index)` is the hook that gives the input size of a row: by default, the size of the file (symbolic links dereferenced) that the index, or its first element if it is a tuple or list, points to (0, i.e., no limit, if it is not an existing file). Rows loaded from persistence are not affected, and the limit is not applied when ray is used.
- New `Experiment.dispatch_order` ("path" by default, the previous order: all the tasks of a file are dispatched together, so that concurrent rows tend to read the same, cached, file; "task" and "random" for benchmarking). Rows still to compute in a rerun now keep that order too (before, rows with missing columns were dispatched before missing rows, breaking the grouping).
- If `run/` does not exist but the project dir has a `dependencies.txt`, `enb run` builds the container with enb's pinned dependencies plus those of that file, copied into `run/dependencies.txt` (the project's pin wins over enb's for the same package; `enb` itself is ignored; `-r`/`-e`/URL lines are copied as they are, relative to `run/`). Later edits go to `run/dependencies.txt`.
- `enb run` finds all the symlinks under the project (recursively, skipping `run/` and `.git`) and mounts the external targets where the links point inside the container (relative links that escape the project too), so that they do not dangle: up to 256 mounts (more is an error), mounts nested in others are dropped, mounts that would shadow system paths or conflict are refused, dangling external links produce a warning.
- `enb run [--engine E] [--dry-run] [stage] [options]`: options after the stage (or right after the `enb run` options when no stage is given, e.g. `enb run --chunk_size 256`) are passed to the script of every selected stage; a first token not starting with `-` is the stage.
- New `enb run [stage]` command. The first `enb run` of a folder creates the container definition in `run/`, prints where to add the Python requirements of the stages (`run/dependencies.txt`) and creates nothing else (no dummy data or scripts; there is no `enb init`). The definition is `Containerfile`, `dependencies.txt` with the pinned versions of enb's dependencies, and a copy of the enb source if enb is installed from source or with -e; pip installs are pinned by version). `enb run` runs the stage scripts `s<x.y>_*.py` in the order of x.y (as a float) inside that container with podman or docker (`--engine`, `$ENB_CONTAINER_ENGINE`, `--dry-run`); `enb run 1.5` or `enb run s1.5_name.py` runs a single stage, and any further arguments (`enb run 1.5 --opt value`) are passed to its script. If neither podman nor docker is installed, `enb run` says so and lists the requirements (Python version, pip packages, enb install) to run the stages manually.
- New `enb run [stage]` command. The first `enb run` of a folder creates the container definition in `run/`, prints where to add the Python requirements of the stages (`run/dependencies.txt`) and creates nothing else (no dummy data or scripts; there is no `enb init`). The definition is `Containerfile`, `dependencies.txt` with the pinned versions of enb's dependencies, and a copy of the enb source if enb is installed from source or with -e; pip installs are pinned by version). `enb run` runs the stage scripts `s<x.y>_*.py` in the order of x.y (as a float) inside that container with podman or docker (`--engine`, `$ENB_CONTAINER_ENGINE`, `--dry-run`); `enb run 1.5` or `enb run s1.5_name.py` runs a single stage, and any further arguments (`enb run 1.5 --opt value`) are passed to its script. If neither podman nor docker is installed, `enb run` says so and lists the requirements (Python version, pip packages, enb install) to run the stages manually. `enb run` shows the output of the stages in real time (unbuffered, with a pseudo-terminal when run from a terminal).
- **Breaking change:** `target_columns` is no longer a parameter of `ATable.get_df`, `Experiment.get_df`, `FilePropertiesTable.get_df` and `FileVersionTable.get_df` (it was ignored by `Experiment` and never used by any known project): all the columns of a table are always computed (except `ignored_columns`), and passing `target_columns` to those methods raises `TypeError`. Columns added to a table later are still computed for the rows already stored. The analyzers (`enb.aanalysis`) keep their `target_columns` parameter, which selects the columns to analyze.
- **Breaking change:** `Experiment` raises `ValueError` when two different tasks have the same name (e.g., `dict(a="1_b=2")` and `dict(a="1", b="2")`): their rows would have the same index and one of them used to be dropped silently. Equal tasks are still merged silently.
- **Breaking change, new persistence:** the working persistence of each table is now a folder of Apache Parquet files, `<persistence_dir>/<TableName>.parquet/` (immutable zstd blocks of `persistence_block_rows`=2**15 rows plus an atomically replaced manifest, so a killed run never leaves a partial row and the small files are friendly to Dropbox), and `pyarrow` is a required dependency. Every chunk is one atomic checkpoint; only one writer process per table is supported (a lock file with pid and hostname makes a second live writer fail with a clear error). An old `persistence_<TableName>.csv` is imported automatically, once, the first time the table is used (the CSV is left untouched, and the column dtypes are those `read_csv` inferred for the whole file). The CSV is now an export in the previous format, built on demand with `table.export_csv()` or `enb csv` (see above; the CSV export at exit, the `write_csv` parameter/option and `enb export-csv` of earlier development versions are gone). SIGTERM now ends the process normally unless a SIGTERM handler is already set. If the process is killed (SIGKILL, crash) the store is intact. The experimental `--persistence_db` option and `ATable.use_persistence_db` (SQLite index) are removed, superseded by this store. Cells of dict/list columns are stored with a restricted pickle (only Python literals; numpy scalars inside dicts, lists, tuples and sets are converted to the equal Python scalars, so the CSV export shows e.g. `{0: 0.0065}`; arrays and other objects fail with an error naming the column), and the objects of `has_object_values` columns can no longer be arbitrary pickles: declare `ColumnProperties(name, object_class=MyClass)` with a dataclass, or a class with `to_dict()` and `from_dict()` (stored data is never loaded with plain pickle; cells in old CSV files that hold pickled objects are not loaded, they count as missing and are computed again, with a warning). `ColumnProperties(persistent=False)` computes a column without storing it.
- **Breaking change:** rows computed in parallel now share one table object per worker and chunk (`reuse_row_context=True` by default, new option `--reuse_row_context` / `enb.ini`; the class attribute `reuse_row_context = True/False` overrides the option): each worker unpickles the table, its column functions and its tasks once per chunk instead of once per row, which is about 2x faster in the compression experiments measured (1,673 files x 16 codecs, 4 CPUs: about 600 -> 1,470 rows/s). Column functions and codec/task methods must not depend on state left by a previous row (every attribute they set must be reassigned before being read in the same call, and results must not depend on the worker or the order); set `reuse_row_context=False` to restore per-row isolation. With `False`, the isolated copy is now cheaper too: a pristine master is deep-copied per row instead of unpickled (falling back to unpickling with a warning if the table cannot be deep-copied). enb's own tables, experiments and codecs were audited and are safe. To debug a table, compute it with the option off and on and compare the DataFrames.
- **Breaking change (default behavior):** tables are now saved every `save_period` seconds (new option `--save_period`, default 60) using an adaptive chunk size (a chunk is the unit of task computation and checkpointing; the first one is a probe of max(4 x workers, 16) rows and the following ones are sized from the observed speed, saving time included); before, everything was a single chunk unless `chunk_size` was given, so nothing was persisted until the end. The results do not depend on the chunking, but results are persisted more often, and if some rows fail the error is raised after the chunk that contains them. `chunk_size`/`--chunk_size` still works, overrides `save_period` (`-1` is still a single chunk), and is deprecated: using it logs a message once per process.
- **Breaking change:** `ReindexedVersion` now writes its output (and the `.meta` file) in the version dir, replicating the structure of the original dir, as the other `FileVersionTable` classes do. Before, when the table was used through `get_df` (which passes canonical, relative paths), the reindexed files were written next to the original files, in the original dataset dir. Projects that read them from there must read them from `version_base_dir`.
- New `ColumnProperties(nan_is_valid=True)` (default False, no behavior change for existing tables): a NaN in such a numeric column is a computed value, so it is not missing and not computed again, a column function may set it, and it round-trips through the Parquet store, the CSV export (written as `nan`) and the CSV import. Empty cells remain missing values.
- Fixed `ReindexedVersion` output paths: only the leading `original_base_dir` is replaced (it used to be replaced everywhere in the path), and only the first data type tag of the file name, as a whole token (e.g., `u16be` in `img-u16be-1x2x3.raw`), is replaced (tags inside other words, like the `f16` of `stuff16`, were corrupted, and all the tags were replaced).
- User manual cleanup
- Added default arguments to the CCSDS Emporda codec so that it can be instantiated without arguments.
- Fixed default parameter setup in the LCNL codec (thanks Xavi/Pau).
- Updated the JPEG-XL codec to the last contrib sources, and fixed some stability problems (thanks Xavi/Pau).
- Fixed bugs in ATable, Experiment, FileVersionTable and the analyzers (see the commits for details):
  - Empty cells in dict, iterable or object columns (e.g., after computing only some columns or rows) no longer make a table unloadable.
  - `ignored_columns` raised KeyError without `target_columns`, and reloaded tables returned the ignored columns filled with None.
  - Rows indexed by numpy scalars crashed when a cell had to be recomputed (numpy 2).
  - `ATable.column_function` used as a classmethod decorator always raised TypeError; `ColumnFailedError` lost its message; duplicated indices raised AttributeError instead of CorruptedTableError.
  - Two experiments can share one `dataset_info_table`; `FileVersionTable` creates its output dir for dataset subdirectories; `options.chunk_size = None` is accepted; `DictNumericAnalyzer` accepts groups whose dicts are all empty.
  - Removed a redundant quadratic list lookup in `get_df`; the tests no longer leave `test/persistence/` behind.
- `overwrite=True` (`-f`/`--force`) now really forces the recomputation of all the target rows of `ATable.get_df` (and `Experiment.get_df`), as documented. Before, rows that already had all their values were kept, and only incomplete rows were recomputed. Without it, nothing changes: missing rows, new columns and empty cells are still completed. `Experiment.get_df` computes each row once instead of reading the final result with `overwrite` again.
- Column functions decorated with `@column_function` can now rebind module-level (`global`) variables: the wrapper used to restore all the globals of the module after every call, silently undoing the change (and copying them for every cell). Only the injected `_column_name` and `_column_properties` are restored now.
- Index values that are numpy scalars (e.g., `np.int64(3)`) now identify the same row as the equal python value (`3`); with numpy>=2 they used to produce a different row, `(np.int64(3),)`. Old persistence CSVs written with the numpy locs are imported with plain locs (their rows are neither recomputed nor duplicated).
- Fixed several defects in the output of the analyzers (`enb.aanalysis`):
  - An empty `selected_render_modes` no longer renders every mode, and the instance and .ini `selected_render_modes`, `plot_title`, `show_global` and `show_count` are honoured when `get_df` is not given them.
  - The `show_reference_group` argument of `get_df` no longer changes the analyzer permanently, and `ScalarNumericJointAnalyzer` honours its `show_global_row/column` and `highlight_best_row/column` attributes and `global_group_name`.
  - `ScalarNumericJointAnalyzer` no longer drops a row because of NaNs in unrelated columns; histogram keys below the minimum are ignored instead of being counted in the last bins; the line plots of `TwoNumericAnalyzer` correct every (x, y) pair against the reference group, not only the last one; `x_tick_format_str` and `y_tick_format_str` are used by `ScalarNumeric2DAnalyzer`.
  - NaN and infinite samples are discarded and the analysis continues with the rest, as before, but a warning now says how many samples (and what percentage) were discarded for each column and group; the reference group average and histogram range only use the finite values (a histogram with a reference group and an infinite sample used to crash).
- `FileVersionTable(check_generated_files=True)`, the default, now actually checks that each call to `version()` produces its output file (it must exist and not be empty), and fails otherwise, as documented. Versioning tables whose `version()` writes files with other names or paths must pass `check_generated_files=False`.
- `FileVersionTable` and `FilePropertiesTable` replace the original, version and base directories only as leading directories of a path. A sibling directory sharing a name prefix (e.g., `/x/orig2` next to `/x/orig`) used to be versioned outside the version directory (or to fail an assertion), and a base string repeated inside a path was replaced twice. Paths inside the base directories are mapped exactly as before.
- `Experiment` no longer hides the errors raised while processing malformed `task_families` (it ignored every TypeError).
- A single Ctrl-C (SIGINT) now stops a running table computation: the worker processes ignore SIGINT and are stopped by the main process (before, a worker killed while reading the task queue made the shutdown of the pool wait forever, so several Ctrl-C were needed), the external commands run through `enb.tcall` (e.g., codec binaries) are killed with the worker or when interrupted, and an uncaught KeyboardInterrupt is reported with one line instead of tracebacks. The process exits with the usual status (killed by SIGINT), and the rows already checkpointed are kept. External commands now run in their own process group.
- `Experiment.get_df` converts absolute paths in `target_indices` to the canonical paths used as index, so that the dataset columns are filled for them (they used to be empty).
- Faster and safer persistence (see the breaking change above): the cost of a checkpoint no longer grows with the number of rows stored (only the last block of at most 32,768 rows is rewritten), `get_df` reads only the blocks that hold the rows it needs (adding 1,024 rows to 1e6 stored rows: 16.5 s -> 1.5 s without the CSV export; `get_df` of 1,024 stored rows: 6.7 s -> 0.6 s; complete table: 15 s -> 7 s), and a get_df of a table whose rows are all stored and complete does not visit it chunk by chunk. Blocks are atomic, so truncated rows (interrupted runs) and duplicated rows can no longer occur; duplicated rows of an imported CSV are repaired keeping the last one. Rows already present are not moved when others are added.
- Much faster parallel computation of rows. Each row used to carry a pickled copy of the whole table (and of the enb modules) through the pool, which capped `get_df` at about 40 rows/s whatever the number of CPUs and made the cost grow with the dataset size. The table and its column functions are now serialized once per chunk (through a temporary file in `base_tmp_dir`) and each row only receives its own data.
- Faster `get_df` on large tables: the end of each chunk is detected without waiting for the next progress period, and stored target rows are looked up through an in-memory key index instead of a merge per chunk.

# Version history

## 2025/11/12 v1.1.3

- Fixed python 3.12 syntax in the `enb.png` module.
- Added a plugin wrapping the reference WebP codec. Available, e.g., with `enb plugin install webp webp`.
- Updated the VVC codec to the latest version.
- Fixed the spurious creation of the plots/ and analysis/ dirs when installing plugins.

## 2025/10/04 v1.1.2

Small hotfix version bump.

## 2025/10/04 v1.1.1

Improvements:

- Enhanced usability of the png-to-raw features.
- Fixed crash in non-unix platforms due to missing symbols in the signal module.
- Small documentation and code cleanup.
- Removed the <2 restriction on numpy, hopefully improving the installation process.
- Improved test stability when the optional ray lib is not installed.

## 2025/06/26 v1.1.0

>Backward compatibility notice

**Important**: although backwards-compatible, this (v1.1.0) version

- Adds new columns to ImagePropertiesTable.
- Changes the default persistence, plot and analysis dirs, and
- Makes `import enb.icompression` invalid, although enb.icompression is set to enb.compression.icompression
  (the module's new location).

Therefore, the first time you re-run a previously existing enb experiment:

- enb will need to partially process all indices of any table based on `enb.isets.ImagePropertiesTable`
  (including those within compression experiments). This applies one np.unique call to each
  sample, which should be reasonably fast even for moderately large sample sizes.

- enb will not find your CSV persistence files in the persistence dirs that were default until
  (but not including) v1.1.0. This can be solved either by (a) moving the existing persistence to the new
  default location, or (b) explicitly setting the persistence paths to your tables/experiments.

- some enb plugins (typically tagged as 'codec' by `enb plugin list`) that imported `enb.icompression`
  directly need to be reinstalled. Otherwise, they might crash showing the following trace:
  ```bash
    [...]
    import enb.icompression
    ModuleNotFoundError: No module named 'enb.icompression'
  ```
  plugins that require reinstallation include:
    - ccsds122x1
    - emporda
    - jpeg
    - lz4
    - montsec
    - speck

Additions:

- Added the `bitshuffle` plugin that applies the bitshuffle transform before compression
  and after decompression.
- Added `enb.isets.ReindexVersionTable`, an ImageVersionTable subclass that compacts histrograms
  and produces versioned datasets. Also added as a codec wrapper in `enb.compression.wrapper.ReindexWrapper`.
- Added a plugin to easily convert PNG files into raw files with curated names.

Improvements:

- The number of unique sample values of an image is now stored by ImagePropertiesTable
- Fixed random file name generation that had a chance of crashing compression experiments
  for every codec/sample combination.
- Enhanced robustness of `*.ini` configuration files and the `enb.ini` plugin.
- Improved logging for a core part of ATable (CSV table loading).
- Added the option to hide the min-max line when plotting boxplots with the ScalarNumericAnalyzer.
- Added template plugins for quick conversion from PNG and PPM to raw files with
  curated names that allow automatic loading with `enb.isets.load_array_bsq`.
- The enb.isets.entropy function now accepts sequences without the flatten attribute

## 2024/10/28 v1.0.5

Improvements:

- Fixed a problem that prevented values in .ini files from being recognized
  (persistence_dir, base_dataset_dir, analysis_dir, output_plots_dir)
- Fixed regression bug that prevented some columns from being populated if they were defined after the table's
  persistence CSV file was created.
- The enb.ini plugin is now installed with all options commented-out, ready for the user to modify at will

Deprecations:

- Fixed enb.atable.ATable's typo: dataset_files_extension becomes dataset_file_extension.
  The old name will be kept for now as a deprecated property.

## 2024/9/8 v1.0.4

Improvements:

- Enhanced documentation explaining how to store compressed and reconstructed files in compression experiments
  (see https://uab-dco.github.io/experiment-notebook/lossless_compression_example.html#saving-the-compressed-and-or-reconstructed-files).
- Improved error handling of images files with non-compliant names.
- Fixed some external library warnings due to API changes (numpy, pandas)

## 2024/5/19 v1.0.3

Improvements:

- When failing to build/install a plugin with `enb plugin install <plugin_name> <destination>`, a copy of the
  incomplete installation dir is copied to a temporary dir so that you can attempt a manual installation.

- The `corpus` column now treats symbolic links within the dataset folder as regular files.
  This way:
    - One can arrange data samples from multiple sources and still have a consistent corpus name.
    - One can change the name of a symbolic link, and that name will be employed within the experiments.
    - One can mix symbolic links and regular files as needed.
      For instance, the following dataset folder setup (`->` indicates a symbolic link):
        * Would assign corpus `"C1"` to samples `A.txt` and `B.txt`, and `"C2"` to samples `B.txt` and `C.txt`,
          regardless of the physical folders where those samples are.
        * The data in `/home/shared/altsource/some_name.txt` would be known as `datasets/C1/B.txt` to the experiment.
        * File `datasets/E.txt` is not a symbolic link and is treated normally.
  ```
  - datasets/
    - C1
      - A.txt -> /data/source1/A.txt
      - B.txt -> /home/shared/altsource/some_name.txt
    - C2
      - C.txt -> /home/shared/altsource/C.txt
      - D.txt -> /data/source2/D.txt
      - E.txt  
  ```

- Added `lc`, a lossless codec that wraps the LC Framework functionality.

## 2024/02/06 v1.0.2

Improvements:

- Enhanced progress reporting of parallel row computation. You can test it in your scripts invoking them with
  `-v` or `-vv` or, equivalently, adding `enb.config.options.verbose = 1` or `enb.config.options.verbose = 2`
  to your code.

- Messages displayed with `enb.logger` (and, by default also with `print`) are now colorized based on their priority.
  You can easily configure the styles by installing the `colors-default`, `colors-dark` or `enb.ini` plugins
  (e.g., `enb plugin install colors-default .` in your project folder) and modifying the installed `.ini` file,
  and/or by modifying the `style_*` members of `enb.logger`.

- Added the `compression_results` and `decompression_results` properties to `enb.icompression.CompressionExperiment`,
  which are `enb.icompression.CompressionResults` and `enb.icompression.DecompressionResults` instances, respectively.
  These can be called from functions that set row columns of compression experiment subclasses. For instance,
  they can be used to access the original, compressed and/or reconstructed file paths, e.g.,
  ```
  import enb
  
  class CustomExperiment(enb.icompression.LosslessCompressionExperiment):
     def column_first_compressed_byte(self, index, row):
          """Set the 'first_compressed_byte' column of the experiment.
          """
          with open(self.compression_results.compressed_path, "r") as compressed_file:
              return int(compressed_file.read(1))
  ```

- Added the `grid_alpha`, `subgrid_alpha` and `tick_direction` to the `enb.aanalysis.Analyzer` class.
  These parameters can also be managed with `.ini` files (see the `enb.ini` plugin), or passed directly
  to the `get_df` method of Analyzer subclasses.

Bug fixes:

- Prevented spurious exceptions while shutting down, which could happen when an `enb.atable.ATable` instance
  is created but its `get_df` method is not called.

- Using relative imports (e.g., of plugins or other modules within the project folder) now works for remote
  ray clusters. A small refactoring related to identifying local and remote nodes, as well as adapting
  paths relative to the remote mount point when needed has been introduced, too.

- Added missing `h5py` dependency to `setup.py`.

## 2024/01/01 v1.0.1

After 4 years of development and a lot of user feedback, switched from beta status to stable/production!

**NOTE**: This version change does NOT imply a change in the API (backwards compatibility with 0.4.x is expected).
However, a cleanup of old blobs was performed on the repository. 
You might need to use `git pull --force` to update your local development repository. 

New features:

- Added the `enb.aanalysis.ScalarNumericJointAnalyzer` class, 
  which allows numerical data analysis considering two classifications
  at the same time. Useful to produce 2D tables (also in latex format) with categorical columns and rows.
  (Check out the [documentation](https://uab-dco.github.io/experiment-notebook/analyzing_data.html#joint-numeric-analysis-double-categorical-grouping)).
- Added support for group comparison in the `enb.aanalysis.TwoNumericAnalyzer` 
  class when the `line` render mode is requested.
- Added a plugin for the Montsec codec. You can install it with `enb plugin install montsec plugins/montsec`. 

Improvements:

- Enhanced plugin installation messages and behavior.
- Improved computation time of ATable.get_df when part of the rows already existed.
- All `enb.aanalysis.Analyzer` subclasses now accept single strings in the `selected_render_mode` argument. 
  Previously, a list empty or containing mode names was mandatory. 

Bug fixes:

- Fixed regression bug that prevented the `plot_title` from being displayed on `enb.aanalysis.Analyzer` subclasses.
  Also added a `title_y` parameter to their `get_df` method to allow manual title height adjustment.
- Fixed a bug in the `enb.icompression.LittleEndianWrapper` class that prevented lossless reconstruction.
  Updated the HEVC codec to accept 16 bit samples (now that the endianness is properly handled).

## 2023/09/15 v0.4.5

New features:

- Added a plugin that can apply the direct and inverse BWT (Burrows-Wheeler Transform). 
  It uses the codec API (compress, decompress), although no compression is actually performed.
- Added a plugin for the LPAQ8 codec.
- Added support in `enb.isets` for reading and writing BIL and BIP raw data orderings. Added the BIPToBSQ
  and BILToBSQ ImageVersionTable subclasses to facilitate curation of BIL and BIP datasets.
- Tested on a Raspberry Pi (improved installation instructions for this platform.)

Behavior changes:

- When computing the dynamic range of integer samples in `enb.isets`, 
  this value was obtained considering only the difference between
  the `minimum` and `maximum` sample values. Therefore, if `maximum-minimum=1`, then the dynamic range was set as 1 
  even if min and max are large values, e.g., 4094 and 4095.
  From version v0.4.5 onwards, the 
  dynamic range B is the minimum integer so that all data samples lie in 
  `[0, 2^B-1]` for unsigned data and in `[-2^(B-1), 2^(B-1)-1]` for signed data.
  The calculation for floating point data is not changed, and is always `8*bytes_per_sample`.
  **Note**: This change affects only the `dynamic_range_bits` column of `enb.isets.ImagePropertiesTable`, 
  the `psnr_dr` column of `enb.icompression.LossyCompressionExperiment` and the sample precision selection 
  of the `lcnl` (CCSDS 123.0-B.2) and `kakadu` (JPEG 2000) plugins. 

Other changes:

- Removed ray as a dependency when installing enb.
- Speedup of experiments with a large number of tasks/target indices. Only chunk_size needs to be touched.
- The `task_label` column is now by default the task's class name (elements of the tasks' param_dict are not
  included in it anymore).
- Fixed CLI argument parsing for some numerical values. 
- Partial code cleanup using pylint.
- Removal of the byte_value_* columns in ImagePropertiesTable to speed up compression experiments with
  large files.
- Speedup of enb.aanalyis.Analizer subclases with more than one render mode.

## 2023/01/16 v0.4.4

Small improvements:

- Fixed bug in `enb.plotdata` when the y limits were explicitly set to None.
- Added the --disable_progress_bar flag to supress the display of the animated progress bar
  (useful to minimize the stdout output volume, e.g., for logging purposes). This helps executing enb in
  headless and virtualized platforms.
- Added compression/decompression resident memory size for WrapperCodec subclasses.

## 2022/12/02 v0.4.3

New features:

- Added the classic JPEG codec to the jpeg plugin
- Added the `apply(self, experiment, index, row)` to the `enb.experiment.ExperimentTask` class.
  This method is now called by the `enb.experiment.Experiment` class and its subclasses
  before computing any other row.
- Added the `iraf_photometry` plugin that allows automatic photometry processing using IRAF
  (IRAF must be installed separately).
- Added the `enb.icompression.GeneralLosslessExperiment` that allows seamless execution of lossless compression
  codecs on files without needed to add image geometry information to their name nor change their extension
  (e.g, general files).

Improvements:

- Updated kakadu and FAPEC codecs to specify the exact dynamic bit range instead of the nominal one,
  which allows compression of 17-28bps images stored in u32be and s32be formats.
- Added support for 4-byte entropy and 4-byte entropy efficiency.
- The CCSDS codec now uses 1 sample per packet to allow automatic compression of wide images.
- Cleanup of the lcnl codec wrapper.
- Added the "image" category for image processing and compression plugins.

## 2022/10/26 v0.4.2

- Improved error text when not enough data is available in the scalar analyzer class.
- Fixed the lossy compression template plugin so that it does show data instead of using alpha=0.
- Added the `file_version_example` plugin that demonstrates the use of `enb.sets.FileVersionTable`.
- Created a documentation page about `enb.sets.FileVersionTable` and its subclasses.

## 2022/09/19 v0.4.1

- Added the `--report_wall_time` flag and `enb.config.options.report_wall_time` variables to allow
  compression experiments to report wall clock time instead of the total CPU process time.
- The Kakadu coder with MCT now allows selecting the number of CPU threads.
- Fixed plotting module so that figure heights smaller than 3 can be selected.

## 2022/06/09 v0.4.0

- **Not backward-compatible** changes:

    - Several command line options have been removed, and/or moved to `*.ini` files
      (e.g., in your project folders - use `enb plugin install enb.ini .` to copy a full `*.ini` template)
      and direct object manipulation. These are:

        - `--no_ray`: By default, ray is not the default parallelization engine anymore. To use ray, one needs
          to specifiy `--ssh_cluster_csv_path` or, alternatively, set the `ssh_cluster_csv_path` field in
          the `[enb.config.options]` section of your `'*.ini'` files.
          Run your script with `-h` for additional
          information on this parameter and/or check the
          [documentation on cluster configuration](https://uab-dco.github.io/experiment-notebook/cluster_setup.html)
          .

        - A number of plot rendering configuration options have been removed from the CLI and are now
          accessible via the `[enb.aanalysis.Analyzer]` section of `'*.ini'` files, direct class
          or instance manipulation of `enb.aanalyis.Analyzer` classes and/or instances, and as
          the `**kwargs` argument to Analyzer.get_df(), in turn passed to the `plotdata` module.
          The affected options are those previously defined in `RenderingOptions` (now also deleted):

            - `fig_height`, `fig_width`
            - `horizontal_margin`, `vertical_margin`
            - `group_row_margin`
            - `legend_column_count`
            - `show_grid`, `show_subgrid`
            - `global_title` (removed, use `plot_title` instead)

General improvements:

    - The position of the legend can now be configured. 
      The `legend_position` parameter can now be passed in `plot_pds_by_group()`'s kwargs, 
      and configured via .ini files (under the `[enb.aanalysis.Analyzer]` section).

    - Compression experiments now compute the execution time as the minimum of all repetitions,
      instead of the average.

Bug fixes:

    - Fixed a "disk leak" problem in `enb.icompression`, which caused deleted files to take space until the script
      finished, due to unclosed file descriptors.
    - The 2D analyzer now correctly sets the y label to the name of the y column instead of the group name.
    - Fixed wrongly displayed warnigns when invoking the CLI with parameters.
    - Caught another potential failing point in aanalysis when fewer than 2 different samples are retrieved, 
      when calculating linear regression parameters.
    - A few codecs intended to be lossless now raise an exception when dealing with data types for which they are not.

## 2022/04/20 v0.3.6

Important: a new dependency was added in this version; you will need to install `enb` again if you had installed
with `pip install -e path_to_repo` and have only updated `path_to_repo` to the latest version.
This is done automatically if installed from pip.

* New features

    - Added support for plotting histograms of 2d data using colormaps, e.g.,
      see this
      [example](https://uab-dco.github.io/experiment-notebook/analyzing_data.html#analysis-numeric-spatial-2d-data)
    - Automatic generation of latex-formatted output tables in `enb.aanalysis.Analyzer` subclasses
      (stored by default under the `analysis/` subfolder of your projects).
    - Added a few new data compression plugins:
        - arithmetic codec (`arithmetic_codec`)
        - a non-block-adaptive huffman codec (`huffman`)
        - SPECK (`speck`)
    - Added the `enb.plugin.install` method that ensures a plugin is installed and is able to automatically import it.
      Check out `enb plugin list` for all plugins available in this fashion.

* General improvements
    - Added a SHA256 table of contrib packages, so that the newest version is downloaded if an outdated
      version is in the cache.
    - Improved progress reporting with animation.
    - Added the `average_identical_x` attribute to `enb.aanalysis.TwoNumericAnalyzer`, which allows a cleaner analysis
      by averaging samples which share the same x value (applies to the 'line' render mode only).
    - Improved the default group name sorting to better understand numeric values.

* Bug fixes

    - Fixed Kakadu plugin Sdims axis swap bug.
    - Fixed `file_or_path` argument in `dump_bsq_array` so that it accepts open files as described in the API.
    - Fixed some cosmetic problems in the `enb.aanalysis` module.
    - Fixed DictNumericAnalyzer so that key_to_x is correctly processed if available.
    - Fixed warning messages from numpy/scipy when trying to compute correlations or statistical descriptions
      with a single data point, or constant data.
    - Fixed the makefiles of the `fpack` and `ndzip` data compression plugins.
    - When requested, a copy of the compressed and/or reconstructed files is stored in the configured
      folder for LosslessCompressionExperiment subclasses even if reconstruction is not lossless for those files
      (see the `reconstructed_copy_dir` and `compressed_copy_dir`
      arguments of `enb.icompression.CompressionExperiment`)

## 2022/02/16 v0.3.5

* New features

    - Introduced the `enb show` command to show some useful information. Run `enb show -h` for more details.
    - Added the `boxplot` and `hbar` render modes to ScalarNumericAnalyzer.
    - Added the `'enb.ini'` plugin that allows installation of an editable configuration file for enb.
    - Added the `'matplotlibrc'` plugin that allows installation of an editable matplotlib style template.
    - Added documentation on how to customize the appearance of plots.
    - The ssh+ray-based cluster can now operate on network-synchronized project folders (e.g., NFS), instead of relying
      on the sshfs library.

* General improvements

    - Enhanced the `combine_groups` option for |Analyzer| subclasses, and its documentation.
    - Accelerated the initialization of ray for the case without remote nodes.
    - Plot styling can now be read from `'enb.ini'`.
    - Added subgrid configuration from `get_df` and `enb.ini` approaches.
    - Updated VVC sources to 15.0.
    - Added debug verbosity useful when loading large csv files with large dictionaries or objects.

* Bug fixes

    - Fixed label positioning in some plots with longer labels.
    - Fixed minor ticks when labels are provided.
    - Fixed dictionary plots.

## 2022/01/05 v0.3.4

Mostly bugfixes and cleanup in this version.

- Stability improvement on Windows platforms.
- General documentation enhancement, including README.
- Fixed small bugs in the `montecarlo-pi` plugin.
- Renamed the `enb.config.options.ray_cpu` attribute into `enb.config.options.cpu_limit`.

## 2022/01/04 v0.3.3

**Important**: Removed all deprecated methods scheduled for removal for v0.3.0 (Aug 31, 2021). This breaks compatibility
with the v0.2.* versions, although most encountered issues can be easily overcome by using the new enb.aanalyis.Analyzer
subclasses and their `get_def()` method instead of the old `analyze_df()`.

* New features

    - Added ssh-based multi-computer processing.

    - Added the `reference_group` parameter to the `get_df` method of `enb.aanalysis.Analayzer` subclasses, wich allows
      displaying differences against the average of one group (`group_by` must be used).

    - The project_root attribute has been added to enb.config.options that points to the directory where the calling
      script is. Persistence paths are now stored relative to this project root, and enb **now changes the current
      working dir to that project root**
      upon initialization (also applies to remote functions).

* General improvements

    - Simplified the installation process on Windows, added support when ray is not prsent.
    - Improved documentation and plugins about lossless and lossy compression templates.
    - Added a lossy compression template.
    - Complete review of the documentation with the new classes.

## 2021/11/29 v0.3.2

* New features

    - Added a wrapper for codecs for a yet-to-be-released variable-to-fixed (V2F) forests.
    - Added a wrapper for the upcoming CCSDS 124.0-B-1.
    - Experiments now create a family_label column to simplify analysis.
    - Added support for sorting group rows based on their average value.
    - Added support for grouping based on enb.experiment.TaskFamily lists to enb.aanalysis.Analyzer.
    - Improved documentation, including the most recent plotting and command-line tools and additions.

* General improvements

    - Updated the user manual with the most recent analyzer classes
    - Updated the documentation for the LCNL/CCSDS 123.0-B-2 codec: the binaries are now publicly available but not
      redistributed with enb.
    - Updated the ScalarNumericAnalyzer so that it can display averages (with or without std error bars) without
      displaying any histogram.

## 2021/09/10 v0.3.1

* New features
    - Added a lossless compression experiment template.
    - Added csv to latex utility function in misc for easier and faster report making.

* General improvements
    - Improved overall stability and aesthetic control over plotting with enb.aanalysis
    - Removed the recordclass package as a dependency, as enb's usage did not justify the package's size
    - Enhanced clarity and robustness of the setup.py script to simplify installation via pip
    - Fixed potential method resolution order inconsistencies between class methods and column setters; now the
      intuitive behavior is better enforced.

## 2021/08/31 v0.3.0

Version 0.3.0 is packed with new features and general performance improvements. At the same time, significant backwards
compatibility is preserved with the 0.2 version family:

- Client code: major class names and their methods (e.g., ATable, Experiment, get_df, etc.) retain their name and
  semantics. Several methods and classes have been renamed and refactored, but these are not likely referenced in client
  code. In summary, your client code should be compatible with 0.3.0 if it was with 0.2.8 as long as it did not rely on
  the library internals.

- Data format: the __atable_index column is now included in the CSV persistence. This trades off some extra disk space
  for faster loading times and a little extra traceability. As a result, CSV persistence files produced with 0.2.8 or
  earlier cannot be loaded with 0.3.0 and later.

- Features: all previous features have been retained, and new ones have been added.

New major functions:

- Created the first functional CLI. Can be run with `enb` or `python -m enb`.
- Added a plugin installation subsystem; try `enb plugin -h` for more information.
- New logging subsystem, which allows for a more flexible message output selection with more elegant code

Improvements and other changes

- Improved performance of the ATable population, storage and loading routines.
- Plotting in aanalysis makes more efficient use of parallelization.
- Added several new image compression codec plugins with floating point support, based on the `h5py` library.
- The sequential option is removed, in favor of setting the maximum number of cpus to 1.

## 2021/07/14 v0.2.8

* New functions:

    - Added `enb.atable.SummaryTable` as a way to arbitrarily group dataframe rows and compute aggregated columns on
      them. This has great potential for both analysis and plotting.

    - Some core plugins are now automatically included with `enb` distributions. That is, you will find them
      at `enb/plugin`, where `enb/` is the installation destination folder (e.g., your venv). However, integration is
      not yet complete, and **plugins still need to be manually built**. To facilitate the task,
      the `build_all_plugins.sh` script has been temporarily included as well.

    - Added several new codecs with floating point support.

    - Added the `enb.aanalysis.pdf_to_png` method to easily convert folders with pdf figures into folders with png
      figures. The source and origin folders may be the same.


* General improvements:

    - Improved general stability to different parts of `aanalysis.py`.

    - The `test_all_codecs.py` script has been revamped to more easily describe codec availability of each data format
      class.

        - Now, codecs just need to have been defined (e.g., by an appropriate import).
        - Error logs are output as a new column to the script's persistence output and can be checked in case of need.
        - Note that the `build_all_plugins.sh` is **not** executed automatically, so codec availability may fail until
          it is.

    - Revamped the configuration module `enb.config` with the `options` singleton:

        - Grouping and documentation is automatically taken from the classes and property methods. See the
          new `@enb.singleton_cli.property_class(base_cls)` decorator for more information on this.

        - Improved value verifier/setter system. In addition to CLI-parsing, it allows finer-grain input value
          validation and shaping.

        - All changes should be totally transparent for enb client code. Recall that `from enb.config import options`
          is the preferred way of acquiring the global options instance, then both `x = options.property`
          and `options.property = x` are supported as before
          (except for any additional value checks that may now be performed).

## 2021/06/30 v0.2.7

* New functions:

    * Added support to plot columns that contain dictionaries with numeric values (see
      enb.aanalysis.ScalarDictAnalyzer):

        - String keys are supported. In this case, they are assumed to be class names, and are shown by default as
          elements across the x_axis.

        - Number to number mappings are also supported. Typical examples are histograms, probability mass functions (
          PMFs/discrete PDFs), and cumulative distribution functions (CDFs). These can be expressed as a dict-like
          object mapping x to P(x).

        - The `combine_keys` argument can be used to easily plot PMFs/PDFs as histograms, rebin existing histrograms, or
          regroup class names (e.g., one could have data for `arms`, `head`, `legs`, `feet`
          as class names (dictionary key values), and easily combine them into `upper_body` and `lower_body` before
          analysis.

        - More generally, any object that supports the comparison interface can be used for the key values, as these are
          sorted by default.

    * Added codec support:

        - enb.isets.FITSWrapper can now be used to easily define codecs that need `.fit`/`.fits` files as an input.
        - Added FPACK, FPZIP, ZFP, Zstandard codecs for FITS (potentially float) data.
        - Added standalone Zstandard codec.

    * enb.iset-based tables can now inherit from enb.isets.SampleDistributionTable to automatically compute dictionaries
      containing probability mass functions.

    * Disabled ray's dashboard by default to speed up script startup and termination time.

* Bug fixes:

    - Fixed potential problems when defining subclasses of enb.sets.FileVersionTable. One should now be able to freely
      mix and match versioning tables without syntax errors.

    - Fixed FITS codec endianness

## 2021/05/13 v0.2.6

* New functions:

    - FileVersionTable subclasses now can choose not to check the expected output files and use all produced files in
      the versioned dir instead.
    - Added FITS to raw version table

* Function improvements:

    - Improved HEVC and VVC compilation scripts
    - Improved support for datasets consisting of symbolic links to a single copy of the dataset
    - Improved default wrapper codec names when no hexdump signature is desired

* Plotting improvements:

    - Improved the general plot function to increase control over displayed colors.
    - Added `enb.aanalysis.ScalarToScalarAnalyzer` to plot dictionary cell data. Shadowed bands based on std can now be
      depicted.
    - Several minor fix-ups to plot rendering and general stability

* Docs are now displayed on the public site automatically point to the dev banch

## 2021/04/27 v0.2.5

- Improved enb compatibility with Windows and MacOS

- Added new codec plugins:
    * VVC
    * HEVC in lossy mode
    * Kakadu JPEG2000:
        - lossless
        - lossy with target rate and target PSNR support
    * Added Makefiles for Windows and MacOS for supporting codecs

- Added support for floating-point images (numpy f16, f32, f64)
- Added support for FITs images

## 2021/03/05 v0.2.4

- Added new codec plugins:
    * Kakadu
    * HEVC lossless
    * FSE
    * Huffman
    * JPEG-XL

# Version numbering rationale
The following updates have been highlighted for each release. Note that `enb` employs a `MAYOR`.`MINOR`.`REVISION`
format. Given a code initially developed for one `enb` version and then executed in another (newer) version:

- If `MAYOR` and `MINOR` are identical, backwards compatibility is provided. Some deprecation warnings might appear,
  which typically require small changes in your scripts.

- If `MAYOR` is identical by `MINOR` differs, minor code changes might be required if any deprecated parts are still
  used. Otherwise, deprecation warnings are turned into full errors.

- If `MAYOR` is larger, specific code changes might be needed for your code. So far, a single `MAYOR` version (0) is
  used. The next mayor version (1) is expected to be backwards compatible with the latest release of the 0 mayor branch.