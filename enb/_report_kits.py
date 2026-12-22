#!/usr/bin/env python3
"""Kits: the templates that `enb report new <kit> <name>` copies into `report/<name>/` of a project.

A kit is a folder with a `kit.ini` (section `[kit]`: `kind` = report, slides or paper; `format` = latex or markdown;
`description`; `main`, the file that is compiled; for Markdown, the pandoc commands `pdf` and `html`, with `{src}` and `{stem}`;
or, for a template that comes with its own build system (e.g. a `buildDoc.sh`), the command `build` that is run in the folder of the
report and the glob `output` of the PDFs that it writes)
and the files of the template. Text files may have `@@title@@`, `@@subtitle@@`, `@@authors@@`, `@@date@@` and `@@name@@`,
which are replaced when the kit is copied (the values are written escaped for the format). Nothing in a kit mentions enb in
the documents that it produces: the title block and the style are yours.

Kits come from, in this order of priority:

1. a folder that you give (`enb report new /path/to/template mytalk`): a `kit.ini` is optional there (the main file is the
   only `.tex` with a `\\documentclass`, or the only `.md`);
2. your own kits, the folders `<user config dir>/report_kits/<name>/` (e.g. `~/.config/enb/report_kits/`): your institution's
   templates, with logos, are kept there, outside any project and any repository;
3. the kits that ship with enb (`enb/report_kits/`).

After copying, `report/<name>/report.ini` says which kit it came from, its kind and format and the file to compile, so that
`enb report <name>` builds it (see :mod:`enb.reports`).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import configparser
import dataclasses
import datetime
import os
import shutil
import re

import enb
from enb import _platform
from enb._report_refs import latex_escape

#: Folder of the kits that ship with enb
BUNDLED_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "report_kits")
KIT_FILE, REPORT_FILE = "kit.ini", "report.ini"
#: Folder of a kit (and of the reports made from it) with everything that gives the document its look: title block, class,
#: theme, templates, logos... The files of the documents themselves stay clean of it
STYLE_FOLDER = "style"
KINDS, FORMATS = ("report", "slides", "paper"), ("latex", "markdown")
_TEXT_EXTENSIONS = (".tex", ".md", ".sty", ".cls", ".bib", ".txt", ".css", ".latex", ".ini", ".yaml", ".yml", ".html")


def user_kits_folder() -> str:
    """The default folder of the kits of the user (it may not exist)."""
    return os.path.join(enb.user_config_dir, "report_kits")


def configured_kits_folders() -> list[str]:
    """The folders that the user has added with `enb report kits add` (option `report_kits_dir`, `:` separated)."""
    value = str(getattr(enb.config.options, "report_kits_dir", "") or "")
    return [os.path.abspath(os.path.expanduser(part)) for part in value.split(":") if part.strip()]


def kits_folders() -> list[str]:
    """All the folders with kits of the user, in order: the default one and then the configured ones (a later folder hides
    the kits with the same name of an earlier one)."""
    folders = [user_kits_folder()]
    folders += [folder for folder in configured_kits_folders() if folder not in folders]
    return folders


def user_ini_path() -> str:
    """The `enb.ini` of the user, where `enb report kits add` keeps the folders."""
    return os.path.join(enb.user_config_dir, "enb.ini")


def write_configured_kits_folders(folders: list[str], ini_path: str | None = None) -> str:
    """Set `report_kits_dir` in the user `enb.ini` (created if needed; the rest of the file and its comments are kept) and in the
    running options. Return the path of the file."""
    ini_path = ini_path or user_ini_path()
    line = "report_kits_dir = " + ":".join(folders)
    lines = []
    if os.path.isfile(ini_path):
        with open(ini_path, encoding="utf-8") as file:
            lines = file.read().splitlines()
    section = None
    for position, current in enumerate(lines):
        stripped = current.strip()
        if stripped.startswith("["):
            section = stripped
        elif section == "[enb.config.options]" and re.match(r"report_kits_dir\s*[=:]", stripped):
            lines[position] = line
            break
    else:
        if "[enb.config.options]" in (item.strip() for item in lines):
            lines.insert([item.strip() for item in lines].index("[enb.config.options]") + 1, line)
        else:
            lines += (["" ] if lines else []) + ["[enb.config.options]", line]
    os.makedirs(os.path.dirname(ini_path), exist_ok=True)
    with open(ini_path, "w", encoding="utf-8") as file:
        file.write("\n".join(lines) + "\n")
    enb.config.options.report_kits_dir = ":".join(folders)
    return ini_path


def add_kits_folder(folder: str) -> list[str]:
    """Keep `folder` as a folder with kits of the user. ValueError if it is not a folder or has no kit."""
    folder = os.path.abspath(os.path.expanduser(folder))
    if not os.path.isdir(folder):
        raise ValueError(f"{folder} is not a folder")
    found = [entry for entry in sorted(os.listdir(folder)) if os.path.isfile(os.path.join(folder, entry, KIT_FILE))]
    if not found:
        raise ValueError(f"{folder} has no kit: a kit is a folder <name>/ with a kit.ini (see `enb report kits -h`)")
    folders = configured_kits_folders()
    if folder not in folders:
        folders.append(folder)
        write_configured_kits_folders(folders)
    return found


def remove_kits_folder(folder: str) -> bool:
    """Forget a folder added with :func:`add_kits_folder`; False if it was not one."""
    folder = os.path.abspath(os.path.expanduser(folder))
    folders = configured_kits_folders()
    if folder not in folders:
        return False
    write_configured_kits_folders([f for f in folders if f != folder])
    return True


@dataclasses.dataclass
class Kit:
    """A template of a report: `name`, `folder`, `kind`, `format`, `description`, the `main` file and, for Markdown kits, the
    pandoc commands of each output (`outputs`: extension -> command). `source` is where it comes from."""
    name: str
    folder: str
    kind: str = "report"
    format: str = "latex"
    description: str = ""
    main: str = ""
    outputs: dict = dataclasses.field(default_factory=dict)
    source: str = "enb"
    build: str = ""
    output: str = ""


#: A line whose first thing is `\\documentclass`: a comment that names it (as the style files of the kits do) is not one
_DOCUMENTCLASS_RE = re.compile(r"^[ \t]*\\documentclass", re.MULTILINE)


def is_latex_document(path: str) -> bool:
    """True if the file is a LaTeX document (a main file): it has a line that starts with `\\documentclass`, not counting the
    comments. It is the one test that enb uses everywhere to tell a main file from the files that it inputs."""
    try:
        with open(path, encoding="utf-8", errors="replace") as file:
            return bool(_DOCUMENTCLASS_RE.search(file.read(20000)))
    except OSError:
        return False


def _infer_main(folder: str) -> tuple[str, str]:
    """`(main, format)` of a template folder without `kit.ini`: its only document."""
    documents = []
    for entry in sorted(os.listdir(folder)):
        path = os.path.join(folder, entry)
        if entry.endswith(".tex") and os.path.isfile(path):
            if is_latex_document(path):
                documents.append((entry, "latex"))
        elif entry.endswith(".md") and os.path.isfile(path):
            documents.append((entry, "markdown"))
    if len(documents) != 1:
        raise ValueError(f"{folder} has no kit.ini and {len(documents)} documents: add a kit.ini with the `main` file")
    return documents[0]


def load_kit(folder: str, name: str | None = None, source: str = "enb") -> Kit:
    """The kit in `folder` (its `kit.ini` if it has one)."""
    folder = os.path.abspath(folder)
    name = name or os.path.basename(folder)
    parser = configparser.ConfigParser(interpolation=None)
    ini_path = os.path.join(folder, KIT_FILE)
    if os.path.isfile(ini_path):
        parser.read(ini_path, encoding="utf-8")
    section = parser["kit"] if parser.has_section("kit") else {}
    main, fmt = section.get("main", ""), section.get("format", "")
    if not main or not fmt:
        inferred_main, inferred_format = _infer_main(folder)
        main, fmt = main or inferred_main, fmt or inferred_format
    kit = Kit(name=name, folder=folder, kind=section.get("kind", "report"), format=fmt,
              description=section.get("description", ""), main=main, source=source,
              outputs={ext: section[ext] for ext in ("pdf", "html") if section.get(ext)},
              build=section.get("build", ""), output=section.get("output", ""))
    if kit.kind not in KINDS or kit.format not in FORMATS:
        raise ValueError(f"{ini_path}: kind must be one of {', '.join(KINDS)} and format one of {', '.join(FORMATS)}")
    if not os.path.isfile(os.path.join(folder, kit.main)):
        raise ValueError(f"the main file {kit.main!r} of the kit {name!r} is not in {folder}")
    return kit


def list_kits() -> list[Kit]:
    """The kits of the user and those of enb (a kit of the user hides one of enb with the same name), sorted by name."""
    kits = {}
    for source, base in [("enb", BUNDLED_FOLDER)] + [("user", folder) for folder in kits_folders()]:
        if not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            folder = os.path.join(base, entry)
            if os.path.isdir(folder) and not entry.startswith((".", "_")):
                try:
                    kits[entry] = load_kit(folder, entry, source)
                except ValueError as error:
                    enb.logger.debug(f"Skipping the report kit {folder}: {error}")
    return [kits[name] for name in sorted(kits)]


def find_kit(name_or_path: str) -> Kit:
    """The kit with that name, or the template in that folder. ValueError (listing the kits) if there is none."""
    if os.path.isdir(os.path.expanduser(name_or_path)) and (os.sep in name_or_path or name_or_path.startswith(".")
                                                              or name_or_path.startswith("~")):
        return load_kit(os.path.expanduser(name_or_path), source="folder")
    for kit in list_kits():
        if kit.name == name_or_path:
            return kit
    raise ValueError(f"there is no report kit {name_or_path!r}; the kits are: "
                     f"{', '.join(k.name for k in list_kits()) or 'none'} (or give the folder of a template)")


def kit_lines() -> list[str]:
    """The lines of `enb report kits`: name, kind, format, where it comes from, its style folder and what it is."""
    kits = list_kits()
    width = max((len(k.name) for k in kits), default=0)
    return [f"{k.name:<{width}}  {k.kind:<6} {k.format:<8} {k.source:<5} "
            f"{(STYLE_FOLDER + '/') if os.path.isdir(os.path.join(k.folder, STYLE_FOLDER)) else '-':<7} {k.description}"
            for k in kits]


def _substitute(text: str, values: dict, fmt: str) -> str:
    def value(match: re.Match) -> str:
        raw = values.get(match.group(1))
        if raw is None:
            return match.group(0)
        return latex_escape(raw) if fmt == "latex" else str(raw).replace("\\", "\\\\").replace('"', '\\"')
    return re.sub(r"@@(\w+)@@", value, text)


def new_report(kit: Kit, name: str, project_root: str, title: str | None = None, subtitle: str = "",
               authors: str = "Author", date: str | None = None) -> str:
    """Copy `kit` to `<project_root>/report/<name>/` (which must not exist), replace the `@@...@@` values, drop `kit.ini` and
    write `report.ini`. Return the folder."""
    from enb import reports  # pylint: disable=import-outside-toplevel
    name = reports.normalize_name(name)
    folder = os.path.join(reports.report_root(project_root), name)
    if os.path.exists(folder):
        raise ValueError(f"{_platform.relpath(folder)} already exists: choose another name or remove it")
    values = dict(title=title or os.path.basename(os.path.abspath(project_root)), subtitle=subtitle, authors=authors,
                  date=date or datetime.date.today().isoformat(), name=name)
    shutil.copytree(kit.folder, folder, ignore=shutil.ignore_patterns(KIT_FILE, "__pycache__", ".*"))
    with open(os.path.join(folder, ".gitignore"), "w", encoding="utf-8") as file:
        file.write("# What enb remembers about the last build of this report (it changes at each build)\n"
                   f"{reports.BUILT_STATE_FILE}\n")
        if kit.format == "latex":
            file.write("# What LaTeX writes when it compiles; _generated/ is kept: it has the figures, so the folder compiles "
                       "anywhere\n" + "".join(f"*{extension}\n" for extension in (
                           ".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".bcf", ".run.xml", ".fls", ".fdb_latexmk",
                           ".synctex.gz", ".nav", ".snm", ".vrb")))
    for base, _, files in os.walk(folder):
        for file_name in files:
            path = os.path.join(base, file_name)
            if file_name.endswith(_TEXT_EXTENSIONS):
                try:
                    with open(path, encoding="utf-8") as file:
                        text = file.read()
                except UnicodeDecodeError:
                    continue  # not UTF-8 (e.g., an old class or bibliography style): copied as it is
                new_text = _substitute(text, values, kit.format)
                if new_text != text:
                    with open(path, "w", encoding="utf-8") as file:
                        file.write(new_text)
    parser = configparser.ConfigParser(interpolation=None)
    parser["report"] = dict(kit=kit.name, kind=kit.kind, format=kit.format, main=kit.main,
                            **{ext: command for ext, command in kit.outputs.items()},
                            **({"build": kit.build, "output": kit.output} if kit.build else {}))
    with open(os.path.join(folder, REPORT_FILE), "w", encoding="utf-8") as file:
        file.write("# Written by `enb report new`: how enb builds this report (`enb report <name>`). Yours to edit.\n")
        parser.write(file)
    return folder


def read_report_ini(folder: str) -> dict | None:
    """The `[report]` section of `report.ini` in a report folder (kind, format, main, pdf, html...), or None."""
    path = os.path.join(folder, REPORT_FILE)
    if not os.path.isfile(path):
        return None
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(path, encoding="utf-8")
    return dict(parser["report"]) if parser.has_section("report") else None
