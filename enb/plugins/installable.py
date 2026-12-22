#!/usr/bin/env python3
"""Installable interface used for plugins and templates.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/08/01"

from typing import TYPE_CHECKING
import builtins
import os
import sys
import glob
import importlib
import inspect
import shutil
import requests
import subprocess
import textwrap
import collections
import pandas as pd
import hashlib
import urllib.parse
import importlib.metadata
import enb._misc
from enb import _platform

if TYPE_CHECKING:
    from collections.abc import Iterable


class PipInstallError(Exception):
    """Raised when pip fails to install the dependencies of an installable. The message suggests how to organize
    a project so that a failure here does not prevent the remaining stages from loading."""

    hint = ("Tip: do the installation in its own stage (for example s0_install.py, which only calls `enb install ...` or "
            "`enb.plugins.install(...)`), so that when it fails the error is isolated there and the remaining stages "
            "are not affected, and you can fix the problem and run just that stage again (`enb run s0`).")


#: Old names of the tags, and the tag that now replaces them
TAG_ALIASES = {"codec": "compression", "data compression": "compression", "image": "compression",
               "project": "template"}


class InstallableMeta(type):
    """Installable classes are not meant to be instantiated, just to be defined to declare
    the presence of Installables. This metaclass is used to perform basic checks on the
    declared Installable subclasses.
    """
    installable_file_name = "__plugin__.py"
    valid_tested_on_strings = {"linux", "macos", "windows"}

    # Stores all defined Installables by name
    name_to_installable = dict()
    # Stores all defined Installables by tag
    tag_to_installable = collections.defaultdict(list)

    def __init__(cls, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        cls.name = cls.name.lower().strip() if cls.name else None
        if cls.name is not None:
            if cls.name in InstallableMeta.name_to_installable:
                raise SyntaxError(f"Installable {repr(cls)} contains a non-unique name {repr(cls.name)}.")
            else:
                InstallableMeta.name_to_installable[cls.name] = cls
        cls.label = cls.label.strip() if cls.label else cls.label
        cls.label = None if not cls.label else cls.label
        cls.authors = [a.strip() for a in cls.authors] if cls.authors else cls.authors
        cls.authors = [] if cls.authors is None else cls.authors
        cls.tags = {TAG_ALIASES.get(t.lower().strip(), t.lower().strip()) for t in cls.tags}
        for t in cls.tags:
            InstallableMeta.tag_to_installable[t].append(cls)

        if not all(s in cls.valid_tested_on_strings for s in cls.tested_on):
            raise SyntaxError(f"Invalid definition of {cls}: "
                              f"tested_on={repr(cls.tested_on)} contains invalid elements "
                              f"not in {repr(cls.valid_tested_on_strings)}.")

        if cls.extra_requirements_message is None and "privative" in cls.tags:
            cls.extra_requirements_message = textwrap.dedent("""
            Neither source code nor binaries of this plugin can be distributed by enb. 
            It will be essentially useless unless you can provide the appropriate binaries.
            Typically, you will need to copy them directly into the plugin's installation folder.
            """).strip()
            try:
                cls.extra_requirements_message += (
                    "\nYou may want to visit " +
                    ", ".join(url for url in cls.contrib_reference_urls) +
                    " for additional information and/or the needed binaries.")
            except AttributeError:
                pass


class Installable(metaclass=InstallableMeta):
    """Common interface to all Installable types, e.g., Plugins and Templates.
    """
    # Human friendly, expectedly unique name for the Installable
    name = None
    # Human-friendly short phrase describing the Installable.
    label = None
    # Authors of the enb Installable - by default it's the main enb maintainer.
    # Subclasses may update this as necessary.
    authors = ["Miguel Hernández-Cabronero"]
    # List of string to provide soft categorization
    tags = {}

    # Information about external ("contrib") software used by the Installable
    # Author(s) of the external software
    contrib_authors = []
    # Reference URL(s) of the external software used by the Installable
    contrib_reference_urls = []
    # List of (url, name) tuples with contents needed for retrieving and building the external software.
    # Each url must be a valid downloadable link, and name is the name set to the downloaded file
    # inside the installation dir.
    contrib_download_url_name = []

    # List of pip-installable python module names required by this Installable.
    # Subclasses must overwrite this member as necessary.
    # Can be empty if needed.
    # Modules required by enb need not be added.
    required_pip_modules = []

    # Message shown to users when installing the Installable. It can inform about any additional
    # external software needed for this Installable to work. Typically, Installables inform about
    # apt/pacman/... requirements for the Installables to work.
    # In general, if extra_requirements_message is not None, the installation process cannot be assumed
    # to be completed automatically without user intervention.
    #
    # NOTE: the equivalent to build-essential and cmake are expected by most make-based Installables,
    # e.g., PluginMake subclasses.
    extra_requirements_message = None

    # Indicates on what platforms this Installable is known to work.
    # Can contain zero, one, or more among "linux", "darwin", "windows".
    tested_on = set()

    @classmethod
    def unsatisfied_pip_modules(cls) -> list[str]:
        """Return the sublist of `cls.required_pip_modules` that is not installed in the current environment, or
        whose installed version does not satisfy the requirement. No network is used."""
        unsatisfied = []
        for module in cls.required_pip_modules:
            try:
                import packaging.requirements
                requirement = packaging.requirements.Requirement(module)
                name, specifier = requirement.name, requirement.specifier
            except Exception:
                name, specifier = module, None
            try:
                version = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                unsatisfied.append(module)
                continue
            if specifier is not None and version not in specifier:
                unsatisfied.append(module)
        return unsatisfied

    @classmethod
    def install_required_pip_modules(cls, only_unsatisfied: bool = False) -> None:
        """Pip-install (and upgrade, so that the dependencies are up to date) `cls.required_pip_modules` into
        the current (bare-metal) environment, and keep the project's `dependencies.txt` (and, if present, the
        container definition's dependencies.txt) in sync with them too, so a containerized `enb run`
        installs them as well. Called by `install()`; subclasses that
        override `install()` without calling `super().install()` (e.g. `Template`) must call this
        themselves if they declare `required_pip_modules`. Does nothing if the list is empty.

        :param only_unsatisfied: if True, pip is only called for the modules that are not installed or
          whose version does not satisfy the requirement (so nothing is downloaded when everything is fine).
        :raises PipInstallError: if pip fails.
        """
        modules = cls.unsatisfied_pip_modules() if only_unsatisfied else list(cls.required_pip_modules)
        if not modules:
            return
        # Quoted: the command goes through a shell, where `jinja2>=3.1.2` would be a redirection to a file named `=3.1.2`
        invocation = f"{_platform.quote(sys.executable)} -m pip install --upgrade " \
                     f"{' '.join(_platform.quote(m) for m in modules)}"
        print(f"Installing pip dependencies of {cls.name} with {repr(invocation)}...")
        status, output = subprocess.getstatusoutput(invocation)
        if status != 0:
            raise PipInstallError(f"Error installing {cls.name} dependencies ({modules}). "
                                  f"Status = {status} != 0.\nInput=[{invocation}].\nOutput=[{output}]\n"
                                  f"{PipInstallError.hint}")

        # (imported as `enb_project`, not `enb._cli.project`: binding the bare name `enb` here would
        # shadow the module-level `enb` import for the rest of this function.)
        from enb._cli import project as enb_project
        added = enb_project.add_project_pip_modules(cls.required_pip_modules, cls.name)
        if added:
            print(f"Added to dependencies.txt (so a containerized `enb run` installs "
                  f"them too): {', '.join(added)}")

    @staticmethod
    def _file_sha256(path: str) -> str:
        """SHA-256 hex digest of a file."""
        hasher = hashlib.sha256()
        with open(path, "rb") as file:
            for block in iter(lambda: file.read(1 << 20), b""):
                hasher.update(block)
        return hasher.hexdigest()

    @staticmethod
    def _expected_contrib_sha256(url: str, name: str) -> str | None:
        """The SHA-256 that `enb/config/contrib_sha256.csv` lists for the file of a download URL (looked up by the
        name in the URL, then by the cache name), or None if it is not listed."""
        csv_path = os.path.join(enb.enb_installation_dir, "config", "contrib_sha256.csv")
        try:
            table = pd.read_csv(csv_path)
        except OSError:
            return None
        url_name = os.path.basename(urllib.parse.urlparse(url).path)
        for candidate in (url_name, name):
            matches = table[table["file"] == candidate]["sha256"].values
            if len(matches):
                return str(matches[0])
        return None

    @classmethod
    def install(cls, installation_dir: str, overwrite_destination: bool = False) -> None:
        """Install this Installable into `installation_dir`. By default, copy all contents
        of the Installable source dir and install the declared pip requirements.

        :param installation_dir: path where the installable is to be copied and, when necessary, built.
        :param overwrite_destination: if True, if the destination exists prior to this call,
            it is removed before installation.
        """
        installation_dir = os.path.abspath(installation_dir)

        enb.logger.message(f"Installing {repr(cls.name)} into {repr(installation_dir)}...")

        # Warn about any manual requirements reported by the Installable
        cls.warn_extra_requirements()

        # Create output dir if needed and copy Installable contents
        if overwrite_destination and os.path.exists(installation_dir):
            try:
                shutil.rmtree(installation_dir)
            except NotADirectoryError:
                os.remove(installation_dir)
        installation_dir_existed = os.path.exists(installation_dir)
        if not installation_dir_existed:
            os.makedirs(os.path.dirname(installation_dir), exist_ok=True)

        try:
            shutil.copytree(os.path.dirname(os.path.abspath(inspect.getfile(cls))), installation_dir)

            cls.install_required_pip_modules()

            # Download any needed external packages before the build
            cache_dir = os.path.join(enb.user_config_dir, "cache")
            os.makedirs(cache_dir, exist_ok=True)
            for url, name in cls.contrib_download_url_name:
                output_path = os.path.join(installation_dir, name)
                cached_path = os.path.join(cache_dir, name)
                expected_sha256 = cls._expected_contrib_sha256(url, name)

                def cached_is_valid() -> bool:
                    """A cached file is used only if it is there and, when its hash is known, it matches."""
                    if not os.path.isfile(cached_path):
                        return False
                    return expected_sha256 is None or cls._file_sha256(cached_path) == expected_sha256

                if enb.config.options.force or not cached_is_valid():
                    enb.logger.message(f"Downloading {url} into cache...")
                    response = requests.get(url, allow_redirects=True, timeout=120)
                    response.raise_for_status()
                    with open(cached_path, "wb") as output_file:
                        output_file.write(response.content)
                    if not cached_is_valid():
                        os.remove(cached_path)
                        raise ValueError(
                            f"The file downloaded from {url} does not have the expected SHA-256 ({expected_sha256}); "
                            f"it was discarded. Check that the URL points to the raw file of the right branch.")
                enb.logger.message(f"Copying {cached_path} into {output_path}"
                                   f"{' (run with -f to force download)' if enb.config.options.force else ''}")
                shutil.copyfile(cached_path, output_path)

            # Custom building of the Installable
            print(f"Building plugin {repr(cls.name)} into {repr(installation_dir)}...")
            cls.build(installation_dir=installation_dir)
            cls.report_successful_installation(installation_dir=installation_dir)
        except Exception as ex:
            enb.logger.error(f"{ex}")
            if not installation_dir_existed:
                copy_dir = os.path.abspath(os.path.join(
                    enb.config.options.base_tmp_dir, os.path.basename(installation_dir)))
                shutil.rmtree(copy_dir, ignore_errors=True)
                shutil.copytree(installation_dir, copy_dir)
                enb.logger.warn(f"Removing incomplete installation dir {repr(installation_dir)}.\n"
                                 f"A copy has been made into {repr(copy_dir)} in case you want "
                                 f"to attempt manual building of the plugin.\n"
                                 f"You would then need to copy that folder into "
                                f"{repr(installation_dir)} to complete the installation.")
                shutil.rmtree(installation_dir, ignore_errors=True)
            else:
                enb.logger.warn(f"The destination dir {repr(installation_dir)} already existed, "
                                "so the incomplete installation files have to be manually removed "
                                "if needed.")

    @classmethod
    def build(cls, installation_dir: str) -> None:
        """Method called after the main installation body, that allows further building customization
        by Installable subclasses. By default, nothing is done.

        Note that the installation dir is created before calling build.
        """
        pass

    @classmethod
    def report_successful_installation(cls, installation_dir: str) -> None:
        print(
            f"Successfully installed {repr(cls.name)} into {repr(os.path.abspath(installation_dir))}.")

    @classmethod
    def warn_extra_requirements(cls) -> None:
        if cls.extra_requirements_message:
            enb.logger.warn("This plugin contains the following message regarding additional requirements:\n")
            enb.logger.warn("\n".join(
                textwrap.indent(l, " " * 4)
                for line in textwrap.dedent(cls.extra_requirements_message).strip().splitlines()
                for l in textwrap.wrap(line, shutil.get_terminal_size()[0] - 10)))
            enb.logger.warn("")

    @classmethod
    def repr(cls) -> str:
        """Get a terse representation of this Installable.
        """
        return f"{cls.__name__}(" + \
               ", ".join(f"{k}={v}" for k, v in sorted(cls.__dict__.items())
                         if not k.startswith("_")
                         and not callable(v)
                         and not inspect.ismethoddescriptor(v)) + \
               ")"

    @classmethod
    def get_help(cls) -> str:
        """Return help about this Installable.
        By default, the docstring of the selected class is returned.
        """
        return textwrap.dedent(cls.__doc__)

    @classmethod
    def print_info(cls) -> None:
        """Print information about this installable.
        """
        indentation_string = " " * (7 + len(" :: "))
        if cls.authors:
            print(textwrap.indent
                  (f"* Plugin author{'s' if len(cls.authors) != 1 else ''}:",
                   indentation_string))
            for author in cls.authors:
                print(textwrap.indent(f"  - {author}", indentation_string))
        if cls.contrib_authors:
            print(textwrap.indent(
                f"* External software author{'s' if len(cls.contrib_authors) != 1 else ''}:",
                indentation_string))
            for author in cls.contrib_authors:
                print(textwrap.indent(f"  - {author}", indentation_string))
        if cls.contrib_reference_urls:
            print(textwrap.indent(
                f"* Reference URL{'s' if len(cls.contrib_reference_urls) != 1 else ''}:",
                indentation_string))
            for url in cls.contrib_reference_urls:
                print(textwrap.indent(f"  - {url}", indentation_string))
        if cls.contrib_download_url_name:
            print(textwrap.indent(
                f"* External software URL{'s' if len(cls.contrib_download_url_name) != 1 else ''}:",
                indentation_string))
            for url, name in cls.contrib_download_url_name:
                print(textwrap.indent(f"  - {url}", indentation_string))
                print(textwrap.indent(f"     -> <installation_dir>/{name}", indentation_string))
        if cls.required_pip_modules:
            print(textwrap.indent(f"* Automatically installed pip "
                                  f"{'libraries' if len(cls.required_pip_modules) > 1 else 'library'}:",
                                  indentation_string))
            for name in cls.required_pip_modules:
                print(textwrap.indent(f"  - {name}", indentation_string))
        if cls.extra_requirements_message:
            print(textwrap.indent(f"* WARNING: some requirements might need to be manually satisfied:",
                                  indentation_string))
            print(textwrap.indent(cls.extra_requirements_message.strip(),
                                  indentation_string + "    "))
        if cls.tags:
            print(textwrap.indent(f"* Tag{'s' if len(cls.tags) != 1 else ''}: "
                                  f"{', '.join(repr(t) for t in cls.tags)}",
                                  indentation_string))
        if cls.tested_on:
            print(textwrap.indent(f"* Tested on: {', '.join(sorted(cls.tested_on))}",
                                  indentation_string))
        print()


def install(name: str, target_dir: str | None = None, overwrite: bool = False, automatic_import: bool = True,
            update_dependencies: bool = True) -> None:
    """Install an Installable by name into target_dir. It can be called from a script, e.g., from a stage
    dedicated to installing what the following stages need (so a failure to install stays in that stage).

    :param name: name of the installable (e.g., plugin) to be installed. Run `enb install --list` in the CLI
      to get a list of all available installables.
    :param target_dir: If `target_dir` is None, it is set to `plugins/<plugin_name>` by default.
    :param overwrite: If overwrite is False and target_dir already exists, the installable is not copied again.
    :param automatic_import: If True, the installable is imported as a module.
    :param update_dependencies: if True (default), the pip dependencies of the installable are installed
      or upgraded when it is installed now. If the installable was already present, only the dependencies that
      are missing, or whose version is not the required one, are installed (nothing is downloaded otherwise).
    :raises PipInstallError: if pip fails to install the dependencies.
    """
    target_dir = os.path.join("plugins", name) if target_dir is None else target_dir
    installable = get_installable_by_name(name=name)
    if overwrite or not os.path.exists(target_dir):
        installable.install(installation_dir=target_dir, overwrite_destination=False)
    elif update_dependencies:
        installable.install_required_pip_modules(only_unsatisfied=True)
    if automatic_import:
        importlib.import_module(".".join(target_dir.split(os.sep)))


def import_all_installables() -> None:
    """Import all public enb Installables.

    These are recognized by containing a __plugin__.py file in
    them and an installable definition.
    """

    for plugin_path in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "**",
                                              Installable.installable_file_name),
                                 recursive=True):
        # Compute the module import name
        plugin_path = os.path.abspath(plugin_path)
        module_name = "enb.plugins"
        module_name += ".".join(plugin_path.replace(os.path.dirname(os.path.abspath(__file__)), "").split(
            os.sep)).replace(f".{Installable.installable_file_name}", f".{Installable.installable_file_name[:-3]}")

        # Importing of the __plugin__.py (installable_file_name) module
        # will fail if there is an __init__.py present which attempts to import
        # any of the external dependencies. Therefore, a more lenient version of import is used for importing the module
        original_import = builtins.__import__

        def tolerant_import(*args, **kwargs):
            try:
                return original_import(*args, **kwargs)
            except ImportError:
                # A plugin whose dependencies are missing is still listed: this is not worth a message
                return None

        try:
            builtins.__import__ = tolerant_import
            importlib.import_module(module_name)
        except Exception as ex:  # pylint: disable=broad-except
            # One plugin that cannot be imported (e.g., a dependency that is not installed) must not hide the rest
            enb.logger.verbose(f"Plugin module {module_name} could not be imported and is not listed: "
                               f"{type(ex).__name__}: {ex}")
        finally:
            builtins.__import__ = original_import


def list_all_installables(base_class: type[Installable] = Installable,
                          ignored_classes: Iterable[type] = []) -> list[type[Installable]]:
    """Get a list of all known enb installables, sorted by name.

    :param base_class: base class used for search, e.g. Installable to search for all defined installables.
    :param ignored_classes: classes to be excluded from the returned list. In addition to these, any
      installable with name set to None is also excluded
    """
    import_all_installables()
    return sorted([cls for cls in enb._misc.get_all_subclasses(base_class)
                   if cls not in ignored_classes
                   and cls.name is not None],
                  key=lambda c: c.name.lower())


def get_installable_by_name(name: str) -> type[Installable]:
    """Search among all defined installables for one with exactly the name provided.
    :param name: name of the installable
    :raises KeyError: if name cannot be found
    """
    for installable in list_all_installables():
        if installable.name == name:
            return installable
    raise KeyError(f"Cannot find installable {repr(name)}")


# Lean description of the intention of each tag.
tag_to_description = collections.OrderedDict()
tag_to_description["documentation"] = "Documentation examples referenced in the user manual"
tag_to_description["compression"] = "Data and image compression: codecs and tools"
tag_to_description["native"] = "C, C++ and Rust code (compiled libraries and their Python bindings) used by experiments"
tag_to_description["template"] = "Templates and projects formatted into the installation dir, including configuration files"
tag_to_description["test"] = "Plugins for testing purposes"
tag_to_description["privative"] = "Plugins requiring additional privative software"
