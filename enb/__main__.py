#!/usr/bin/env python3
"""Entry point for the main enb CLI.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/08/01"

import os
import sys

import rich
import argparse
import textwrap
import enb
from enb._console import terminal
from enb import _platform
import enb._cli.cli_help
import enb._cli.project
from enb.config import options


#: Sections of `enb run -h`: the options of `enb run` (before the stage) are not argparse arguments, since the
#: stage and the options of the scripts follow them (see `enb._cli.project.split_run_args`).
RUN_HELP_SECTIONS = [
    ("Options of enb run (they go first)", [
        ("--engine E", "container engine: podman, then docker, by default", "#1990ff"),
        ("--dry-run", "only show the container commands that would be run", "#1990ff"),
        ("--engine-opts \"OPTIONS\"", "extra options appended to `<engine> run`, e.g. --shm-size=8g (by default "
                                      "90% of the host RAM, and the NVIDIA GPUs if the host has them)", "#1990ff"),
        ("--symlink-depth N", "directory levels below the project dir searched for symlinks to mount (default 2)",
         "#1990ff"),
    ]),
    ("Stage (optional, all by default)", [
        ("N or sN", "every substage of group N, including s0_*.py", "#9b5ccb bold"),
        ("x.y or sx.y", "exactly that substage", "#9b5ccb bold"),
        ("x-y", "every substage of every group in that range", "#9b5ccb bold"),
        ("script name", "only that script", "#9b5ccb bold"),
    ]),
    ("Options of the scripts (the rest)", [
        ("any option", "e.g. --chunk_size 256, passed to the script of every selected stage", "#45e193 bold"),
        ("--ssh_csv FILE", "run on the computers of a cluster CSV with ray: the stages are the head and the same "
                           "image starts on the nodes through ssh", "#45e193 bold"),
    ]),
]


def _get_cli_parser() -> enb._cli.cli_help.HelpArgumentParser:
    """Produce and return the main argument parser for enb.
    """
    cli_parser = enb._cli.cli_help.HelpArgumentParser(
        prog="enb",
        description="Command line of the experiment notebook (enb) framework: run experiments in containers, "
                    "manage plugins and inspect persisted results. See "
                    "https://github.com/uab-dco/experiment-notebook for the full documentation.")
    cli_parser.enb_is_main = True
    cli_parser.enb_category_order = ["Experiments", "Data and plugins", "Help"]
    cli_parser.enb_command_order = ["init", "run", "check", "report", "touch", "clean"]
    cli_parser.enb_tagline = "reproducible experiments"
    cli_parser.enb_examples = [
        ("enb run", "run every stage (s<x.y>_*.py or stage<x.y>_*.py) of the working dir in a container"),
        ("enb run 1 -v", "run the stages of group 1, passing -v to the scripts"),
        ("enb install --list", "list the available plugins and templates"),
        ("enb install hdf5 .", "install a plugin in the working dir"),
        ("enb report", "the reports of the project, their kit and whether they are built"),
        ("enb report new report-latex results", "start the LaTeX report report/results/ (enb report build builds it)"),
        ("enb csv", "export the persisted tables as CSV files"),
        ("enb clean", "remove the image and files that `enb run` keeps for this project"),
    ]
    # Without a command, the help is shown (see main())
    cli_parser.subparsers = cli_parser.add_subparsers(dest="command", required=False, metavar="<command>")

    # install command: installs plugins and templates, or lists the available ones
    cli_parser.install_parser = cli_parser.subparsers.add_parser(
        "install",
        help="Install a plugin or template, or list the available ones (--list).",
        description="Install a plugin or a template (codecs, experiment templates, ...) into a directory of your "
                    "project, together with the pip modules it needs. With --list, show the available plugins and "
                    "templates instead (the arguments are then words to filter them).")
    cli_parser.install_parser.add_argument(
        "plugin_name", nargs="?", metavar="name",
        help="Name of the plugin or template to install (see --list). With --list: a word to filter the list.")
    cli_parser.install_parser.add_argument(
        "destination_dir", nargs="?", default=None, metavar="dir",
        help="Directory that will contain the installed plugin. Defaults to plugins/<name> in the working dir. "
             "With --list: another word to filter the list.")
    cli_parser.install_parser.add_argument(
        "--list", action="store_true", dest="list_installables",
        help="List the available plugins and templates instead of installing one.")
    cli_parser.install_parser.add_argument(
        "-v", action="count", default=0, help="With --list, show additional information about each plugin.")
    cli_parser.install_parser.add_argument(
        "--exclude", nargs="*", metavar="word", default=[], type=str,
        help="With --list, do not list the plugins that match any of these words.")

    # plugin subcommand (the former way to install and list plugins: now `enb install` and `enb install --list`)
    cli_parser.plugin_parser = cli_parser.subparsers.add_parser(
        "plugin", help=argparse.SUPPRESS)
    cli_parser.plugin_parser.subparsers = cli_parser.plugin_parser.add_subparsers(
        description="Plugin subcommands", dest="subcommand", required=True)
    # # plugin install
    cli_parser.plugin_parser.install_parser = cli_parser.plugin_parser.subparsers.add_parser(
        "install", help="Install an available plugin.")
    cli_parser.plugin_parser.install_parser.add_argument(
        "plugin_name",
        help="Name of the plugin to be installed.")
    cli_parser.plugin_parser.install_parser.add_argument(
        "destination_dir",
        help="Path to the directory that will contain the installed plugin. "
             "Defaults to the working dir.",
        nargs="?",
        default=None)
    cli_parser.plugin_parser.install_parser.add_argument(
        # Used to trigger the desired call and save the return status
        nargs=0, dest="", action=PluginInstall)

    # # plugin list
    cli_parser.plugin_parser.list_parser = \
        cli_parser.plugin_parser.subparsers.add_parser(
            "list", help="List available plugins.")
    cli_parser.plugin_parser.list_parser.add_argument(
        "-v", action="count", default=0,
        help="Show additional information about the available plugins.")
    filtering_group = cli_parser.plugin_parser.list_parser.add_argument_group(
        "Filtering options")
    filtering_group.add_argument(
        "--exclude", nargs="*", metavar="exclude_name", default=[], type=str,
        required=False,
        help="If provided, plugins matching any of these arguments are not listed. "
             "It overwrites the filter argument(s).")
    filtering_group.add_argument(
        "filter", nargs="*",
        help="If provided, only plugins matching passed string(s) are listed.")

    cli_parser.plugin_parser.list_parser.add_argument(
        # Used to trigger the desired call and save the return status
        nargs=0, dest="", action=PluginList)

    ## show subcommand
    cli_parser.show_parser = cli_parser.subparsers.add_parser(
        "show", help="Show useful information about enb and enb projects.")
    cli_parser.show_parser.subparsers = cli_parser.show_parser.add_subparsers(
        description="Show subcommands", dest="subcommand", required=True)
    ## show version
    cli_parser.show_parser.version_parser = \
        cli_parser.show_parser.subparsers.add_parser(
            "version", help="Show the current enb version.")
    cli_parser.show_parser.version_parser.add_argument(
        nargs=0, dest="", action=ShowVersion)
    ## show styles
    cli_parser.show_parser.styles_parser = \
        cli_parser.show_parser.subparsers.add_parser(
            "styles", help="Show available style names for plotting.")
    cli_parser.show_parser.styles_parser.add_argument(
        "filter", nargs="*", help="Show only styles containing this string.")
    cli_parser.show_parser.styles_parser.add_argument(
        nargs=0, dest="", action=ShowStyles)

    # csv command
    cli_parser.csv_parser = cli_parser.subparsers.add_parser(
        "csv",
        help="Export the persisted tables as CSV files.",
        description="Build the CSV files (<dir>/persistence_<Table>.csv) of the persisted tables "
                    "(<dir>/<Table>.parquet).")
    cli_parser.csv_parser.add_argument(
        "paths", nargs="*", metavar="path",
        help="A persistence folder (<Table>.parquet), the path of its CSV file, or a directory that contains "
             "persistence folders (searched recursively). If none is given, the persistence dir is used.")

    # init command
    cli_parser.init_parser = cli_parser.subparsers.add_parser(
        "init",
        help="Start a project here (or in a given folder): stages, a report and slides to complete.",
        description="Prepare the folder (the working dir by default; it is created if needed) with a project that runs as it is: "
                    "a stage that prepares sample data, a stage with a table and its plots, and the report/ folders "
                    "results (a LaTeX report) and slides (Beamer), made from the kits report-latex and slides-beamer. Complete the "
                    "TODO marks; there is nothing to configure. Files that already exist are never overwritten.")
    cli_parser.init_parser.add_argument("directory", nargs="?", default=".", metavar="dir",
                                        help="The folder of the project (default: the working dir).")
    cli_parser.init_parser.add_argument("--title", default=None, help="The title of the documents (default: the name of the folder).")
    cli_parser.init_parser.add_argument("--authors", default="Author", help="The authors of the documents.")

    # check command
    cli_parser.check_parser = cli_parser.subparsers.add_parser(
        "check",
        help="Check the datasets of the stage scripts without computing anything.",
        description="Run the stage scripts (or the given scripts) in check mode: they stop where the first table would "
                    "be computed, and the datasets they declared (enb.Dataset) are verified: the folder exists and "
                    "every cohort has files.")
    cli_parser.check_parser.add_argument(
        "scripts", nargs="*", metavar="script",
        help="Scripts to check. If none is given, the stage scripts s<x.y>_*.py (or stage<x.y>_*.py) of the working dir.")

    # report command: everything about the documents of the project
    cli_parser.report_parser = cli_parser.subparsers.add_parser(
        "report",
        help="Create, build and check the reports and slides of the project.",
        description="Everything about the documents (reports, slides, papers) of the project, which live in report/<name>/ "
                    "with any names you like. Without a command it lists them. Their figures and tables are chosen by "
                    "reference (e.g. perf:ratio) from the plots of the stages, so they follow the experiments. "
                    "`enb run` builds them too when it ends.")
    report_commands = cli_parser.report_parser.add_subparsers(dest="report_command", required=False, metavar="<command>")
    cli_parser.report_new_parser = report_commands.add_parser(
        "new",
        help="Create report/<name>/ from a template (kit), with the name you give.",
        description="Create the folder report/<name>/ from a template (see `enb report kits`) and fill in its title, "
                    "authors and date. The folder is yours: edit its sources, and `enb report build <name>` (or "
                    "`enb run`) builds it. Without a kit, a LaTeX report is made. The name can be anything that is a "
                    "folder name: one project can have as many reports and slide decks as it needs.")
    cli_parser.report_new_parser.add_argument("kit", metavar="kit", help="The template: a name of `enb report kits` or the path "
                                                                     "of a template folder (default: report-latex).")
    cli_parser.report_new_parser.add_argument("name", nargs="?", help="Name of the report: the folder report/<name>/.")
    cli_parser.report_new_parser.add_argument("--title", default=None, help="The title of the document (default: the name of the project).")
    cli_parser.report_new_parser.add_argument("--subtitle", default="", help="Its subtitle.")
    cli_parser.report_new_parser.add_argument("--authors", default="Author", help="Its authors.")
    cli_parser.report_build_parser = report_commands.add_parser(
        "build",
        help="Build the reports (all of them, or those you name) to PDF.",
        description="Build the reports of the project: every folder of report/, or the ones named. Its figures and tables "
                    "are those of the last run of the stages. Writing `enb report <name>` is the same as "
                    "`enb report build <name>`. With no folder in report/ nothing is built: `enb report new` makes one.")
    cli_parser.report_build_parser.add_argument("names", nargs="*", metavar="name", help="Reports to build: the folders report/<name>/ "
                                                                                    "(all of them if none is given).")
    cli_parser.report_build_parser.add_argument(
        "--container", action="store_const", const="container", dest="tools", default="auto",
        help="Build with the shared `enb-docs` container (LaTeX and pandoc) even if this machine has LaTeX.")
    cli_parser.report_build_parser.add_argument(
        "--host", action="store_const", const="host", dest="tools",
        help="Build only with the LaTeX and pandoc of this machine (by default the container is used if it has none).")
    cli_parser.report_build_parser.add_argument(
        "--force", action="store_true", dest="force",
        help="Build even the reports whose inputs did not change since their last build.")
    cli_parser.report_build_parser.add_argument(
        "--no-pdf", action="store_true", dest="no_pdf",
        help="Write the generated files (and run the build.py files) without compiling the documents.")
    cli_parser.report_list_parser = report_commands.add_parser(
        "list",
        help="List the plots (and their keys) that a report can include.",
        description="List the plots of the stages with the key that chooses them in your documents (<stage>:<name>), their "
                    "type, their variants (one figure per column) and how many of their figures and tables exist.")
    cli_parser.report_list_parser.add_argument("references", nargs="*", metavar="reference",
                                               help="Only the plots that match, e.g. 'perf:*' or 'perf:ratio[type=line]'.")
    cli_parser.report_check_parser = report_commands.add_parser(
        "check",
        help="Verify the plots that the reports choose, without building.",
        description="Verify that every plot chosen in the sources of the reports exists (file and line of each mistake), "
                    "without building anything.")
    cli_parser.report_check_parser.add_argument("names", nargs="*", metavar="name", help="Reports to check (all if none).")
    cli_parser.report_kits_parser = report_commands.add_parser(
        "kits",
        help="List the templates that `enb report new` can start from.",
        description="List the templates (kits): reports, slides and papers, in LaTeX or Markdown, those of enb and your "
                    "own. Yours are the folders <name>/ (with a kit.ini) in report_kits/ of the enb configuration folder and "
                    "in the folders that you add with `enb report kits add <folder>`: that is how your institution's or "
                    "group's templates are always at hand.")
    cli_parser.report_kits_parser.add_argument("action", nargs="?", default="list", choices=("list", "add", "remove"),
                                               metavar="list|add|remove",
                                               help="list (default); add: remember a folder with your kits (in your enb.ini, "
                                                    "option report_kits_dir); remove: forget it.")
    cli_parser.report_kits_parser.add_argument("folder", nargs="?", help="The folder to add or remove.")
    cli_parser.report_kits_parser.enb_examples = [
        ("enb report kits", "the kits of enb and yours, with where they are"),
        ("enb report kits add ~/work/templates", "every <name>/ with a kit.ini in it becomes a kit of yours"),
        ("enb report kits remove ~/work/templates", "forget that folder (the files are not touched)")]
    cli_parser.report_docs_parser = report_commands.add_parser(
        "docs",
        help="Manage the container that builds documents on machines without LaTeX.",
        description="The documents are built with the LaTeX and pandoc of the machine if they are installed, and otherwise in "
                    "one shared container image (`enb-docs`, built once per machine).")
    cli_parser.report_docs_parser.add_argument("action", nargs="?", default="status", choices=("status", "build", "remove"),
                                               metavar="status|build|remove",
                                               help="status: is the image built (default); build: build the image now; "
                                                    "remove: remove it.")

    # run command
    cli_parser.run_parser = cli_parser.subparsers.add_parser(
        "run",
        help="Run the stage scripts of the working dir in a container.",
        description="Run the stage scripts s<x.y>_*.py (or stage<x.y>_*.py) of the working dir, in the order of x.y, inside the "
                    "container whose definition is stored in the user configuration dir (`enb clean` removes it).")
    cli_parser.run_parser.add_argument(
        "args", nargs=argparse.REMAINDER,
        metavar="options",
        help=argparse.SUPPRESS)

    # touch command
    cli_parser.touch_parser = cli_parser.subparsers.add_parser(
        "touch",
        help="Set the modification times of the stage scripts in execution order.",
        description="Set the modification time of the stage scripts s<x.y>_*.py (or stage<x.y>_*.py) of the working dir in the order in "
                    "which `enb run` executes them (the first one is the oldest), so that `ls -tr` lists them in "
                    "execution order.")

    # clean command
    cli_parser.clean_parser = cli_parser.subparsers.add_parser(
        "clean",
        help="Remove what `enb run` keeps for the project.",
        description="Remove what `enb run` keeps for the project in the working dir: its container image, its local "
                    "build context and its container definition (in the user configuration dir).")
    cli_parser.clean_parser.add_argument(
        "--all", action="store_true", dest="clean_all",
        help="Remove it for all projects of this host, not only the one in the working dir. "
             "Images used by a container are kept.")

    # Help command
    cli_parser.help_parser = cli_parser.subparsers.add_parser(
        "help", help="Show this help.")

    # How the help screens group and describe the commands (see enb._cli.cli_help)
    for category, parsers in (("Experiments", (cli_parser.init_parser, cli_parser.run_parser, cli_parser.check_parser, cli_parser.report_parser,
                                               cli_parser.touch_parser, cli_parser.clean_parser)),
                              ("Data and plugins", (cli_parser.install_parser, cli_parser.csv_parser,
                                                    cli_parser.show_parser)),
                              ("Help", (cli_parser.help_parser,))):
        for command_parser in parsers:
            command_parser.enb_category = category
    cli_parser.run_parser.enb_sections = RUN_HELP_SECTIONS
    cli_parser.run_parser.enb_examples = [
        ("enb run", "all the stages, in order"),
        ("enb run 0", "every substage of group 0 (s0_*.py, s0.1_*.py, ...)"),
        ("enb run 1.5 --chunk_size 256", "only s1.5_*.py, with an option for the script"),
        ("enb run --dry-run 2", "only show the container commands for the stages of group 2"),
        ("enb run s0 -v --ssh_csv cluster.csv", "run on several computers with ray (stage first)"),
    ]
    cli_parser.install_parser.enb_examples = [
        ("enb install --list", "all the plugins and templates"),
        ("enb install --list -v", "the plugins of each category"),
        ("enb install --list -vv jpeg", "those that match `jpeg`, with details"),
        ("enb install hdf5 .", "install the hdf5 plugin in the working dir"),
        ("enb install template_basic_workflow_example my_project", "start a project from a template")]
    cli_parser.report_parser.enb_examples = [
        ("enb report", "the reports of the project, their kit and whether they are built"),
        ("enb report new report-latex results", "create report/results/ (any name): a LaTeX report"),
        ("enb report new slides-beamer talk_2027", "create report/talk_2027/: Beamer slides"),
        ("enb report new paper-ieee my_paper --authors 'A. B.'", "a paper, with its authors"),
        ("enb report new notes", "no kit: a LaTeX report called notes"),
        ("enb report build", "build every report"),
        ("enb report results talk_2027", "build only those two (short for `build`)"),
        ("enb report list 'perf:*'", "the keys that your documents use to choose plots"),
        ("enb report check", "verify the plots chosen in your sources"),
        ("enb report kits", "the templates (yours too) for `new`")]
    references = ("References: how a document chooses the plots of the stages", [
        "A reference is written [stage:]name[/variant][[k=v,...]]: the stage of the script (s2_perf.py is perf, or 2), the name= "
        "of the plot (or the start of it), /variant to take one figure of a plot that draws several, and [k=v] to keep the "
        "plots whose group, columns, type, analyzer or title contain v. A * chooses every plot that matches.",
        ("perf:ratio_vs_time", "the plot ratio_vs_time of the stage perf"),
        ("perf:ratio_vs_time/ratio", "only its figure for the column ratio (or /1, the first one)"),
        ("perf:*[type=line]", "all the line plots of the stage perf")])
    cli_parser.report_parser.enb_notes = [references]
    cli_parser.report_list_parser.enb_notes = [references]
    cli_parser.report_new_parser.enb_syntax = "[kit] <name> [options]"
    cli_parser.report_new_parser.enb_examples = [
        ("enb report new results", "report/results/, a LaTeX report"),
        ("enb report new report-md summary", "report/summary/, in Markdown (PDF and HTML)"),
        ("enb report new slides-beamer talk --title 'Results'", "report/talk/, Beamer slides"),
        ("enb report new paper-ieee my_paper --authors 'A. B.'", "report/my_paper/, an IEEE paper"),
        ("enb report new /path/to/template mine", "any template folder works as a kit"),
        ("enb report new uab-slides defense", "one of your own kits (see `enb report kits`)")]
    cli_parser.report_build_parser.enb_examples = [
        ("enb report build", "every report whose inputs changed"),
        ("enb report build --force", "every report, even if nothing changed"),
        ("enb report build results talk", "only those two; `enb report results talk` is the same"),
        ("enb report build --no-pdf", "write what enb generates, do not compile")]
    cli_parser.init_parser.enb_examples = [
        ("enb init", "a project in the working dir"),
        ("enb init my_experiment", "a project in the folder my_experiment/ (created if needed)"),
        ("enb init . --title 'My study' --authors 'A. B.'", "with the title and authors of the documents")]
    cli_parser.run_parser.enb_syntax = "[options] [stage] [script options]"

    return cli_parser


class PluginInstall(argparse.Action):
    """Action for installing an installable (Plugin, Template, etc).
    """

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: object,
                 option_string: str | None = None) -> None:
        if sys.argv[1:2] == ["plugin"]:
            print("Note: `enb plugin install` is deprecated, use `enb install <name> [dir]`.", file=sys.stderr)
        # Get plugin name and instance
        plugin_name = namespace.plugin_name.strip()
        assert " " not in plugin_name, \
            f"Plugin names cannot have spaces: {repr(plugin_name)}"
        try:
            plugin = [p for p in enb.plugins.list_all_installables() if
                      p.name == plugin_name][0]
        except IndexError:
            enb.logger.error(
                f"Invalid plugin name {repr(plugin_name)}. "
                "Run `enb install --list` to see all available plugins, "
                "or `enb install --list <something>` to filter that list.")
            sys.exit(1)

        # Configure output paths
        if namespace.destination_dir is None and not os.path.exists("plugins"):
            os.makedirs("plugins")
            with open(os.path.join("plugins", "__init__.py"), "w", encoding="utf-8"):
                pass
        destination_dir = namespace.destination_dir or os.path.join("plugins", plugin_name)
        if os.path.exists(destination_dir) and not issubclass(plugin, enb.plugins.Template):
            enb.logger.error(f"Error installing {repr(plugin.name)}.\n"
                             f"The destination dir {repr(destination_dir)} "
                             "already exists. Remove and try again.")
            sys.exit(1)
            
        # Install
        try:
            plugin.install(installation_dir=destination_dir)
        except (SyntaxError, ValueError, enb.plugins.installable.PipInstallError) as ex:
            enb.logger.error(
                f"Error installing plugin {repr(plugin_name)} into {repr(os.path.abspath(destination_dir))}. "
                f"The following exception was raised:\n{ex}")
            sys.exit(1)

        # Set status
        setattr(namespace, self.dest, 0)


class PluginList(argparse.Action):
    """Action for listing available plugins.
    """

    def installable_matches_querys(self, installable: type[enb.plugins.Installable], query_list: list[str]) -> bool:
        """Return true if and only if the installable matches any of the
        provided queries.
        """
        # pylint: disable=no-self-use
        query_list = [enb.plugins.installable.TAG_ALIASES.get(q.lower().strip(), q) for q in query_list]
        return any(query.lower() in installable.name.lower() or
                   (installable.label.lower()
                    and query in installable.label.lower()) or
                   any(query.lower() in author.lower() for author in
                       installable.contrib_authors)
                   or any(query.lower() in t
                          for t in installable.tags)
                   or any(query.lower() in t
                          for t in installable.tested_on)
                   for query in query_list)

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: object,
                 option_string: str | None = None) -> None:
        if sys.argv[1:2] == ["plugin"]:
            print("Note: `enb plugin list` is deprecated, use `enb install --list`.", file=sys.stderr)
        # Process input and obtain the list of installables (plugins)
        # that match the query (all if no query was presented)
        all_installables = enb.plugins.list_all_installables()
        filtered_installables = [
            i for i in all_installables
            if self.installable_matches_querys(
                i, namespace.filter if namespace.filter else [])] \
            if namespace.filter else all_installables
        if namespace.exclude:
            filtered_installables = [
                i for i in filtered_installables
                if not self.installable_matches_querys(
                    installable=i, query_list=namespace.exclude)]

        if namespace.filter or namespace.exclude:
            # A query: the plugins that match it (and their details with -vv)
            self.print_matching_plugins(all_installables=all_installables,
                                        filtered_installables=filtered_installables,
                                        namespace=namespace)
        elif options.verbose:
            # -v: the plugins of each category, alphabetically
            self.print_plugins_by_category(filtered_installables)
        else:
            # Without -v: only the categories
            self.print_available_tags(len(all_installables))

        # Print extra info
        if "-h" not in sys.argv:
            print()
            if not (namespace.filter or namespace.exclude) and not options.verbose:
                print("Add -v to list the plugins of each category, `enb install --list <category>` to list "
                      "only those of one,", end=" ")
            print("-vv for authorship and additional information, -h for full help.")

    def print_available_tags(self, plugin_count: int) -> None:
        """Show the categories (tags) of the plugins, with how many there are in each one."""
        # pylint: disable=no-self-use
        print(f"There are {plugin_count} plugins and templates, in these categories (a plugin may be in several):\n")
        tags = enb.plugins.installable.InstallableMeta.tag_to_installable
        descriptions = enb.plugins.installable.tag_to_description
        shown = [t for t in descriptions if t in tags] + sorted(t for t in tags if t not in descriptions)
        width = max(len(t) for t in shown)
        for tag in shown:
            count = len(tags[tag])
            terminal.shared_console().print(f"  - [bold #f3ac05]{tag:{width}s}[/] ({count:3d} plugin{'s' if count != 1 else ' '}) "
                       f"{descriptions.get(tag, '')}".rstrip())

    @staticmethod
    def installable_label(installable: type[enb.plugins.Installable]) -> str:
        """The label of an installable, as shown in the lists."""
        label = installable.label if installable.label else ''
        label = f"{label} (privative)" if "privative" in installable.tags else label
        label = label.strip()
        while label.endswith("."):
            label = label[:-1]
        while "  " in label:
            label = label.replace("  ", " ")
        return label[0].upper() + label[1:] if label else label

    def print_plugin_line(self, installable: type[enb.plugins.Installable]) -> None:
        """One line (or more, if the label is long) with the name and the label of an installable."""
        label = "\n".join(textwrap.wrap(self.installable_label(installable), 100,
                                        subsequent_indent=" " * 31))
        print(f"{installable.name:>25s} :: {label}.")

    def print_plugins_by_category(self, installables: list[type[enb.plugins.Installable]]) -> None:
        """Print the `installables` in sections, one per category (tag), each one in alphabetical order."""
        descriptions = enb.plugins.installable.tag_to_description
        tags = [t for t in descriptions if any(t in i.tags for i in installables)]
        for tag in tags:
            members = sorted((i for i in installables if tag in i.tags), key=lambda i: i.name.lower())
            terminal.shared_console().print(f"[bold #f3ac05]{tag}[/] ({len(members)}): {descriptions[tag]}\n")
            for installable in members:
                self.print_plugin_line(installable)
            print()

    def print_matching_plugins(self, all_installables: list[type[enb.plugins.Installable]],
                               filtered_installables: list[type[enb.plugins.Installable]],
                               namespace: argparse.Namespace) -> None:
        """Print the list of matching plugins, alphabetically.
        """
        # pylint: disable=no-self-use
        if namespace.filter and not filtered_installables:
            print(f"No plugin matched the filter criteria "
                  f"({', '.join(repr(f) for f in namespace.filter)}).")
            return
        print(f"Showing {len(filtered_installables)} plugins", end="")
        if namespace.filter:
            print(f" matching {'any of ' if len(namespace.filter) > 1 else ''}"
                  f"{', '.join(repr(f) for f in namespace.filter)}, "
                  f"out of {len(all_installables)} available", end="")
        print(".\n")
        for installable in sorted(filtered_installables, key=lambda i: i.name.lower()):
            self.print_plugin_line(installable)
            if enb.config.options.verbose and enb.config.options.verbose >= 2:
                installable.print_info()


class ShowStyles(argparse.Action):
    """Show the list of available styles for plotting.
    """

    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: object,
                 option_string: str | None = None) -> None:
        print("The following styles are available for plotting:\n\n\t- ",
              end="")
        print("\n\t- ".join(
            repr(s) for s in enb.analysis.draw.get_available_styles()))
        
class ShowVersion(argparse.Action):
    def __call__(self, parser: argparse.ArgumentParser, namespace: argparse.Namespace, values: object,
                 option_string: str | None = None) -> None:
        print(f"{enb.config.ini.get_key('enb', 'version')}")


def _find_persistence_folders(path: str) -> list[tuple[str, str]] | None:
    """Return the list of (folder, csv_path) selected by a path of `enb csv`, or None if there is none."""
    import enb.tables.table  # pylint: disable=import-outside-toplevel
    path = os.path.abspath(path)
    if os.path.isdir(path) and path.endswith(".parquet"):
        name = os.path.basename(path)[:-len(".parquet")]
        return [(path, os.path.join(os.path.dirname(path), f"persistence_{name}.csv"))]
    if os.path.isdir(path):
        found = []
        for root, dirs, _ in os.walk(path):
            for d in sorted(dirs):
                if d.endswith(".parquet"):
                    found.append((os.path.join(root, d),
                                  os.path.join(root, f"persistence_{d[:-len('.parquet')]}.csv")))
            dirs[:] = [d for d in dirs if not d.endswith(".parquet")]
        return found or None
    folder = enb.tables.persistence_folder_of(path)
    return [(folder, path)] if folder is not None and os.path.isdir(folder) else None


def check_command(scripts: list[str]) -> int:
    """Run each script with `ENB_CHECK=1` (see :mod:`enb._stages`) and show what they declared. Return the exit code."""
    import json
    import tempfile
    import enb.reports
    if not scripts:
        try:
            scripts = [name for _, name in enb._cli.project.list_stages(".")]
        except ValueError as error:
            print(error)
            return 1
    if not scripts:
        print("No stage scripts (s<x.y>_*.py or stage<x.y>_*.py) found in the working dir.")
        return 1
    environment = {enb._stages.CHECK_ENV: "1"}
    with tempfile.TemporaryDirectory(prefix="enb_check_") as tmp:
        # the plots of all the stages, once: the reports are up to date if they were built from them
        manifest_path = os.path.join(tmp, "manifest.json")
        try:
            manifest = enb._cli.project._manifest_from_stages(  # pylint: disable=protected-access
                os.getcwd(), enb._cli.project.list_stages("."))
            manifest = manifest or enb.reports.collect_manifest(os.getcwd(), scripts)
            with open(manifest_path, "w", encoding="utf-8") as file:
                json.dump(manifest, file)
            environment[enb._stages.CHECK_MANIFEST_ENV] = manifest_path
        except Exception:  # pylint: disable=broad-except
            pass  # each script then finds it by itself
        return _check_scripts(scripts, environment)


def _check_scripts(scripts: list[str], environment: dict[str, str]) -> int:
    """Run the scripts in check mode with the environment, show what each declared and return the exit code."""
    import subprocess
    failed = []
    for script in scripts:
        print(f"{script}:")
        result = subprocess.run([sys.executable, script], env=dict(os.environ, PYTHONIOENCODING="utf-8", **environment),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                                check=False)
        lines = [line for line in result.stdout.splitlines() if line.strip()]
        for line in lines:
            sys.stdout.write(f"  {line}\n")  # not print: the logger would wrap long lines and split the paths
        sys.stdout.flush()
        if result.returncode != 0:
            failed.append(script)
    print(f"\n{len(scripts) - len(failed)} of {len(scripts)} scripts checked fine" +
          (f"; problems in {', '.join(failed)}." if failed else "."))
    return 1 if failed else 0


def csv_command(paths: list[str]) -> int:
    """Build the CSV files of the persisted tables selected by paths (the persistence dir if empty),
    reporting the parquet blocks, the CSV and the row count of each table. Each CSV is always created again.
    Return the exit status."""
    import time  # pylint: disable=import-outside-toplevel
    import enb.tables._storage  # pylint: disable=import-outside-toplevel
    status = 0
    selected = []
    for path in (paths or [enb.config.options.persistence_dir]):
        tables = _find_persistence_folders(path)
        if tables is None:
            print(f"enb csv: no persisted table found for {path!r}")
            status = 1
        else:
            selected.extend(tables)
    built, total_rows = 0, 0
    for folder, csv_path in selected:
        store = enb.tables._storage.ParquetStore(folder, key_column="__atable_index")
        if not store.exists():
            print(f"enb csv: no persisted table found in {folder!r} (no manifest)")
            status = 1
            continue
        rows = store.row_count
        label = f"[{', '.join(b['file'] for b in store.blocks)}] -> {csv_path}"
        print(f"enb csv: {label} ({rows} rows)...")
        started = time.time()
        store.export_csv(csv_path)
        print(f"enb csv: done ({time.time() - started:.1f} s)")
        built += 1
        total_rows += rows
    print(f"enb csv: {built} CSV file(s) built ({total_rows} rows in total)")
    return status


def report_list_command(patterns: list[str]) -> int:
    """Run `enb report list [reference ...]`: print the key of every plot of the project (or those that the references
    choose) with its analyzer, columns and how many of its figures and tables exist."""
    from enb import _report_keys  # pylint: disable=import-outside-toplevel
    import enb.reports  # pylint: disable=import-outside-toplevel
    messages = []
    manifest = enb.reports.collect_manifest(os.getcwd(), messages=messages)
    for message in messages:
        sys.stdout.write(f"enb report: {message}\n")
    plots = manifest.get("plots") or []
    try:
        lines = [line for pattern in (patterns or [None]) for line in _report_keys.listing_lines(plots, pattern)]
    except _report_keys.ReferenceError as error:
        sys.stdout.write(f"enb report: {error}\n")
        return 1
    sys.stdout.write("\n".join(lines) + ("\n" if lines else "enb report: no plots are declared yet\n"))
    return 0


def _say(text: str) -> None:
    sys.stdout.write(f"enb report: {text}\n")  # not print: the logger would wrap long lines and split the paths
    sys.stdout.flush()


def report_status_command(parser: argparse.ArgumentParser) -> int:
    """Run `enb report` (no command): the reports of the project, their kit and their state ("built" with the path of the
    PDF, "out of date", "never built" or "failed", from what their last build remembered) and the commands that do the rest."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    from enb import _report_kits  # pylint: disable=import-outside-toplevel
    project_root = os.getcwd()
    names = enb.reports.run_report_names(project_root)
    folder_name = _platform.relpath(enb.reports.report_root(project_root))
    if not names:
        _say(f"no reports yet: there is no document in {folder_name}/, so `enb run` and `enb report build` build nothing.")
        _say("create one with a name of your choice, e.g. `enb report new report-latex results` or "
             "`enb report new slides-beamer talk` (`enb report kits` lists the templates).")
    else:
        _say(f"{len(names)} report(s) in {folder_name}/:")
        manifest = None
        if any(enb.reports.read_built_state(os.path.join(enb.reports.report_root(project_root), n)).get("digest") for n in names):
            manifest = enb.reports.collect_manifest(project_root)  # to know whether what they were built from changed
        rows = []
        for name in names:
            folder = os.path.join(enb.reports.report_root(project_root), name)
            ini = _report_kits.read_report_ini(folder) or {}
            state, pdfs = enb.reports.report_state(name, project_root, manifest)
            rows.append((name, ini.get("kit") or "your own",
                         state + (f" (PDF {os.path.join(folder_name, name, _platform.relpath(pdfs[0], folder))})" if pdfs else "")))
        width = [max(len(row[i]) for row in rows) for i in range(2)]
        for name, kit, state in rows:
            sys.stdout.write(f"    {name:<{width[0]}}  {kit:<{width[1]}}  {state}\n")
    sys.stdout.write("\n")
    _say("commands: `new <kit> <name>`, `build [name ...]`, `list [reference ...]`, `check`, `kits`, `docs`; "
         "`enb report -h` has the details and how a document chooses plots (references).")
    return 0


#: How a document of each format chooses a plot, as an example in the message after `enb report new`
FIGURE_EXAMPLES = {"latex": r"\enbfigure[caption={\enbtitle}]{stage:plot}", "markdown": "{{figure stage:plot}}"}


def report_new_command(words: list[str], title: str | None, subtitle: str, authors: str) -> int:
    """Run `enb report new [kit] <name>`: with one word it is the name and the kit is report-latex."""
    from enb import _report_kits  # pylint: disable=import-outside-toplevel
    words = [w for w in words if w]
    if len(words) == 1:
        if any(kit.name == words[0] for kit in _report_kits.list_kits()):
            _say(f"{words[0]!r} is a kit: give the name of your report after it, e.g. `enb report new {words[0]} my_report`")
            return 1
        words = ["report-latex"] + words
    try:
        kit = _report_kits.find_kit(words[0])
        folder = _report_kits.new_report(kit, words[1], os.getcwd(), title=title, subtitle=subtitle, authors=authors)
    except ValueError as error:
        _say(str(error))
        return 1
    import shlex  # pylint: disable=import-outside-toplevel
    name = shlex.quote(os.path.basename(folder))
    relative = _platform.relpath(folder)
    _say(f"created {relative} from the kit {kit.name} ({kit.kind}, {kit.format}).")
    style = os.path.join(relative, _report_kits.STYLE_FOLDER)
    _say(f"edit {os.path.join(relative, kit.main)}"
         + (f"; its look (class, theme, templates, logos...) is in {style}/" if os.path.isdir(style) else "")
         + f". `enb report build {name}` builds it (`enb run` builds it when the stages end).")
    _say(f"`enb report list` shows the plots that you can include by key, e.g. {FIGURE_EXAMPLES[kit.format]}")
    return 0


def report_kits_command(action: str = "list", folder: str | None = None) -> int:
    """Run `enb report kits [list|add|remove [folder]]`."""
    from enb import _report_kits  # pylint: disable=import-outside-toplevel
    if action in ("add", "remove"):
        if not folder:
            _say(f"`enb report kits {action}` needs the folder: enb report kits {action} ~/work/templates")
            return 2
        if action == "add":
            try:
                found = _report_kits.add_kits_folder(folder)
            except ValueError as error:
                _say(str(error))
                return 1
            _say(f"{os.path.abspath(os.path.expanduser(folder))} added to {_report_kits.user_ini_path()} (report_kits_dir); "
                 f"its kits: {', '.join(found)}")
        else:
            _say("removed from your kit folders" if _report_kits.remove_kits_folder(folder)
                 else f"{folder} is not one of your kit folders (see `enb report kits`)")
        return 0
    _say("kits (name, kind, format, where from, style folder, description); `enb report new <kit> <name>` makes a report "
         "from one; the look of each kit is in its style/ folder")
    sys.stdout.write("\n".join(_report_kits.kit_lines()) + "\n")
    for folder_of_kits in _report_kits.kits_folders():
        _say(f"your kits folder: {folder_of_kits}" + ("" if os.path.isdir(folder_of_kits) else " (it does not exist yet)"))
    _say("add another folder with `enb report kits add <folder>`; a kit is a folder <name>/ with a kit.ini and the files of "
         "the document (see the documentation, 'Your own kits')")
    return 0


def report_docs_command(action: str) -> int:
    """Run `enb report docs [status|build|remove]`."""
    from enb import _docs_image  # pylint: disable=import-outside-toplevel
    if action == "status":
        engine = _docs_image.find_engine()
        _say(f"image {_docs_image.image_tag()}: " + ("no container engine" if engine is None else
             "built" if _docs_image.image_exists(engine) else "not built yet (the first build with --container or without "
             "LaTeX on this machine makes it)") + f"; its definition is in {_docs_image.docs_folder()}")
        return 0
    try:
        if action == "build":
            engine, tag = _docs_image.ensure_image(say=_say)
            _say(f"{tag} is ready ({engine})")
        else:
            _say("removed " + (", ".join(_docs_image.remove_images()) or "nothing"))
    except _docs_image.DocsImageError as error:
        _say(str(error))
        return 1
    return 0


def report_check_command(names: list[str]) -> int:
    """Run `enb report check [name ...]`: check that every plot that the sources of the reports choose exists, without
    building anything. Return 0 if there is no error (missing files are only warnings)."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    project_root = os.getcwd()
    problem = _unknown_reports(project_root, names)
    if problem:
        _say(problem)
        return 1
    messages = []
    manifest = enb.reports.collect_manifest(project_root, messages=messages)
    lines, ok = enb.reports.check_reports(project_root, manifest, names)
    sys.stdout.write("".join(f"enb report: {line}\n" for line in messages + lines))
    return 0 if ok else 1


def report_build_command(names: list[str], compile_pdf: bool = True, tools: str = "auto", force: bool = False) -> int:
    """Run `enb report build [name ...]`: run the stage scripts in check mode to learn what they declared, build the reports
    `names` (all the folders of report/ if empty) as `enb run` does (those whose inputs did not change are not built again,
    unless `force`) and say what was done. Return the exit status."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    project_root = os.getcwd()
    if not names and not enb.reports.run_report_names(project_root):
        _say(f"nothing to build: there is no report in {_platform.relpath(enb.reports.report_root(project_root))}/. "
             "Create one with `enb report new <kit> <name>` (`enb report kits` lists the templates).")
        return 0
    problem = _unknown_reports(project_root, names)
    if problem:
        _say(problem)
        return 1
    messages = []
    manifest = enb.reports.collect_manifest(project_root, messages=messages)
    for message in messages:
        _say(message)
    try:
        results = enb.reports.build_reports(project_root, manifest, names or None, force=force, compile_pdf=compile_pdf,
                                            tools=tools)
    except ValueError as error:
        _say(str(error))
        return 1
    for result in results:
        for message in result.messages:
            _say(f"{result.name}: {message}")
        for pdf in result.pdfs:
            _say(f"{result.name}: PDF {_platform.relpath(pdf)}")
        if not result.ok:
            _say(f"{result.name}: FAILED")
    return 0 if all(result.ok for result in results) else 1


def _enter_project() -> str:
    """Make the folder of the project the working dir if the working dir is inside it (see
    :func:`enb.reports.find_project_root`), saying so. Return the project folder."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    root = enb.reports.find_project_root()
    if root != os.getcwd():
        os.chdir(root)
        _say(f"project in {root}")
    return root


def _unknown_reports(project_root: str, names: list[str]) -> str | None:
    """The message for the first of `names` that is not a report of the project (nothing is run to find out), or None."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    existing = enb.reports.run_report_names(project_root)
    for name in names:
        try:
            normalized = enb.reports.normalize_name(name)
        except ValueError as error:
            return str(error)
        if normalized not in existing:
            return (f"there is no report {name!r} in {_platform.relpath(enb.reports.report_root(project_root))}/ "
                    f"(reports: {', '.join(existing) or 'none'}; `enb report new <kit> {normalized}` creates one)")
    return None


def report_command(options: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    """Run `enb report <command>` (see its subparsers)."""
    command = options.report_command
    if command in (None, "build", "list", "check"):
        _enter_project()
    if command is None:
        return report_status_command(parser)
    if command == "new":
        return report_new_command([options.kit, options.name], options.title, options.subtitle, options.authors)
    if command == "build":
        return report_build_command(options.names, compile_pdf=not options.no_pdf, tools=options.tools, force=options.force)
    if command == "list":
        return report_list_command(options.references)
    if command == "check":
        return report_check_command(options.names)
    if command == "kits":
        return report_kits_command(options.action, options.folder)
    return report_docs_command(options.action)


REPORT_COMMANDS = ("new", "build", "list", "check", "kits", "docs")
#: The options of `enb report build`: `enb report --no-pdf` is `enb report build --no-pdf`
REPORT_BUILD_OPTIONS = ("--no-pdf", "--force", "--host", "--container")


def _report_shorthand(argv: list[str]) -> list[str]:
    """`enb report <name> ...` (when the project has the report `name`) and `enb report --no-pdf` (an option of `build`) are
    `enb report build ...`. Any other word or option is left to the parser, or to :func:`_unknown_report_word`."""
    if len(argv) > 2 and argv[1] == "report" and argv[2] not in REPORT_COMMANDS + ("-h", "--help"):
        if argv[2].startswith("-"):
            return argv[:2] + ["build"] + argv[2:] if argv[2] in REPORT_BUILD_OPTIONS else argv
        if _is_report_of_project(argv[2]):
            return argv[:2] + ["build"] + argv[2:]
    return argv


def _is_report_of_project(word: str) -> bool:
    import enb.reports  # pylint: disable=import-outside-toplevel
    try:
        return enb.reports.normalize_name(word) in enb.reports.run_report_names(enb.reports.find_project_root())
    except ValueError:
        return False


def _unknown_report_word(argv: list[str]) -> str | None:
    """The error message if `enb report <word>` has a word that is neither a command nor a report of the project (the stage
    scripts are not run to find out), else None. It offers the closest command or report."""
    import difflib  # pylint: disable=import-outside-toplevel
    import enb.reports  # pylint: disable=import-outside-toplevel
    if not (len(argv) > 2 and argv[1] == "report") or argv[2].startswith("-") or argv[2] in REPORT_COMMANDS:
        return None
    word = argv[2]
    reports = enb.reports.run_report_names(enb.reports.find_project_root())
    if _is_report_of_project(word):
        return None
    close = difflib.get_close_matches(word, list(REPORT_COMMANDS) + reports, n=1)
    return (f"unknown command or report {word!r}" + (f"; did you mean {close[0]!r}?" if close else "")
            + f" Commands: {', '.join(REPORT_COMMANDS)}. Reports: {', '.join(reports) or 'none yet'}. "
              "See `enb report -h`.")


def init_command(directory: str, title: str | None, authors: str) -> int:
    """Run `enb init [dir]`."""
    import enb._cli.init_project  # pylint: disable=import-outside-toplevel
    others = enb._cli.init_project.existing_stages(directory)
    created, skipped = enb._cli.init_project.init_project(directory, title=title, authors=authors)
    where = _platform.relpath(directory) if os.path.abspath(directory) != os.getcwd() else "."
    sys.stdout.write(f"enb init: project in {os.path.abspath(directory)}\n")
    if others:
        sys.stdout.write(f"enb init: warning: the folder already has stage scripts ({', '.join(others)}): the new ones are "
                         "added next to them, and `enb run` runs all of them in the order of their numbers\n")
    for path in created:
        sys.stdout.write(f"  created  {path}\n")
    for path in skipped:
        sys.stdout.write(f"  kept     {path} (it already existed)\n")
    prefix = "" if where == "." else f"cd {where} && "
    documents = [pdf for folder, pdf in (("report/results/", "report/results/main.pdf"), ("report/slides/", "report/slides/slides.pdf"))
                 if folder in created]
    stages = [name for name in ("s0_data.py", "s1_experiment.py") if name in created]
    if stages or documents:
        sys.stdout.write(f"Next: `{prefix}enb run` runs the stages and builds the reports"
                         + (f" ({', '.join(documents)})" if documents else "") + "; "
                         + ("edit the TODO marks in s1_experiment.py and in the documents, " if "s1_experiment.py" in stages
                            else "edit the TODO marks in the documents, " if documents else "")
                         + "`enb report` lists the reports.\n")
    return 0


def install_command(parser: argparse.ArgumentParser, options: argparse.Namespace) -> int:
    """Run `enb install`: list the available plugins and templates with --list, else install the one named."""
    if options.list_installables:
        options.filter = [word for word in (options.plugin_name, options.destination_dir) if word]
        PluginList(option_strings=[], dest="status")(parser, options, None)
        return 0
    if not options.plugin_name:
        parser.error("the name of the plugin to install is required (use --list to see the available ones)")
    PluginInstall(option_strings=[], dest="status")(parser, options, None)
    return getattr(options, "status", 0)


def main() -> None:
    """Entry point for the enb CLI (not just importing enb from a script). Ctrl-C ends it with one line and status 130,
    whatever the command was doing, instead of a traceback."""
    try:
        _main()
    except KeyboardInterrupt:
        sys.stderr.write("enb: interrupted (Ctrl-C), stopping.\n")
        sys.stderr.flush()
        sys.exit(130)


def _main() -> None:
    cli_parser = _get_cli_parser()
    unknown_word = _unknown_report_word(sys.argv)
    if unknown_word:
        _say(unknown_word)
        sys.exit(1)
    sys.argv[:] = _report_shorthand(sys.argv)
    cli_options, unrecognized = cli_parser.parse_known_args()
    if unrecognized and cli_options.command in ("report", "init"):  # only `enb run` forwards the options that it does not know
        leaf = {"report": getattr(cli_parser, f"report_{getattr(cli_options, 'report_command', None)}_parser",
                                  cli_parser.report_parser), "init": cli_parser.init_parser}[cli_options.command]
        leaf.error(f"unrecognized arguments: {' '.join(unrecognized)}")

    if cli_options.command is None:
        cli_parser.print_help()
        return
    elif cli_options.command == "init":
        sys.exit(init_command(cli_options.directory, cli_options.title, cli_options.authors))
    elif cli_options.command == "install":
        sys.exit(install_command(cli_parser.install_parser, cli_options))
    elif cli_options.command == "help":
        cli_parser.print_help()
        return
    elif cli_options.command == "run":
        try:
            engine, dry_run, stage, script_args, engine_opts, symlink_depth = enb._cli.project.split_run_args(
                sys.argv[sys.argv.index("run") + 1:])
            sys.exit(enb._cli.project.run_project(stage, engine=engine, dry_run=dry_run, script_args=script_args,
                                             engine_opts=engine_opts, symlink_depth=symlink_depth))
        except (ValueError, RuntimeError) as ex:
            print(f"Error: {ex}")
            sys.exit(1)
    elif cli_options.command == "clean" and cli_options.clean_all:
        result = enb._cli.project.clean_all_projects()
        print(f"Removed {len(result['images'])} images, {len(result['definitions'])} container definitions "
              f"and {len(result['build_contexts'])} build contexts")
        if result["kept_images"]:
            print("Not removed (probably used by a container): " + ", ".join(result["kept_images"]))
        for error in result["errors"]:
            print(f"Error: {error}")
        sys.exit(1 if result["errors"] else 0)
    elif cli_options.command == "clean":
        removed = enb._cli.project.clean_project(".")
        print(f"Removed {removed}" if removed else "Nothing to remove")
    elif cli_options.command == "touch":
        for _, name in enb._cli.project.touch_stages("."):
            print(name)
    elif cli_options.command == "csv":
        sys.exit(csv_command(cli_options.paths))
    elif cli_options.command == "report":
        sys.exit(report_command(cli_options, cli_parser.report_parser))
    elif cli_options.command == "check":
        sys.exit(check_command(cli_options.scripts))
    else:
        # Successful command run
        enb.logger.verbose("")


if __name__ == '__main__':
    main()
