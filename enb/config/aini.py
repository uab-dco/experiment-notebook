#!/usr/bin/env python3
"""
Automatic file-based configuration login based on the INI format.

The enb framework supports configuration files with `.ini` extension and format
compatible with python's configparser (https://docs.python.org/3/library/configparser.html#module-configparser),
e.g., similar to Window's INI files.

File-based configuration is used to determine the default value of enb.config.options and its CLI.
Furthermore, users may easily extend file-based configuration to their own needs.

When enb is imported, the following configuration files are read, in the given order.
Order is important because read properties overwrite any previously set values.

1. The `enb.ini` file provided with the enb library installation.

2. The `enb.ini` at the user's enb configuration dir. This path will be determined using the appdirs library,
   and will depend on the OS. In many linux boxes, this dir is `~/.config/enb`.

3. All `*.ini` files defined in the same folder as the called script, in lexicographical,
   case ignorant, order, except the ones that are specific of a script (see below). No recursive folder search is performed.

4. The `.ini` file with the name of the called script, if there is one (`s1_tune.ini` for `s1_tune.py`): the configuration
   of that stage only. A `.ini` file that has the name of a script of the folder (a `.py` with the same name, but the
   extension) is specific of that script: the other scripts do not read it. So the `.ini` files of a project (and the
   `enb.ini` of the user and the installation) are the configuration of all the stages, and each stage can change
   what it needs.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/18"

from typing import TYPE_CHECKING
import argparse
import os
import sys
import itertools
import glob
import ast
import configparser
import textwrap
import difflib

from .. import calling_script_dir, is_enb_cli, enb_installation_dir, user_config_dir
from .. import default_persistence_dir, default_base_dataset_dir, default_analysis_dir, default_output_plots_dir
from .._misc import Singleton as _Singleton, class_to_fqn, BootstrapLogger

if TYPE_CHECKING:
    from collections.abc import Iterable
    from typing import Any, TypeVar
    C = TypeVar("C", bound=type)


#: Sections that were renamed: old name -> new name
RENAMED_SECTIONS = {
    "enb.log.Logger": "enb.logger",
    "enb.progress.ConsoleReporter": "enb.progress",
}


def new_section_name(section: str) -> str | None:
    """The current name of an ini section that has an old name, or None if the name of the section is not old."""
    if section.startswith("enb.aanalysis."):
        return "enb.analysis." + section[len("enb.aanalysis."):]
    return RENAMED_SECTIONS.get(section)


def _is_script_ini(path: str) -> bool:
    """True if the `.ini` file `path` is named as a script of its folder (`s1_tune.ini`, if `s1_tune.py` is there): the
    configuration of that script only."""
    return os.path.isfile(os.path.splitext(path)[0] + ".py")


def _order_script_inis(paths: list[str]) -> list[str]:
    """The `.ini` files `paths` without those that are specific of other scripts than the called one, and the specific one
    of the called script (if any) at the end."""
    stem = os.path.splitext(os.path.basename(sys.argv[0]))[0] if sys.argv and sys.argv[0] else ""
    own = [path for path in paths if _is_script_ini(path) and os.path.splitext(os.path.basename(path))[0] == stem]
    return [path for path in paths if not _is_script_ini(path)] + own


def stage_ini_path(project_dir: str, script: str) -> str | None:
    """The `.ini` file of the stage `script` (a file name, e.g. `s1_tune.py`) of the project in `project_dir`, or None."""
    path = os.path.join(project_dir, os.path.splitext(os.path.basename(script))[0] + ".ini")
    return path if os.path.isfile(path) else None


class AdditionalIniParser(argparse.ArgumentParser):
    def __init__(self) -> None:
        # No abbreviations: `--in` or `--ini_x` of a script's own parser must not be taken as enb's `--ini`
        super().__init__(add_help=False, allow_abbrev=False)
        self.add_argument("--extra_ini_paths", "--ini", nargs="+", required=False, default=[])

    def get_extra_ini_paths(self) -> list[str]:
        extra_ini_paths = []
        parsed_options, remaining_options = self.parse_known_args()

        if is_enb_cli:
            # The --ini option is not documented in the main enb CLI for simplicity. Remove it once
            # it has been used to avoid any parsing error
            sys.argv = sys.argv[0:1] + remaining_options

        for path in parsed_options.extra_ini_paths:
            if not os.path.exists(path):
                raise SyntaxError(f"Input ini path {path} does not exist. Run with -h for help.")
            extra_ini_paths.append(os.path.abspath(path))
        return extra_ini_paths


class Ini(metaclass=_Singleton):
    """Class of the enb.config.ini object, that exposes file-defined configurations.
    """
    global_ini_path = os.path.join(enb_installation_dir, "config", "enb.ini")
    user_ini_path = os.path.join(user_config_dir, "enb.ini")
    # The folder of the *.ini files of the project: that of the calling script or, for the `enb` command, the
    # working dir (the folder of the `enb` executable, e.g. a virtual environment's bin/, is not the project)
    local_ini_dir = os.getcwd() if is_enb_cli else calling_script_dir
    local_ini_paths = sorted(glob.glob(os.path.join(local_ini_dir, "*.ini")),
                             key=lambda s: os.path.basename(s).lower())
    # The .ini files that are named as a script of the folder are the configuration of that script: only the called one
    # reads its own, after all the others (so that it can change what they set)
    local_ini_paths = _order_script_inis(local_ini_paths)
    extra_ini_paths = AdditionalIniParser().get_extra_ini_paths()

    #: Section of the ini files with the values of the enb.config.options
    options_section = "enb.config.options"

    def __init__(self) -> None:
        super().__init__()
        # Keep track of what config files have been used to get the final result
        self.used_config_paths = []
        # The last file that has defined each (section, key), and the keys of each file, for error messages
        self.key_sources = {}
        self.file_keys = {}
        self.extra_ini_paths = list(self.extra_ini_paths) if self.extra_ini_paths is not None else []

        # Parse configuration files with the specified prioritization:
        # installation < user < project (script folder) < command line (--ini) < those listed in extra_ini_paths
        self.config_parser = configparser.ConfigParser()
        self.update_from_path(self.global_ini_path)
        # The default values of the options that are computed from the location of the script (a None in any
        # ini file means "use the computed default")
        self.computed_defaults = {}
        self.set_computed_default("persistence_dir", default_persistence_dir)
        self.set_computed_default("base_dataset_dir", default_base_dataset_dir)
        self.set_computed_default("analysis_dir", default_analysis_dir)
        self.set_computed_default("plot_dir", default_output_plots_dir)
        self.set_computed_default("project_root", calling_script_dir)

        if os.path.exists(self.user_ini_path):
            self.update_from_path(self.user_ini_path)
        for ini_path in self.all_ini_paths:
            self.update_from_path(ini_path)
        self._read_listed_extra_ini_paths()
        self._apply_computed_defaults()

    def set_computed_default(self, name: str, value: str | os.PathLike | None) -> None:
        """Register `value` as the default of the option `name` of the `enb.config.options` section, to be used
        when no ini file (nor the command line) defines it, or an ini file sets it to None.
        Values are plain strings (paths); a None value registers nothing.
        """
        if value is None:
            return
        self.computed_defaults[name] = str(value)
        self._apply_computed_defaults()

    def _apply_computed_defaults(self) -> None:
        """Fill the keys that are missing or None with their computed default."""
        for name, value in self.computed_defaults.items():
            try:
                current = self.get_key(self.options_section, name)
            except KeyError:
                current = None
            if current is None or current == "":
                self.set_key(self.options_section, name, value)

    def _read_listed_extra_ini_paths(self) -> None:
        """The `extra_ini_paths` option can also be given in an ini file, as a list of paths (relative paths are
        relative to the folder of the file that lists them). Those files are read after all the others, and may
        list further ones.
        """
        for _ in range(16):
            try:
                listed = self.get_key(self.options_section, "extra_ini_paths")
            except KeyError:
                return
            if isinstance(listed, str):
                listed = [listed]
            if not isinstance(listed, (list, tuple)):
                return
            source = self.key_sources.get((self.options_section, "extra_ini_paths"))
            base = os.path.dirname(source) if source else self.local_ini_dir
            new_paths = []
            for path in listed:
                if not isinstance(path, str) or not path:
                    continue
                path = os.path.abspath(os.path.join(base, os.path.expanduser(path)))
                if path in self.used_config_paths or path in self.all_ini_paths or path in new_paths:
                    continue
                if not os.path.isfile(path):
                    sys.stderr.write(f"Warning: the .ini file {path} listed in extra_ini_paths ({source}) "
                                     f"does not exist. It is ignored.\n")
                    # Do not warn again in the next round
                    self.extra_ini_paths.append(path)
                    continue
                new_paths.append(path)
            if not new_paths:
                return
            self.extra_ini_paths.extend(new_paths)
            for path in new_paths:
                self.update_from_path(path)

    @property
    def all_ini_paths(self) -> tuple[str, ...]:
        """Get a list of all used ini paths.
        """
        return tuple(itertools.chain(self.local_ini_paths, self.extra_ini_paths))

    def update_from_path(self, ini_path: str) -> None:
        """Update the current configuration by reading the contents of ini_path.

        This never raises because of the contents of the file: if it is invalid in any way (no section headers,
        syntax errors, duplicated keys, unreadable or non-text file), enb ignores that file entirely and prints
        a warning. The file is never modified or reinterpreted.
        (enb.logger does not exist yet: the ini files are read while enb is being imported.)
        """
        # The file is parsed on its own and merged only if it is valid: a rejected file has no effect at all
        parsed = configparser.ConfigParser()
        try:
            if parsed.read(ini_path, encoding="utf-8") != [ini_path]:
                raise configparser.ParsingError("Error parsing file.")
            # Interpolation (e.g., %(name)s) is applied here, within each file. The result is escaped so that
            # a literal % in the file (written as %%) is a literal % in the merged configuration, too.
            merged = {name: {k: v.replace("%", "%%") for k, v in section.items()} for name, section in parsed.items()}
            self.config_parser.read_dict(merged)
        except (configparser.Error, OSError, UnicodeDecodeError, ValueError) as ex:
            self._warn_ignored(ini_path, ex)
            return
        self.used_config_paths.append(ini_path)
        keys_in_file = {name: list(section) for name, section in merged.items()}
        self.file_keys[ini_path] = keys_in_file
        for name, keys in keys_in_file.items():
            for key in keys:
                self.key_sources[(name, key)] = ini_path

    @staticmethod
    def _warn_ignored(ini_path: str, ex: Exception | str) -> None:
        if isinstance(ex, configparser.InterpolationError):
            ex = f"{ex.message} (write a literal % as %%)"
        sys.stderr.write(f"Warning: found invalid ini path {ini_path} ({repr(ex).strip()}). "
                         f"Any configuration in this file will be ignored.\n")

    def get_key(self, section: str, name: str) -> Any:
        """Return a read key value in the given section (if existing),
        after applying ast.literal_eval on the value to recognize any
        valid python literals (essentially numbers, lists, dicts, tuples, booleans and None).
        """
        try:
            raw = self.config_parser[section][name]
        except configparser.InterpolationError:
            # Not a valid reference (e.g., a lone % that was set programmatically): the text itself is the value
            raw = self.config_parser.get(section, name, raw=True)
        try:
            # Attempt to interpret the string as a literal
            return ast.literal_eval(raw)
        except (SyntaxError, ValueError):
            # The key could not be parsed as a literal, it is returned as a string
            # (this is configparser's default)
            return raw

    def set_key(self, section: str, name: str, value: str) -> None:
        """Set the value of a key in a section.
        :param section: .ini section, e.g., "enb.config.options"
        :param name: key of the parameter to modify.
        :param value: value to be set.
        """
        self.config_parser[section][name] = value.replace("%", "%%") if isinstance(value, str) else value

    def source_of(self, name: str, section: str | None = None) -> str | None:
        """Return the path of the last ini file that defines the key `name` of `section` (by default, that of
        the enb.config.options), or None if no file defines it (i.e., it is a computed default).
        """
        return self.key_sources.get((section or self.options_section, name))

    def warn_unknown_option_keys(self, known_names: Iterable[str]) -> None:
        """Print a warning for each key of the `enb.config.options` section of the user, project and extra ini
        files that is not the name of an option, suggesting the closest option name if there is a similar one.
        The ini file that comes with enb is not checked.
        """
        known_names = sorted(set(known_names))
        for ini_path in self.used_config_paths:
            if ini_path == self.global_ini_path:
                continue
            for key in self.file_keys.get(ini_path, {}).get(self.options_section, []):
                if key in known_names:
                    continue
                suggestion = difflib.get_close_matches(key, known_names, n=1, cutoff=0.7)
                hint = f" Did you mean {suggestion[0]!r}?" if suggestion else ""
                sys.stderr.write(f"Warning: unknown option {key!r} in section [{self.options_section}] of "
                                 f"{ini_path}; it has no effect.{hint}\n")

    def warn_old_section_names(self) -> None:
        """Print a warning for each section of the user, project and extra ini files that has the name that it had
        before enb reorganized its modules (it has no effect now), naming the section that replaces it."""
        for ini_path in self.used_config_paths:
            if ini_path == self.global_ini_path:
                continue
            for section in self.file_keys.get(ini_path, {}):
                new_name = new_section_name(section)
                if new_name is not None:
                    sys.stderr.write(f"Warning: section [{section}] of {ini_path} has no effect: it is now called "
                                     f"[{new_name}]. Rename it (see tools/migrate_names.py in the enb sources).\n")

    @property
    def sections_by_name(self) -> dict[str, configparser.SectionProxy]:
        """Get a list of all configparser.Section instances, including the default section.
        """
        return dict(self.config_parser.items())

    def __repr__(self) -> str:
        s = "File-based configuration for enb, originally read in this order:\n  - "
        s += "\n  - ".join(self.used_config_paths)
        s = textwrap.indent(s, "# ")
        for section_name, section in sorted(ini.sections_by_name.items()):
            if not section:
                continue
            s += "\n\n"
            s += f"[{section_name}]\n\n"
            for k, v in sorted(section.items()):
                s += f"{k} = {v}\n"
        return s


# Export the ini object
ini = Ini()
assert ini is Ini(), "Singleton not working for enb.config.ini"


def ini_section_of(cls: type) -> str:
    """The name of the section of the `.ini` files with the managed attributes of cls: its fully qualified name, or,
    for the classes of enb, the public name that they declare (e.g., `enb.analysis.Analyzer`, `enb.logger`)."""
    return cls.__dict__.get("_ini_section") or class_to_fqn(cls)


def managed_attributes(cls: C) -> C:
    """Decorator for classes so that their (class) attributes are set
    based on the `.ini` files found. Attributes starting with `_` are not considered.

    Values are read from the section titled as the classes fully qualified name
    (the classes of enb use their public name instead, see :func:`ini_section_of`, e.g., the
    `[enb.analysis.ScalarNumericAnalyzer]` header in one of the .ini files).

    Note that adding keys to that section corresponding to attributes not present
    in the definition of cls are ignored, i.e., new attributes are not added to cls.
    """
    try:
        # This import will work once the config submodule is finished loading
        from .._console.log import logger
    except ImportError:
        # Allow displaying messages conditionally while the config submodule is loading
        logger = BootstrapLogger()

    cls_fqn = ini_section_of(cls)

    for attribute, old_value in ((k, v) for k, v in cls.__dict__.items()
                                 if not k.startswith("_")
                                    and not k == "column_to_properties"
                                    and not callable(v)
                                    and not isinstance(v, classmethod)
                                    and not isinstance(v, property)):
        try:
            setattr(cls, attribute, ini.get_key(cls_fqn, attribute))
            if getattr(cls, attribute) != old_value \
                    and str(getattr(cls, attribute)) != str(old_value):
                logger.debug(
                    f"Updating {cls_fqn}.{attribute} = {getattr(cls, attribute)} based on .ini files "
                    f"(it was {old_value})")
        except KeyError:
            found_in_bases = _add_base_attributes_recursively(attribute, cls)
            if not found_in_bases:
                logger.warn(f"The {cls_fqn} class is decorated with "
                            f"enb.ini.managed.attributes, but contains an attribute "
                            f"{repr(attribute)} which is not present in its configuration nor in any of "
                            f"its base classes. "
                            f"The class' default value in the python code definition of ({cls.__dict__[attribute]}) "
                            f"is used instead.")

    for k, v in ini.sections_by_name[cls_fqn].items():
        if not hasattr(cls, k):
            logger.warn(
                f"In the .ini configuration files, managed attribute {repr(k)} is defined for {cls_fqn}, "
                f"but {cls.__name__} itself does not define that class attribute. The attribute is NOT added "
                f"to {cls.__name__}.")

    return cls


def _add_base_attributes_recursively(attribute: str, base_cls: type, current_cls: type | None = None) -> bool:
    """Given a class base_cls, attempt to get the value of attribute defined for any of its base classes,
    recursively.

    :param attribute: name of the attribute to be queried and potentially set.
    :param base_cls: class whose attribute is being managed.
    :param current_cls: used for recursion, it must be None when invoked outside this method.
    """
    if current_cls is None:
        current_cls = base_cls

    found_in_bases = False

    try:
        setattr(base_cls, attribute, ini.get_key(section=ini_section_of(current_cls), name=attribute))
        found_in_bases = True
    except KeyError:
        for base in current_cls.__bases__:
            if base is None:
                continue
            if _add_base_attributes_recursively(attribute=attribute, base_cls=base_cls,
                                                current_cls=base):
                found_in_bases = True
                break

    return found_in_bases
