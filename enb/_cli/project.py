#!/usr/bin/env python3
"""Implementation of the `enb run` command.

`enb run [stage]` runs the stage scripts `s<x.y>_*.py` (or `stage<x.y>_*.py`) of the project, ordered by the number x.y
(as a float), inside the container defined in `run/`. The container installs the enb version that
created it, and the pinned versions of its dependencies, so that results are reproducible.
The container definition (Containerfile, dependencies.txt and, if enb is installed from source, enb_src) is not
part of the project: it is stored in the user configuration dir (see :func:`project_run_dir`). The enb source is
not copied for each project: `enb_src` is a symbolic link to one copy per version of the source, shared by all
the projects (`<user config dir>/src/<hash>/`, see :func:`shared_source_dir`). The first time,
`enb run` creates it and tells the user to list the Python packages the stage scripts need in the project's
`dependencies.txt`; `enb clean` removes it together with the image.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/05"

from typing import TYPE_CHECKING
import ast
import atexit
import hashlib
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import enb
import enb.parallel._cluster
import enb.tables._ram_cache
from enb._cli import _runbox
from enb._console import hosted
from enb._console.plan import REPORTS_FOLLOW_VARIABLE, plan_variables, stage_label, stage_title, timing_variables

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence
    from typing import Any

RUN_DIR_NAME = "run"
#: Folder of the user configuration dir (see enb.user_config_dir) where the container definitions are stored
RUN_ROOT_NAME = "run"
CONTAINER_FILE_NAME = "Containerfile"
DEPENDENCIES_FILE_NAME = "dependencies.txt"
ENB_SOURCE_DIR_NAME = "enb_src"
FIRST_RUN_MESSAGE = (
    "\nenb run: no container definition found, so a default one was created in {run} ({cont}, {deps}).\n"
    "  >> If your stage scripts import packages other than enb's own dependencies, add them to the file\n"
    "  >> {deps} in the project dir (one pip requirement per line, e.g. `tifffile==2026.10.15`).\n"
    "  >> The container is rebuilt when that file or the Containerfile change; `enb clean` removes it.\n")
#: A stage script name: `s<x.y>_<name>.py` or `stage<x.y>_<name>.py` (a project uses one of the two, not both)
class StageNumber(tuple):
    """The number x.y of a stage: the pair of whole numbers (x, y), so that `s4.10` comes after `s4.9` (it is not the
    decimal 4.1). Without a ".y" part, y is 0. Formatting gives back "x" or "x.y"."""

    def __new__(cls, major: int, minor: int = 0):
        return super().__new__(cls, (int(major), int(minor)))

    @classmethod
    def parse(cls, text: str) -> "StageNumber":
        """Return the number written as `x` or `x.y`."""
        major, _, minor = text.partition(".")
        return cls(int(major), int(minor or 0))

    @property
    def major(self) -> int:
        return self[0]

    @property
    def minor(self) -> int:
        return self[1]

    def __str__(self):
        return f"{self[0]}.{self[1]}" if self[1] else str(self[0])

    def __format__(self, spec):
        return format(str(self), "" if spec == "g" else spec)

    def __repr__(self):
        return f"StageNumber({str(self)!r})"


STAGE_RE = re.compile(r"^(s|stage)(\d+(?:\.\d+)?)_.+\.py$")
#: A stage selector: an optional leading "s", a number, and an optional "-number" for a range, e.g. "0", "s0",
#: "1.5", "0-2", "s0-2". A bare integer endpoint selects/extends to its whole stage group (e.g. "0" is every
#: s0*, including both s0_foo.py and s0.5_bar.py); a decimal endpoint is an exact boundary.
STAGE_SELECTOR_RE = re.compile(r"^(?:stage|s)?(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?$")

#: Folder of the container definition of the project where `enb run` keeps what the nodes learn of the RAM of the rows
RAM_MODEL_DIR_NAME = "ram_model"


#: Where the stages tell what they produced (plots, tables), for the reports that `enb run` builds at its end: the folder in the
#: project (hidden) and how the container sees it
MANIFESTS_FOLDER = os.path.join(".enb", "manifests")
MANIFESTS_IN_CONTAINER = "/work/.enb/manifests"


def project_run_dir(project_dir: str) -> str:
    """Return the folder with the container definition of the project, outside of it: <enb.user_config_dir>/run/
    followed by the absolute path of the project with each path separator replaced by '-', e.g.,
    ~/.config/enb/run/-home-user-my-project (the folder is not created here)."""
    key = os.path.abspath(project_dir).replace(os.sep, "-")
    return os.path.join(enb.user_config_dir, RUN_ROOT_NAME, key)


def _write_if_missing(path: str, content: str | bytes, executable: bool = False) -> bool:
    """Write content (str or bytes) unless path exists. Return True if it was written."""
    if os.path.exists(path):
        enb.logger.debug(f"Keeping existing {path}")
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb" if isinstance(content, bytes) else "w", encoding="utf-8") as output_file:
        output_file.write(content)
    if executable:
        os.chmod(path, 0o755)
    enb.logger.debug(f"Created {path}")
    return True


# ----------------------------------------------------------------------------------- container files

def _enb_install_info() -> dict[str, Any]:
    """Describe how the running enb was installed. Return a dict with key "mode":
    - "pypi": installed from a package index; "requirement" is the version pin.
    - "vcs": installed from a VCS URL; "requirement" is the pip argument.
    - "source": editable or local install (or running from a source tree); "source_root" is the
      source directory and "editable" tells whether it is installed with -e.
    """
    version = enb.config.ini.get_key("enb", "version")
    package_root = os.path.dirname(os.path.dirname(os.path.abspath(enb.__file__)))
    try:
        dist = importlib.metadata.distribution("enb")
        direct_url = json.loads(dist.read_text("direct_url.json") or "null")
    except importlib.metadata.PackageNotFoundError:
        dist, direct_url = None, None
    # Running from a source tree (e.g. with PYTHONPATH) that is not the installed one: the container gets the tree that runs
    if os.path.isfile(os.path.join(package_root, "setup.py")) \
            and not (direct_url and "dir_info" in direct_url and os.path.realpath(urllib.request.url2pathname(
                urllib.parse.urlparse(direct_url["url"]).path)) == os.path.realpath(package_root)):
        return dict(mode="source", source_root=package_root, editable=True)
    if dist is not None and direct_url is None:
        return dict(mode="pypi", requirement=f"enb=={dist.version}")
    if direct_url and "vcs_info" in direct_url:
        vcs = direct_url["vcs_info"]
        return dict(mode="vcs", requirement=f"{vcs['vcs']}+{direct_url['url']}@{vcs['commit_id']}")
    if direct_url and not direct_url.get("dir_info", {}).get("editable", False) \
            and "dir_info" not in direct_url:
        # An archive: treat like a source tree if it is local, otherwise let pip fetch it again
        return dict(mode="vcs", requirement=direct_url["url"])
    if direct_url and "dir_info" in direct_url:
        path = urllib.request.url2pathname(urllib.parse.urlparse(direct_url["url"]).path)
        return dict(mode="source", source_root=path, editable=direct_url["dir_info"].get("editable", False))
    if os.path.isfile(os.path.join(package_root, "setup.py")):
        return dict(mode="source", source_root=package_root, editable=True)
    return dict(mode="pypi", requirement=f"enb=={version}")


def _requirements_from_setup(source_root: str) -> list[str]:
    """Return the install_requires list of the setup.py of source_root."""
    with open(os.path.join(source_root, "setup.py"), encoding="utf-8") as setup_file:
        text = setup_file.read()
    match = re.search(r"install_requires\s*=\s*(\[.*?\])", text, re.S)
    return ast.literal_eval(match.group(1)) if match else []


def pinned_dependencies(requirements: Iterable[str]) -> list[str]:
    """Return the sorted list of `name==version` lines for the requirement strings and, recursively,
    their dependencies, with the versions installed in the running environment. Requirements that
    are not installed are listed without a pin, and a comment line says so."""
    from packaging.requirements import Requirement  # pylint: disable=import-outside-toplevel
    from packaging.utils import canonicalize_name  # pylint: disable=import-outside-toplevel
    pinned, unpinned, pending = {}, set(), [Requirement(r) for r in requirements]
    while pending:
        requirement = pending.pop()
        if requirement.marker is not None and not requirement.marker.evaluate({"extra": ""}):
            continue
        name = canonicalize_name(requirement.name)
        if name in pinned or name in unpinned:
            continue
        try:
            dist = importlib.metadata.distribution(requirement.name)
        except importlib.metadata.PackageNotFoundError:
            unpinned.add(name)
            continue
        pinned[name] = dist.version
        pending.extend(Requirement(r) for r in (dist.requires or []))
    lines = [f"{name}=={version}" for name, version in sorted(pinned.items()) if name != "enb"]
    if unpinned:
        lines += [f"# NOT INSTALLED when this file was created, not pinned:"] + sorted(unpinned)
    return lines


def merge_dependencies(enb_lines: Iterable[str], project_text: str) -> list[str]:
    """Return the lines of run/dependencies.txt: the pinned dependencies of enb, with those that the project
    file also lists removed (the project's version wins, so pip never sees two conflicting pins), followed
    by the lines of the project's own dependencies.txt. Lines that are not plain requirements (-r, -e, URLs...)
    are kept as they are. A requirement of enb itself in the project file is dropped: enb is installed from
    the copy that created the container."""
    from packaging.requirements import InvalidRequirement, Requirement  # pylint: disable=import-outside-toplevel
    from packaging.utils import canonicalize_name  # pylint: disable=import-outside-toplevel
    project_lines, project_names = [], set()
    for line in project_text.splitlines():
        stripped = line.split(" #")[0].strip()
        if not stripped or stripped.startswith("#"):
            project_lines.append(line)
            continue
        try:
            name = canonicalize_name(Requirement(stripped).name)
        except InvalidRequirement:
            project_lines.append(line)
            continue
        if name == "enb":
            project_lines.append(f"# (ignored, enb is installed separately) {line}")
            continue
        project_names.add(name)
        project_lines.append(line)
    kept = [l for l in enb_lines
            if l.startswith("#") or l.split("==")[0].strip() not in project_names]
    return kept + [""] + project_lines


def _copy_enb_source(source_root: str, destination: str) -> None:
    """Copy the files needed to install enb from source_root into destination."""
    shutil.rmtree(destination, ignore_errors=True)
    os.makedirs(destination)
    for name in ENB_SOURCE_TOP_FILES:
        if os.path.isfile(os.path.join(source_root, name)):
            shutil.copy2(os.path.join(source_root, name), destination)
    # A dangling symbolic link (e.g., a plugin binary linked to a path that no longer exists) is not copied: it would
    # make the copy, and so `enb run`, fail for every project, and there is nothing to install from it
    shutil.copytree(os.path.join(source_root, "enb"), os.path.join(destination, "enb"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"), ignore_dangling_symlinks=True)


PROJECT_DEPENDENCIES_HASH_NAME = ".project_dependencies.sha256"
ENB_SOURCE_MARKER_NAME = ".enb_source.marker"
ENB_SOURCE_TOP_FILES = ("setup.py", "pyproject.toml", "README.md", "LICENSE.txt")

#: Folder of the user configuration dir with the copies of the enb source shared by all the projects
SHARED_SOURCES_NAME = "src"
#: A shared copy that no project links to is deleted only if it is older than this (seconds): a concurrent `enb run`
#: may have created it and not linked it yet
SHARED_SOURCE_GRACE_SECONDS = 3600


def _enb_source_files(source_root: str) -> list[str]:
    """Return the sorted relative paths of the files that _copy_enb_source copies from source_root."""
    paths = [name for name in ENB_SOURCE_TOP_FILES if os.path.isfile(os.path.join(source_root, name))]
    for directory, dirnames, filenames in os.walk(os.path.join(source_root, "enb")):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        paths += [os.path.relpath(os.path.join(directory, name), source_root)
                  for name in filenames if not name.endswith(".pyc")]
    return sorted(paths)


def _enb_source_fingerprints(source_root: str) -> tuple[str, str]:
    """Return (fast, content) hashes of the files that _copy_enb_source copies: `fast` from their names, sizes and
    modification times, `content` from their contents."""
    fast, content = hashlib.sha256(), hashlib.sha256()
    for relative in _enb_source_files(source_root):
        path = os.path.join(source_root, relative)
        try:
            status = os.stat(path)
            digest = _file_sha256(path)
        except OSError:
            continue
        fast.update(f"{relative}\0{status.st_size}\0{status.st_mtime_ns}\n".encode())
        content.update(f"{relative}\0{digest}\n".encode())
    return fast.hexdigest(), content.hexdigest()


def shared_source_dir(content_hash: str) -> str:
    """Return the folder (not created here) of the shared copy of the enb source whose content fingerprint (see
    :func:`_enb_source_fingerprints`) starts with the 16 hexadecimal digits of content_hash."""
    return os.path.join(enb.user_config_dir, SHARED_SOURCES_NAME, content_hash[:16])


def _ensure_shared_source(source_root: str, content_hash: str) -> str:
    """Return the shared copy of the enb source in source_root, making it if it does not exist. The copy is made in
    a temporary folder and renamed, so that a concurrent `enb run` never sees it half made."""
    shared = shared_source_dir(content_hash)
    if not os.path.isdir(shared):
        os.makedirs(os.path.dirname(shared), exist_ok=True)
        temporary = f"{shared}.tmp-{os.getpid()}"
        _copy_enb_source(source_root, temporary)
        try:
            os.rename(temporary, shared)
        except OSError:
            # Another process made it first
            shutil.rmtree(temporary, ignore_errors=True)
            if not os.path.isdir(shared):
                raise
    try:
        os.utime(shared)  # in use now: see prune_shared_sources
    except OSError:
        pass
    return shared


def _link_enb_source(run_dir: str, shared: str) -> None:
    """Make run_dir/enb_src a symbolic link to the shared copy, replacing what it was (a link to another copy, or
    the folder with its own copy that older versions of enb made)."""
    link = os.path.join(run_dir, ENB_SOURCE_DIR_NAME)
    if os.path.isdir(link) and not os.path.islink(link):
        shutil.rmtree(link)
    temporary = link + ".new"
    if os.path.lexists(temporary):
        os.remove(temporary)
    try:
        os.symlink(shared, temporary)
    except OSError:  # Windows only lets administrators (or with developer mode) make links: a copy of its own
        shutil.rmtree(link, ignore_errors=True)
        shutil.copytree(shared, link)
        return
    os.replace(temporary, link)


def prune_shared_sources() -> list[str]:
    """Delete the shared copies of the enb source that no container definition links to (run/*/enb_src) and that were
    not touched in the last hour. Return the deleted folders."""
    root = os.path.join(enb.user_config_dir, SHARED_SOURCES_NAME)
    try:
        names = os.listdir(root)
    except OSError:
        return []
    used = set()
    run_root = os.path.join(enb.user_config_dir, RUN_ROOT_NAME)
    try:
        run_names = os.listdir(run_root)
    except OSError:
        run_names = []
    for name in run_names:
        link = os.path.join(run_root, name, ENB_SOURCE_DIR_NAME)
        if os.path.islink(link):
            used.add(os.path.realpath(link))
    removed = []
    for name in sorted(names):
        path = os.path.join(root, name)
        if not os.path.isdir(path) or os.path.realpath(path) in used:
            continue
        try:
            if time.time() - os.stat(path).st_mtime < SHARED_SOURCE_GRACE_SECONDS:
                continue
        except OSError:
            continue
        shutil.rmtree(path, ignore_errors=True)
        removed.append(path)
    return removed


def _write_enb_source_marker(run_dir: str, fingerprints: tuple[str, str]) -> None:
    with open(os.path.join(run_dir, ENB_SOURCE_MARKER_NAME), "w", encoding="utf-8") as marker:
        marker.write("\n".join(fingerprints) + "\n")


def refresh_enb_source(project_dir: str, notes: list[str] | None = None) -> bool:
    """If enb runs from a source tree (an editable or local install) and the container definition of the project
    already has a copy of it (run/enb_src, a link to the copy shared by the projects with that version of the
    source), make a new shared copy and link to it when the source changed since the link was made, so that the
    image is rebuilt with the enb that is being run, not the one of the first `enb run`. Only a change in the
    contents of the files counts (a new modification time alone does not). A run/enb_src that is a folder with its
    own copy (made by older versions of enb) becomes a link too, changed or not, to free its disk space. Return
    True if the copy was replaced."""
    run_dir = project_run_dir(project_dir)
    info = _enb_install_info()
    destination = os.path.join(run_dir, ENB_SOURCE_DIR_NAME)
    if info["mode"] != "source" or not os.path.lexists(destination):
        return False
    source_root = info["source_root"]
    try:
        with open(os.path.join(run_dir, ENB_SOURCE_MARKER_NAME), encoding="utf-8") as marker:
            stored = tuple(marker.read().split())
    except OSError:
        stored = ()
    fingerprints = _enb_source_fingerprints(source_root)
    not_linked = not os.path.islink(destination) or not os.path.isdir(destination)  # own folder, or link to a deleted copy
    if fingerprints == stored and not not_linked:
        return False
    changed = len(stored) != 2 or fingerprints[1] != stored[1]
    if changed:
        text = f"the enb source in {source_root} changed, updating the copy in {destination}"
        if notes is None:
            enb.logger.verbose(f"enb run: {text}")
        else:
            notes.append(text)  # the box of `enb run` shows it
    if changed or not_linked:
        _link_enb_source(run_dir, _ensure_shared_source(source_root, fingerprints[1]))
    _write_enb_source_marker(run_dir, fingerprints)
    if changed or not_linked:
        prune_shared_sources()
    return changed


def _file_sha256(path: str) -> str:
    with open(path, "rb") as input_file:
        return hashlib.sha256(input_file.read()).hexdigest()


def _enb_requirements(info: Mapping[str, Any]) -> list[str]:
    if info["mode"] == "source":
        return _requirements_from_setup(info["source_root"])
    dist_requires = importlib.metadata.distribution("enb").requires \
        if info["mode"] in ("pypi", "vcs") and _dist_installed() else None
    return [r for r in (dist_requires or []) if "extra ==" not in r]


def _dependencies_file_text(target_dir: str, requirements: Iterable[str]) -> str:
    """Return the text of run/dependencies.txt: the pinned requirements of enb followed by the contents of
    the project's dependencies.txt, if there is one."""
    project_dependencies = os.path.join(os.path.abspath(target_dir), DEPENDENCIES_FILE_NAME)
    dependency_lines = pinned_dependencies(requirements)
    header = ("# Pinned pip dependencies of enb (versions installed when this file was created).\n"
              "# ADD THE PYTHON PACKAGES REQUIRED BY YOUR STAGE SCRIPTS BELOW (one pip requirement per line,\n"
              "# pinned, e.g. tifffile==2026.10.15). The container installs them before enb.\n")
    if os.path.isfile(project_dependencies):
        with open(project_dependencies, encoding="utf-8") as project_file:
            dependency_lines = merge_dependencies(dependency_lines, project_file.read())
        header = ("# Pinned pip dependencies of enb (versions installed when this file was created), followed by\n"
                  f"# the contents of the project's {DEPENDENCIES_FILE_NAME}. `enb run` writes this file again\n"
                  f"# (keeping the old one as {DEPENDENCIES_FILE_NAME}.bak) whenever that file changes:\n"
                  "# edit the project's file, not this one.\n")
    return header + "\n".join(dependency_lines) + "\n"


def _write_project_dependencies_hash(target_dir: str) -> None:
    """Record the hash of the project's dependencies.txt used to write run/dependencies.txt."""
    project_dependencies = os.path.join(os.path.abspath(target_dir), DEPENDENCIES_FILE_NAME)
    hash_path = os.path.join(project_run_dir(target_dir), PROJECT_DEPENDENCIES_HASH_NAME)
    if os.path.isfile(project_dependencies):
        with open(hash_path, "w", encoding="utf-8") as hash_file:
            hash_file.write(_file_sha256(project_dependencies) + "\n")
    elif os.path.exists(hash_path):
        os.remove(hash_path)


def sync_project_dependencies(target_dir: str = ".") -> bool:
    """If the project's dependencies.txt is new or changed since run/dependencies.txt was written, write
    run/dependencies.txt again from it (the old one is kept as dependencies.txt.bak). Return True if rewritten."""
    target_dir = os.path.abspath(target_dir)
    run_dir = project_run_dir(target_dir)
    project_dependencies = os.path.join(target_dir, DEPENDENCIES_FILE_NAME)
    run_dependencies = os.path.join(run_dir, DEPENDENCIES_FILE_NAME)
    if not (os.path.isfile(project_dependencies) and os.path.isfile(run_dependencies)):
        return False
    try:
        with open(os.path.join(run_dir, PROJECT_DEPENDENCIES_HASH_NAME), encoding="utf-8") as hash_file:
            stored = hash_file.read().strip()
    except OSError:
        stored = None
    if stored == _file_sha256(project_dependencies):
        return False
    requirements = _enb_requirements(_enb_install_info())
    shutil.copy2(run_dependencies, run_dependencies + ".bak")
    with open(run_dependencies, "w", encoding="utf-8") as output_file:
        output_file.write(_dependencies_file_text(target_dir, requirements))
    _write_project_dependencies_hash(target_dir)
    enb.logger.verbose(f"enb run: {DEPENDENCIES_FILE_NAME} changed, so the container definition's {DEPENDENCIES_FILE_NAME} "
                       f"was written again (the old one is {DEPENDENCIES_FILE_NAME}.bak)")
    return True


def add_project_pip_modules(modules: Iterable[str], source_name: str, project_dir: str | None = None) -> list[str]:
    """Called by `enb install` after it pip-installs a plugin's `required_pip_modules` into the
    current (bare-metal) environment. If project_dir/dependencies.txt exists (project_dir defaults to
    the current working directory, like `enb run`'s own default), append any of `modules` not already
    listed there as a plain requirement line (no version pin: this is the user-edited file), with a
    comment naming `source_name` (typically the plugin's name) as the reason it was added. If
    the container definition of the project (see :func:`project_run_dir`) also already exists (the project has a container definition), it
    is refreshed from the just-updated project file so the next `enb run` installs the new modules in
    the container too (:func:`sync_project_dependencies`). Nothing is created: a project with no
    dependencies.txt yet (so not using `enb run`) is left untouched. Return the list of modules
    actually added (empty if there was no dependencies.txt, or everything was already listed)."""
    project_dir = os.path.abspath(project_dir or os.getcwd())
    project_dependencies = os.path.join(project_dir, DEPENDENCIES_FILE_NAME)
    if not os.path.isfile(project_dependencies):
        return []
    with open(project_dependencies, encoding="utf-8") as dependencies_file:
        text = dependencies_file.read()
    existing_names = set()
    for line in text.splitlines():
        stripped = line.split(" #", 1)[0].strip()
        if stripped and not stripped.startswith("#"):
            existing_names.add(re.split(r"[=<>\[; ]", stripped, 1)[0].strip().lower())
    added = [module for module in modules if module.lower() not in existing_names]
    if added:
        with open(project_dependencies, "a", encoding="utf-8") as dependencies_file:
            if text and not text.endswith("\n"):
                dependencies_file.write("\n")
            dependencies_file.write(f"# added by `enb install {source_name}`\n")
            for module in added:
                dependencies_file.write(module + "\n")
    if os.path.isfile(os.path.join(project_run_dir(project_dir), DEPENDENCIES_FILE_NAME)):
        sync_project_dependencies(project_dir)
    return added


def create_container_definition(target_dir: str = ".") -> bool:
    """Create the Containerfile, dependencies.txt and, if enb is installed from source,
    enb_src, a link to the copy of it shared by the projects (see :func:`shared_source_dir`). Existing Containerfile
    and dependencies.txt are kept.
    Return True if the container definition was created now, False if it already existed."""
    run_dir = project_run_dir(target_dir)
    if os.path.isfile(os.path.join(run_dir, CONTAINER_FILE_NAME)):
        return False
    os.makedirs(run_dir, exist_ok=True)
    info = _enb_install_info()

    if info["mode"] == "source":
        requirements = _requirements_from_setup(info["source_root"])
        fingerprints = _enb_source_fingerprints(info["source_root"])
        shared = _ensure_shared_source(info["source_root"], fingerprints[1])
        _link_enb_source(run_dir, shared)
        _write_enb_source_marker(run_dir, fingerprints)
        install_lines = (f"COPY {ENB_SOURCE_DIR_NAME} /opt/enb_src\n"
                         f"RUN pip install --no-cache-dir --no-deps "
                         f"{'-e ' if info['editable'] else ''}/opt/enb_src\n"
                         f"RUN chmod -R a+rX /opt/enb_src\n")
        enb.logger.debug(f"Linked {os.path.join(run_dir, ENB_SOURCE_DIR_NAME)} to the copy of the enb source from "
                         f"{info['source_root']} in {shared}")
    else:
        dist_requires = importlib.metadata.distribution("enb").requires \
            if info["mode"] in ("pypi", "vcs") and _dist_installed() else None
        requirements = [r for r in (dist_requires or []) if "extra ==" not in r]
        install_lines = f"RUN pip install --no-cache-dir --no-deps '{info['requirement']}'\n"

    _write_if_missing(os.path.join(run_dir, DEPENDENCIES_FILE_NAME),
                      _dependencies_file_text(target_dir, requirements))
    _write_project_dependencies_hash(target_dir)
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    _write_if_missing(os.path.join(run_dir, CONTAINER_FILE_NAME),
                      f"# Container used by `enb run`. Edit {DEPENDENCIES_FILE_NAME} to add packages.\n"
                      f"FROM python:{python_version}-slim\n"
                      f"COPY {DEPENDENCIES_FILE_NAME} /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"RUN pip install --no-cache-dir -r /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"{install_lines}"
                      f"ENV PYTHONUNBUFFERED=1\n"
                      f"WORKDIR /work\n")
    if os.path.isfile(os.path.join(os.path.abspath(target_dir), DEPENDENCIES_FILE_NAME)):
        enb.logger.verbose(f"\nenb run: no container definition found, so one was created in {project_run_dir(target_dir)} with the pip "
              f"dependencies of enb plus those of {DEPENDENCIES_FILE_NAME} in the project dir (they are copied "
              f"again whenever that file changes).\n")
    else:
        enb.logger.verbose(FIRST_RUN_MESSAGE.format(run=project_run_dir(target_dir), deps=DEPENDENCIES_FILE_NAME,
                                                    cont=CONTAINER_FILE_NAME))
    return True


def _dist_installed() -> bool:
    try:
        importlib.metadata.distribution("enb")
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


# ------------------------------------------------------------------------------------------------ run

def list_stages(project_dir: str = ".") -> list[tuple[StageNumber, str]]:
    """Return the list of (number, file name) of the stage scripts of project_dir (`s<x.y>_*.py` or
    `stage<x.y>_*.py`, not both: ValueError), ordered by number (a :class:`StageNumber`: `s4.10` is after `s4.9`) and then by name."""
    stages, prefixes = [], set()
    for name in os.listdir(project_dir):
        match = STAGE_RE.match(name)
        if match and os.path.isfile(os.path.join(project_dir, name)):
            stages.append((StageNumber.parse(match.group(2)), name))
            prefixes.add(match.group(1))
    if len(prefixes) > 1:
        raise ValueError(f"The stages in {project_dir} mix the names s<x.y>_*.py and stage<x.y>_*.py: "
                         "use only one of the two.")
    return sorted(stages)


def touch_stages(project_dir: str = ".") -> list[tuple[StageNumber, str]]:
    """Set the modification time of the stage scripts of project_dir so that it grows in the order in which
    `enb run` executes them: the first stage is the oldest and the last one gets the current time, one second
    apart, so that `ls -tr` lists them in execution order. Return the list of the touched (number, file name)."""
    stages = list_stages(project_dir)
    now_ns = time.time_ns()
    for position, (_, name) in enumerate(stages):
        timestamp_ns = now_ns - (len(stages) - 1 - position) * 1_000_000_000
        os.utime(os.path.join(project_dir, name), ns=(timestamp_ns, timestamp_ns))
    return stages


def stage_name(script: str) -> str:
    """The name of a stage, without its number prefix and extension: `search` for `s1_search.py`."""
    return re.sub(r"^(?:stage|s)\d+(?:\.\d+)?_", "", script)[:-len(".py")]


def _select_by_stage_name(stages: list[tuple[StageNumber, str]], text: str) -> list[tuple[StageNumber, str]]:
    """The stages whose name (see :func:`stage_name`) is `text`, or contains it if none is equal to it. If several
    stages have that name, ValueError lists them with their numbers so that the user can choose."""
    text = text[:-len(".py")] if text.endswith(".py") else text
    exact = [s for s in stages if stage_name(s[1]) == text]
    matches = exact or ([s for s in stages if text and text in stage_name(s[1])])
    if len(matches) > 1:
        listing = ", ".join(f"{number:g}: {name}" for number, name in matches)
        raise ValueError(f"`{text}` matches several stages ({listing}). Select one by its number (e.g. "
                         f"`enb run {matches[0][0]:g}`) or its script name (e.g. `enb run {matches[0][1]}`).")
    return matches


def select_stages(stages: list[tuple[StageNumber, str]], selector: str | None = None) -> list[tuple[StageNumber, str]]:
    """Return the stages (see :func:`list_stages`) selected by selector: None for all of them, a stage selector
    (see :data:`STAGE_SELECTOR_RE`: a number x.y, an optional leading "s" or "stage", and an optional "-number" range;
    e.g. "0"/"s0" selects every substage of group 0, "0-2"/"s0-2" every substage of groups 0 through 2, and
    "1.5"/"s1.5" exactly that substage), a script name (with or without directory and `.py`), or the name of a stage
    without its number (`search` for `s1_search.py`; if several stages match, ValueError lists them with their
    numbers)."""
    if selector is None:
        return stages
    match = STAGE_SELECTOR_RE.match(selector)
    if match:
        low_text, high_text = match.group(1), match.group(2)
        low = StageNumber.parse(low_text)
        if high_text is None:
            high, high_inclusive = (StageNumber(low.major + 1), False) if "." not in low_text else (low, True)
        else:
            high = StageNumber.parse(high_text)
            high_inclusive = "." in high_text
            if not high_inclusive:
                high = StageNumber(high.major + 1)
        selected = [s for s in stages if low <= s[0] <= high] if high_inclusive \
            else [s for s in stages if low <= s[0] < high]
    else:
        base = os.path.basename(selector)
        base = base if base.endswith(".py") else base + ".py"
        selected = [s for s in stages if s[1] == base]
        if not selected:
            selected = _select_by_stage_name(stages, os.path.basename(selector))
    if not selected:
        raise ValueError(f"No stage matches {selector!r}. Available: {', '.join(n for _, n in stages) or 'none'}")
    return selected


def find_engine(requested: str | None = None) -> str | None:
    """Return the container engine executable: requested, $ENB_CONTAINER_ENGINE, or the first of
    podman and docker found in the PATH. Return None if there is none."""
    for candidate in (requested, os.environ.get("ENB_CONTAINER_ENGINE"), "podman", "docker"):
        if candidate and shutil.which(candidate):
            return candidate
    return None


def manual_requirements(project_dir: str) -> str:
    """Return a text listing the requirements to run the stages without a container, as read from
    the container definition in project_dir/run (what is not available is omitted)."""
    run_dir = project_run_dir(project_dir)
    lines = []
    try:
        with open(os.path.join(run_dir, CONTAINER_FILE_NAME), encoding="utf-8") as container_file:
            container_lines = container_file.read().splitlines()
        base = [l.split(None, 1)[1] for l in container_lines if l.startswith("FROM ")]
        if base:
            lines.append(f"- Python: the version of the base image {base[0]}")
        enb_lines = [l for l in container_lines if l.startswith("COPY enb_src") or "pip install" in l and "enb" in l
                     and DEPENDENCIES_FILE_NAME not in l]
        if enb_lines:
            lines.append("- enb, installed as in the container definition: " + "; ".join(enb_lines))
    except OSError:
        pass
    try:
        with open(os.path.join(run_dir, DEPENDENCIES_FILE_NAME), encoding="utf-8") as dependencies_file:
            packages = [l.strip() for l in dependencies_file if l.strip() and not l.startswith("#")]
        if packages:
            lines.append(f"- pip packages ({DEPENDENCIES_FILE_NAME}): " + ", ".join(packages))
    except OSError:
        pass
    return "\n".join(lines)


def image_name(project_dir: str) -> str:
    base = re.sub(r"[^a-z0-9_.-]+", "-", os.path.basename(os.path.abspath(project_dir)).lower()).strip("-.")
    # The folder name alone is shared by every project of that name (e.g. two `exp/` folders): the path tells them apart
    where = hashlib.sha256(os.path.realpath(project_dir).encode()).hexdigest()[:8]
    return f"enb-run-{base or 'project'}-{where}"


MAX_SYMLINK_MOUNTS = 256
# Fraction of the host RAM passed as --shm-size to the container (a ceiling, used on demand)
SHM_RAM_FRACTION = 0.9
CONTAINER_PROJECT_DIR = "/work"
#: Container paths that a mount must never shadow.
FORBIDDEN_MOUNT_ROOTS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/proc", "/sys", "/dev", "/opt/enb_src")
#: Directories never searched for symlinks (entry 0, run/, only at the project root; the rest at any depth): these
#: are either enb's own (run/) or typical large, irrelevant trees (VCS metadata, caches, virtualenvs) that are
#: never where a project points a symlink to its data.
SKIPPED_SCAN_DIRS = (RUN_DIR_NAME, ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".tox", ".venv", "venv",
                     "node_modules")
#: Directories with more entries than this are not searched for symlinks in their subdirectories (the dataset
#: directories with many files are not where the links are, and walking them can take minutes on remote file systems).
MAX_SCAN_DIR_ENTRIES = 5000
#: Seconds of scanning after which the user is told what is happening
SCAN_NOTICE_SECONDS = 3
#: Default value of `enb run --symlink-depth`: directory levels below project_dir (which is depth 0 itself)
#: that are searched for symlinks. Project symlinks (e.g. to datasets) are expected close to the root, so a
#: shallow default keeps the scan fast on large, deeply nested codebases; raise it if a symlink sits deeper.
DEFAULT_SYMLINK_SCAN_DEPTH = 2


def _is_inside(path: str, directory: str) -> bool:
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


def symlink_mounts(project_dir: str, max_depth: int = DEFAULT_SYMLINK_SCAN_DEPTH) -> list[tuple[str, str]]:
    """Return the list of (host_path, container_path) bind mounts needed so that every symlink under project_dir,
    or under an externally mounted directory reached through one, works inside the container, where the project
    is mounted at /work. Each such root (project_dir, and every directory a symlink is mounted to) is searched
    recursively, not following symlinks, down to its own max_depth directory levels (the root itself is depth 0);
    `SKIPPED_SCAN_DIRS` are skipped, and so are the subdirectories of directories with more than
    MAX_SCAN_DIR_ENTRIES entries. A verbose message is shown for either kind of skip.

    For each symlink, the text of the link is resolved as it would be inside the container (relative to the
    container location of the link). If the result is inside the project there is nothing to do; otherwise the
    real host file or directory (chains of links are fully resolved on the host) is mounted at exactly that
    container path, and, if it is a directory, scanned the same way for further symlinks pointing elsewhere,
    chained as needed (each root is scanned only once, even if reached again through a different chain). Mounts
    nested in another mount are dropped.

    Raise ValueError if more than MAX_SYMLINK_MOUNTS mounts are needed, if two links need different host paths
    at the same container path, or if a mount would shadow a system path. External links whose target does not
    exist are reported and skipped.
    """
    project_dir = os.path.realpath(project_dir)
    mounts = {}
    dangling = []
    scanned_roots = set()
    scan_start = time.time()
    announced = False

    def follow(link_host: str, link_container: str) -> None:
        """Resolve the link whose host location is link_host and container location link_container."""
        try:
            text = os.readlink(link_host)
        except OSError as ex:
            # e.g. a symlink inside an sshfs mount without its "follow_symlinks" option: readlink raises
            # EPERM there even though the entry is correctly reported as a symlink by scandir/lstat.
            enb.logger.warn(f"The symlink {link_host} could not be read ({ex}); it will not work in the "
                           f"container unless mounted manually.")
            return
        dest_container = os.path.normpath(os.path.join(os.path.dirname(link_container), text))
        if _is_inside(dest_container, CONTAINER_PROJECT_DIR):
            return  # inside the project: the scan finds every link in it
        dest_host = os.path.realpath(os.path.join(os.path.dirname(link_host), text))
        if not os.path.exists(dest_host):
            dangling.append((link_host, text))
            return
        if any(_is_inside(dest_container, root) for root in FORBIDDEN_MOUNT_ROOTS) or dest_container == os.sep:
            raise ValueError(f"The symlink {link_host} -> {text} would need a mount at {dest_container}, "
                             f"which would shadow a system path of the container.")
        if mounts.setdefault(dest_container, dest_host) != dest_host:
            raise ValueError(f"Symlinks need two different host paths at the same container path {dest_container}: "
                             f"{mounts[dest_container]} and {dest_host}.")
        if os.path.isdir(dest_host):
            scan(dest_host, dest_container)

    def scan(root_host: str, root_container: str) -> None:
        """Breadth-first search for symlinks under root_host (depth 0, relative to root_host itself) down to
        max_depth directory levels, resolving each one via follow() (which recurses into a newly mounted
        directory the same way, with its own fresh depth budget). root_host is only scanned once."""
        nonlocal announced
        if root_host in scanned_roots:
            return
        scanned_roots.add(root_host)
        pending = [(root_host, 0)]
        while pending:
            directory, depth = pending.pop()
            if not announced and time.time() - scan_start > SCAN_NOTICE_SECONDS:
                enb.logger.verbose(f"enb run: scanning for symlinks (slow, e.g. a remote file system): "
                                   f"now in {directory}")
                announced = True
            # scandir gives the file type without one stat per file (a stat per file is very slow on remote
            # file systems)
            try:
                with os.scandir(directory) as iterator:
                    entries = list(iterator)
            except OSError:
                continue  # unreadable or vanished directory (os.walk ignores these errors too)
            for entry in entries:
                try:
                    is_link = entry.is_symlink()
                except OSError:
                    continue  # e.g. the entry vanished, or its type cannot be determined remotely
                if is_link:
                    follow(entry.path, os.path.join(root_container, os.path.relpath(entry.path, root_host)))
            subdirs = []
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if entry.name not in SKIPPED_SCAN_DIRS[1:] and not (directory == project_dir
                                                                     and entry.name == RUN_DIR_NAME):
                    subdirs.append(entry)
            if depth >= max_depth:
                if subdirs:
                    enb.logger.debug(f"enb run: {len(subdirs)} directories inside {directory} were not scanned "
                                     f"for symlinks (--symlink-depth {max_depth} reached; raise it to scan "
                                     f"deeper)")
                continue
            if len(entries) > MAX_SCAN_DIR_ENTRIES:
                enb.logger.verbose(f"enb run: not looking for symlinks inside {directory}: it has "
                                   f"{len(entries)} entries")
                continue
            pending.extend((entry.path, depth + 1) for entry in subdirs)

    scan(project_dir, CONTAINER_PROJECT_DIR)
    for link, text in dangling:
        enb.logger.warn(f"The symlink {link} -> {text} points outside the project and its target does not exist; "
              f"it will not work in the container.")
    ordered = sorted(mounts.items())
    result = [(host, cont) for cont, host in ordered
              if not any(other != cont and _is_inside(cont, other) for other, _ in ordered)]
    if len(result) > MAX_SYMLINK_MOUNTS:
        raise ValueError(f"The project symlinks need {len(result)} external mounts, more than the maximum "
                         f"of {MAX_SYMLINK_MOUNTS}. Point the links to a common parent directory instead.")
    return result


#: Harmless messages of the container runtime during `build` (rootless podman with runc), once per RUN step.
HARMLESS_BUILD_OUTPUT_RE = re.compile(r"level=warning msg=\"can't raise ambient capability CAP_\w+: operation not permitted\"")


STEP_RE = re.compile(r"^STEP (\d+)/(\d+): (.*)$")
MAX_STEP_LINE = 100


def short(text: str, width: int = MAX_STEP_LINE) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 3] + "..."


def run_build(command: Sequence[str], cwd: str, box: _runbox.RunBox | None = None) -> int:
    """Run the image build command, reporting through enb.logger: a `verbose` message when the build starts and another when
    the container is ready, and all the output of the build, including one short message per build step
    (`STEP n/m: ...`) and the podman, pip, apt and harmless runc warning lines, at the `debug` level, and, if the build fails, the status and the output of the build (minus HARMLESS_BUILD_OUTPUT_RE)
    as `error` messages (unless the `debug` level already showed it). Return the exit status. With a `box` (a
    :class:`enb._cli._runbox.RunBox`), the steps are shown in it instead, and it is finished before an error is logged."""
    captured = []
    if box is None:
        enb.logger.verbose("enb run: building the container")
    else:
        box.update(container="building", progress=0.0)
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", bufsize=1) as process:
        for line in process.stdout:
            text = line.rstrip("\n")
            match = STEP_RE.match(text.strip())
            if match:
                step = f"step {match.group(1)}/{match.group(2)}: {short(match.group(3), 70)}"
                enb.logger.debug(f"enb run: building the container, step {match.group(1)}/{match.group(2)}: "
                                 f"{short(match.group(3), 70)}")
                if box is not None:
                    box.update(container=step, progress=(int(match.group(1)) - 1) / max(1, int(match.group(2))))
            else:
                enb.logger.debug(text)
            if not HARMLESS_BUILD_OUTPUT_RE.search(line):
                captured.append(line)
        status = process.wait()
    if status != 0:
        if box is not None:
            box.update(container=f"building failed (status {status})")
            box.finish()
        if not enb.logger.debug_active:
            enb.logger.error("".join(captured).rstrip("\n"))
        enb.logger.error(f"enb run: building the container failed (status {status})")
    elif box is None:
        enb.logger.verbose("enb run: the container is ready")
    else:
        box.update(container="built", progress=1.0)
    return status


BUILD_HASH_NAME = ".build.sha256"


def _enb_src_fingerprint(run_dir: str) -> str:
    """Hash of the names, sizes and modification times of the files of run/enb_src (empty string if there is
    none): it changes if the copy of enb is replaced, without reading the (many) files, which is slow on
    remote file systems."""
    top = os.path.join(run_dir, ENB_SOURCE_DIR_NAME)
    if not os.path.isdir(top):
        return ""
    digest = hashlib.sha256()
    for directory, dirnames, filenames in os.walk(top):
        dirnames.sort()
        for name in sorted(filenames):
            path = os.path.join(directory, name)
            try:
                status = os.stat(path)
            except OSError:
                continue
            digest.update(f"{os.path.relpath(path, top)}\0{status.st_size}\0{status.st_mtime_ns}\n".encode())
    return digest.hexdigest()


def build_inputs_hash(project_dir: str) -> str:
    """Hash of what decides the image: run/Containerfile, run/dependencies.txt and (the names, sizes and times of)
    the files of run/enb_src."""
    digest = hashlib.sha256()
    digest.update(_enb_src_fingerprint(project_run_dir(project_dir)).encode())
    for name in (CONTAINER_FILE_NAME, DEPENDENCIES_FILE_NAME):
        digest.update(name.encode())
        path = os.path.join(project_run_dir(project_dir), name)
        if os.path.isfile(path):
            with open(path, "rb") as input_file:
                digest.update(input_file.read())
    return digest.hexdigest()


def image_exists(engine: str, image: str) -> bool:
    command = [engine, "image", "exists", image] if os.path.basename(engine) == "podman" \
        else [engine, "image", "inspect", image]
    return subprocess.call(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def image_id(engine: str, image: str) -> str | None:
    """Return the id of the image of the container engine, or None if there is no such image."""
    result = subprocess.run([engine, "image", "inspect", "--format", "{{.Id}}", image], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, errors="replace", check=False)
    return result.stdout.strip() or None if result.returncode == 0 else None


def remove_replaced_image(engine: str, old_id: str | None, image: str) -> bool:
    """After a build, remove the previous image of the project (it is left without a name by the new one, and each is
    several GB). It is kept if a container still uses it (`rmi` without force). Return True if it was removed."""
    new_id = image_id(engine, image)
    if not old_id or not new_id or old_id == new_id:
        return False
    return subprocess.call([engine, "rmi", old_id], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def build_is_up_to_date(engine: str, project_dir: str) -> bool:
    """True if the image was built from the current Containerfile and dependencies and still exists."""
    try:
        with open(os.path.join(project_run_dir(project_dir), BUILD_HASH_NAME), encoding="utf-8") as hash_file:
            stored = hash_file.read().strip()
    except OSError:
        return False
    return stored == build_inputs_hash(project_dir) and image_exists(engine, image_name(project_dir))


def write_build_hash(project_dir: str) -> None:
    """Record, right after a successful build, the hash that makes the next `enb run` skip it
    (:func:`build_is_up_to_date`). Written to a temp file and renamed into place (``os.replace`` is atomic on
    the same directory, including on the remote file systems enb supports), and shielded from a Ctrl-C landing
    in the middle: SIGINT is deferred for the few milliseconds the write takes, so an interrupted `enb run`
    can never leave a missing or truncated marker that would force a needless rebuild (and a needless pip
    reinstall) next time. If a SIGINT did arrive, it is raised again right after, so the interruption still
    happens, just delayed by that short write."""
    run_dir = project_run_dir(project_dir)
    final_path = os.path.join(run_dir, BUILD_HASH_NAME)
    temp_path = final_path + ".tmp"
    interrupted = []
    previous_handler = signal.signal(signal.SIGINT, lambda signum, frame: interrupted.append(True))
    try:
        with open(temp_path, "w", encoding="utf-8") as hash_file:
            hash_file.write(build_inputs_hash(project_dir) + "\n")
        os.replace(temp_path, final_path)
    finally:
        signal.signal(signal.SIGINT, previous_handler)
    if interrupted:
        raise KeyboardInterrupt


LOCAL_BUILD_CACHE_ROOT = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache"),
                                      "enb", "run_build")
#: Build contexts that no `enb run` used for this many days are removed (they are copies, made again when needed)
BUILD_CACHE_MAX_AGE_DAYS = 14


def prune_old_build_contexts(max_age_days: float = BUILD_CACHE_MAX_AGE_DAYS, keep: str | None = None) -> int:
    """Remove the local build contexts (each has a copy of enb, over 100 MB) of the projects that were not used by an
    `enb run` for max_age_days days, so that the cache of projects that do not exist anymore does not grow forever.
    `keep` is a directory never removed. Return the number of directories removed."""
    removed = 0
    try:
        names = os.listdir(LOCAL_BUILD_CACHE_ROOT)
    except OSError:
        return 0
    limit = time.time() - max_age_days * 24 * 3600
    for name in names:
        path = os.path.join(LOCAL_BUILD_CACHE_ROOT, name)
        try:
            if os.path.isdir(path) and path != keep and os.path.getmtime(path) < limit:
                shutil.rmtree(path, ignore_errors=True)
                removed += 1
        except OSError:
            continue
    if removed:
        enb.logger.debug(f"enb run: removed {removed} old build context(s) from {LOCAL_BUILD_CACHE_ROOT}")
    return removed


def _copy_if_different(source: str, destination: str) -> None:
    """Copy source onto destination (creating parent directories as needed) unless destination already has
    the same content, so an unchanged file keeps its local mtime (irrelevant to content-addressed caching,
    but one less write)."""
    if os.path.isfile(destination) and _file_sha256(source) == _file_sha256(destination):
        return
    os.makedirs(os.path.dirname(destination), exist_ok=True)
    shutil.copy2(source, destination)


def local_build_dir(project_dir: str) -> str:
    """Directory where the local build context of the project is staged (see :func:`local_build_context`)."""
    cache_key = image_name(project_dir) + "-" + hashlib.sha256(os.path.abspath(project_dir).encode()).hexdigest()[:12]
    return os.path.join(LOCAL_BUILD_CACHE_ROOT, cache_key)


def discard_previous_build(engine: str | None, project_dir: str) -> None:
    """Remove the image of the project (if the engine is known and has it) and its local build context, so that
    the next build starts from the current run/. Called when run/ is (re)created."""
    shutil.rmtree(local_build_dir(project_dir), ignore_errors=True)
    if engine:
        image = image_name(project_dir)
        if image_exists(engine, image):
            enb.logger.verbose(f"enb run: run/ is new, removing the previous image {image}")
            subprocess.call([engine, "rmi", "-f", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def clean_project(project_dir: str = ".", engine: str | None = None) -> str | None:
    """Remove everything `enb run` keeps for the project: its image (if the container engine is found and has it),
    the local build context and the container definition in the user configuration dir. Return the removed
    container definition folder, or None if there was none."""
    project_dir = os.path.abspath(project_dir)
    found_engine = find_engine(engine)
    discard_previous_build(found_engine, project_dir)
    run_dir = project_run_dir(project_dir)
    removed = None
    if os.path.isdir(run_dir):
        shutil.rmtree(run_dir)
        enb.logger.verbose(f"enb clean: removed {run_dir}")
        removed = run_dir
    prune_shared_sources()
    return removed


#: Only the history of the images built by `enb run`, including their unnamed intermediate ones, has these paths
ENB_IMAGE_HISTORY_RE = re.compile(r"/tmp/dependencies\.txt\b|/opt/enb_src\b")


def _engine_output(engine: str, *args: str) -> str:
    """Return the standard output of the container engine. Raise RuntimeError if the command fails."""
    result = subprocess.run([engine, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            errors="replace", check=False)
    if result.returncode != 0:
        raise RuntimeError(f"'{engine} {args[0]}' failed: {result.stderr.strip()}")
    return result.stdout


def _list_images(engine: str) -> list[tuple[str, ...]]:
    """Return a list of (id, repository, tag) of all the images of the engine, including the intermediate ones."""
    output = _engine_output(engine, "images", "-a", "--no-trunc", "--format", "{{.ID}} {{.Repository}} {{.Tag}}")
    return [tuple(line.split()) for line in output.splitlines() if line.strip()]


def remove_all_images(engine: str) -> tuple[list[str], list[str]]:
    """Remove the images that `enb run` built with the engine for any project: those named enb-run-*, and the
    unnamed ones left by their builds. Images used by a container are kept (`rmi` without force).
    Return (removed, kept), two lists of image names or ids."""
    named = [f"{repository}:{tag}" for _, repository, tag in _list_images(engine)
             if re.match(r"(localhost/)?enb-run-[^/]+$", repository)]
    removed, kept = [], []
    for name in named:
        status = subprocess.call([engine, "rmi", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (removed if status == 0 else kept).append(name)

    unnamed = []
    for image, repository, _ in _list_images(engine):
        if repository != "<none>":
            continue
        try:
            history = _engine_output(engine, "image", "history", "--no-trunc", "--format", "{{.CreatedBy}}", image)
        except RuntimeError:
            continue  # removed in the meantime
        if ENB_IMAGE_HISTORY_RE.search(history):
            unnamed.append(image)
    # An image cannot be removed before those built on top of it: retry while some can be removed
    progress = True
    while unnamed and progress:
        progress = False
        for image in list(unnamed):
            # Removing an image may remove its unnamed parents too
            if image not in {listed[0] for listed in _list_images(engine)}:
                unnamed.remove(image)
            elif subprocess.call([engine, "rmi", image], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0:
                unnamed.remove(image)
                removed.append(image)
                progress = True
    return removed, kept + unnamed


def _remove_subdirectories(root: str) -> list[str]:
    """Remove the directories inside root and return their paths."""
    try:
        paths = [os.path.join(root, name) for name in sorted(os.listdir(root))]
    except FileNotFoundError:
        return []
    paths = [path for path in paths if os.path.isdir(path)]
    for path in paths:
        shutil.rmtree(path)
    return paths


def clean_all_projects(engines: Iterable[str] | None = None) -> dict[str, list[str]]:
    """Remove everything `enb run` keeps on this host for all projects: their images (in every engine given,
    by default every one found), the local build contexts, the container definitions and the shared copies of the enb
    source. Return a dict with the lists "images", "kept_images", "definitions", "build_contexts", "shared_sources"
    and "errors"."""
    if engines is None:
        candidates = (os.environ.get("ENB_CONTAINER_ENGINE"), "podman", "docker")
        engines = list(dict.fromkeys(c for c in candidates if c and shutil.which(c)))
    result = dict(images=[], kept_images=[], errors=[])
    for engine in engines:
        try:
            removed, kept = remove_all_images(engine)
        except (RuntimeError, OSError) as ex:
            result["errors"].append(str(ex))
            continue
        result["images"].extend(removed)
        result["kept_images"].extend(kept)
    result["build_contexts"] = _remove_subdirectories(LOCAL_BUILD_CACHE_ROOT)
    result["definitions"] = _remove_subdirectories(os.path.join(enb.user_config_dir, RUN_ROOT_NAME))
    result["shared_sources"] = _remove_subdirectories(os.path.join(enb.user_config_dir, SHARED_SOURCES_NAME))
    return result


def _link_or_copy(source: str, destination: str, *, follow_symlinks: bool = True) -> str:
    """Hard link source as destination, or copy it (keeping its times) if that is not possible (e.g., they are in
    different file systems). The shared copies of the enb source are never modified, so the link is safe."""
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination, follow_symlinks=follow_symlinks)
    return destination


def local_build_context(project_dir: str) -> str:
    """Stage run/Containerfile, run/dependencies.txt and run/enb_src (if present) under a local, non-network
    directory, and return its path. `podman build`/`docker build` read every file of the build context to
    decide what can be reused from the layer cache; over a remote file system (e.g. a project mounted with
    sshfs, as enb projects commonly are) that reading is both slow (run/enb_src alone can be well over a
    hundred MB) and a source of cache misses that plain content equality should have avoided, because the
    cache key the build backend computes from the context can depend on filesystem metadata that a network
    mount does not reproduce reliably run after run. Building from a stable local copy removes the remote
    file system from that computation entirely. The copy is incremental (the small files are rewritten only
    if their content changed; enb_src, a link to the shared copy of the enb source, is copied again only if the
    local copy does not exist or run/enb_src changed, with hard links where the file system allows it, so that it
    takes no extra disk space) and is reused across runs. Missing
    source files are skipped rather than raising, so a project without a container definition yet (or a
    project_dir given only to build a command, as in some tests) does not fail here."""
    run_dir = project_run_dir(project_dir)
    local_dir = local_build_dir(project_dir)
    prune_old_build_contexts(keep=local_dir)
    if os.path.isdir(local_dir):
        os.utime(local_dir)  # in use now: see prune_old_build_contexts
    for name in (CONTAINER_FILE_NAME, DEPENDENCIES_FILE_NAME):
        source = os.path.join(run_dir, name)
        if os.path.isfile(source):
            _copy_if_different(source, os.path.join(local_dir, name))
    source_enb_src = os.path.join(run_dir, ENB_SOURCE_DIR_NAME)
    local_enb_src = os.path.join(local_dir, ENB_SOURCE_DIR_NAME)
    if os.path.isdir(source_enb_src):
        # The local copy is replaced when the files of run/enb_src changed (e.g., run/ was created again)
        fingerprint = _enb_src_fingerprint(run_dir)
        fingerprint_path = os.path.join(local_dir, ".enb_src.fingerprint")
        try:
            with open(fingerprint_path, encoding="utf-8") as fingerprint_file:
                stored_fingerprint = fingerprint_file.read().strip()
        except OSError:
            stored_fingerprint = None
        if not os.path.isdir(local_enb_src) or stored_fingerprint != fingerprint:
            shutil.rmtree(local_enb_src, ignore_errors=True)
            shutil.copytree(source_enb_src, local_enb_src, copy_function=_link_or_copy)
            with open(fingerprint_path, "w", encoding="utf-8") as fingerprint_file:
                fingerprint_file.write(fingerprint + "\n")
    return local_dir


def host_ram_bytes() -> int | None:
    """Return the total RAM of the host in bytes, or None if it cannot be determined."""
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def default_shm_size_args(engine_opts: Sequence[str] = ()) -> list[str]:
    """Return the --shm-size argument for `<engine> run`: 90% of the host RAM, which is only a ceiling
    (/dev/shm is RAM-backed and used on demand). The container engines default to 64 MB, too small for
    the row context of big tables. Return [] if the user's engine options already set --shm-size
    (theirs wins) or the host RAM is unknown."""
    if any(o == "--shm-size" or o.startswith("--shm-size=") for o in engine_opts):
        return []
    ram = host_ram_bytes()
    return [f"--shm-size={int(ram * SHM_RAM_FRACTION)}"] if ram else []


#: Fraction of the host RAM that a stage container may use; beyond it, it uses the swap of the host
CONTAINER_MEMORY_FRACTION = 0.95
#: oom_score_adj of the stage containers: higher than the services of the host, so the kernel kills the stage first
CONTAINER_OOM_SCORE_ADJ = 1000
MEMORY_LIMIT_UNAVAILABLE_MESSAGE = (
    "enb run: the container engine cannot set a memory limit here ({reason}), so the stage runs without one: if it "
    "uses all the RAM of the host, the kernel may kill other programs (the container still gets --oom-score-adj={adj}). "
    "To get the limit with rootless podman, delegate the memory controller to the user "
    "(`systemctl edit user@.service`: [Service] Delegate=cpu cpuset io memory pids), or set your own limit with "
    "--engine-opts \"--memory=...\".")


def memory_limit_unavailable_reason(engine: str) -> str | None:
    """Return None if the container engine can set memory limits for the user, or a short text with the reason why
    it cannot (or why it could not be verified)."""
    if os.path.basename(engine) != "podman" or not sys.platform.startswith("linux"):
        return None
    path = f"/sys/fs/cgroup/user.slice/user-{os.getuid()}.slice/user@{os.getuid()}.service/cgroup.controllers"
    try:
        with open(path, encoding="utf-8") as controllers_file:
            controllers = controllers_file.read().split()
    except OSError:
        return "the cgroup controllers of the user could not be read, it may be a cgroup v1 host"
    return None if "memory" in controllers else "the memory cgroup controller is not delegated to the user"


def host_swap_bytes() -> int:
    """Return the size of the swap of the host in bytes, 0 if there is none or it cannot be read."""
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("SwapTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def memory_args(engine: str, engine_opts: Sequence[str] = ()) -> tuple[list[str], str | None]:
    """Return (args, message): the options of `<engine> run` that protect the host from a stage that uses too much RAM:
    --oom-score-adj (the kernel kills the stage before the services of the host), --memory at
    CONTAINER_MEMORY_FRACTION of the host RAM and --memory-swap at that plus all the swap of the host: what does not fit
    in that RAM goes to swap, and the stage is only killed when there is no swap left. Options
    given in engine_opts win. If the engine cannot set the memory limit, it is not added and the message says why
    (None otherwise)."""
    opts = list(engine_opts)

    def given(*names: str) -> bool:
        return any(o in names or any(o.startswith(name + "=") for name in names) for o in opts)

    args, message = [], None
    if not given("--oom-score-adj"):
        args.append(f"--oom-score-adj={CONTAINER_OOM_SCORE_ADJ}")
    if not given("--memory", "-m", "--memory-swap"):
        ram = host_ram_bytes()
        reason = memory_limit_unavailable_reason(engine)
        if ram and reason is None:
            limit = int(ram * CONTAINER_MEMORY_FRACTION)
            args += [f"--memory={limit}", f"--memory-swap={limit + host_swap_bytes()}"]
        elif ram:
            message = MEMORY_LIMIT_UNAVAILABLE_MESSAGE.format(reason=reason, adj=CONTAINER_OOM_SCORE_ADJ)
    return args, message


NVIDIA_CDI_SPECS = ("/run/cdi/nvidia.yaml", "/etc/cdi/nvidia.yaml")
NVIDIA_DEVICE = "/dev/nvidia0"
NVIDIA_TOOLKIT_MESSAGE = (
    "An NVIDIA GPU was found (" + NVIDIA_DEVICE + ") but the NVIDIA container toolkit is not set up, so the container "
    "will not see the GPU. Install it once on the host (Debian/Ubuntu, with the NVIDIA CUDA repository configured): "
    "`sudo apt install nvidia-container-toolkit`. Its systemd units then write the CDI spec "
    "/run/cdi/nvidia.yaml (podman); for docker also run `sudo nvidia-ctk runtime configure --runtime=docker` "
    "and restart docker. See the enb agent guide, section on GPUs.")


def gpu_args(engine: str, engine_opts: Sequence[str] = ()) -> tuple[list[str], str | None]:
    """Return (args, message): the options of `<engine> run` that give the container the NVIDIA GPUs,
    and a warning (or None). The GPUs are passed automatically when the host has one and the NVIDIA container
    toolkit is set up: `--device nvidia.com/gpu=all` for podman (needs a readable CDI spec) and `--gpus all` for
    docker (needs the toolkit). If the host has the GPU but not the toolkit, no option is added and the message
    says how to install it. Nothing is added (or said) if the user's engine options already select a GPU
    (--device nvidia.com/..., --gpus) or the host has no NVIDIA GPU."""
    opts = list(engine_opts)
    if any(o in ("--gpus", "--device") or o.startswith(("--gpus=", "--device=")) for o in opts) \
            and any("nvidia" in o or "gpu" in o for o in opts):
        return [], None
    if not os.path.exists(NVIDIA_DEVICE):
        return [], None
    if os.path.basename(engine) == "podman":
        if any(os.access(spec, os.R_OK) for spec in NVIDIA_CDI_SPECS):
            return ["--device", "nvidia.com/gpu=all"], None
    elif shutil.which("nvidia-ctk") or shutil.which("nvidia-container-runtime"):
        return ["--gpus", "all"], None
    return [], NVIDIA_TOOLKIT_MESSAGE


def terminal_args() -> list[str]:
    """The options of `<engine> run` that give the container the terminal of the host (TERM and COLORTERM, if set), so that the
    live screen has the colors that the terminal has: the engine sets TERM=xterm otherwise, which has 16."""
    if not sys.stdout.isatty():
        return []
    return [arg for name in ("TERM", "COLORTERM", "ENB_GLYPHS") if os.environ.get(name) for arg in ("-e", f"{name}={os.environ[name]}")]


def run_commands(project_dir: str, stages: Iterable[tuple[float, str]], engine: str, script_args: Sequence[str] = (),
                 engine_opts: Sequence[str] = (), symlink_depth: int = DEFAULT_SYMLINK_SCAN_DEPTH,
                 mounts: Iterable[tuple[str, str]] | None = None, extra_args: Sequence[str] = (),
                 no_cluster: Iterable[str] = ()) -> list[list[str]]:
    """Return the list of commands (argument lists) that build the image and run each stage,
    passing script_args to every stage script. engine_opts are extra options of `<engine> run`.
    symlink_depth is passed to :func:`symlink_mounts`, unless mounts (its result) is given.
    extra_args are further options of `<engine> run` of the stages, before engine_opts. The stages named in `no_cluster`
    (their file names) run on this computer only: they get neither the cluster options nor `extra_args`."""
    engine_opts = list(engine_opts)
    no_cluster = set(no_cluster)
    project_dir = os.path.abspath(project_dir)
    image = image_name(project_dir)
    # Built from a local copy of run/, not run/ itself: see local_build_context for why.
    build_context = local_build_context(project_dir)
    commands = [[engine, "build", "-t", image, "-f", os.path.join(build_context, CONTAINER_FILE_NAME), build_context]]
    user_args = ["--userns=keep-id"] if os.path.basename(engine) == "podman" \
        else (["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else [])
    # A pseudo-terminal (when we have one) makes the stage output, including progress bars, appear in real time
    tty_args = (["-i"] if sys.stdin.isatty() else []) + (["-t"] if sys.stdout.isatty() else [])
    # Symlinks to data outside the project (the recommended way to provide datasets) are mounted where the link points
    if mounts is None:
        mounts = symlink_mounts(project_dir, max_depth=symlink_depth)
    link_args = [a for host, cont in mounts for a in ("-v", f"{host}:{cont}")]
    stages = list(stages)
    for _, script in stages:
        commands.append([engine, "run", "--rm", *tty_args, "-e", "PYTHONUNBUFFERED=1", *terminal_args(),
                         *plan_variables([name for _, name in stages], script, project_dir),
                         *(["-e", f"{enb._stages.REPORT_MANIFEST_ENV}={MANIFESTS_IN_CONTAINER}/{script}.json"]
                           if enb.config.options.run_reports else []),
                         *(["-e", f"{REPORTS_FOLLOW_VARIABLE}=1"]
                           if enb.config.options.run_reports and enb.reports.run_report_names(project_dir) else []), *user_args,
                         *default_shm_size_args(engine_opts), *gpu_args(engine, engine_opts)[0],
                         *memory_args(engine, engine_opts)[0], *([] if script in no_cluster else extra_args),
                         *engine_opts, "-v", f"{project_dir}:/work", *link_args,
                         "-w", "/work", image, "python", script,
                         *(enb.parallel._cluster.without_cluster_options(script_args) if script in no_cluster
                           else script_args)])
    return commands


def _refuse_misplaced_stage(tokens: Sequence[str]) -> None:
    """Raise ValueError if the script options (the tokens after the options of `enb run`, which start with '-')
    seem to contain a stage selector or script name after a value that is not an option: the stage goes before
    the script options, and silently running every stage is not what the user meant."""
    previous_was_value = False
    for token in tokens:
        if token == "--":
            return
        is_value = not token.startswith("-")
        if is_value and previous_was_value and (STAGE_SELECTOR_RE.match(token) or STAGE_RE.match(token)):
            raise ValueError(f"`{token}` looks like a stage selector placed after script options. The usage is "
                             "`enb run [options of enb run] [stage] [script options]`: put the stage first, e.g. "
                             f"`enb run {token} {shlex.join(t for t in tokens if t != token)}`. (To pass it to "
                             "the scripts, write it after `--`.)")
        previous_was_value = is_value


def split_run_args(tokens: Iterable[str]) -> tuple[str | None, bool, str | None, list[str], list[str], int | None]:
    """Split the tokens following `enb run` into (engine, dry_run, stage, script_args, engine_opts, symlink_depth).
    engine_opts is the list of extra container engine options given with --engine-opts "<options>". symlink_depth
    is the --symlink-depth value as an int, or None if not given (callers apply DEFAULT_SYMLINK_SCAN_DEPTH).
    The options of `enb run` itself (--engine, --dry-run, --engine-opts, --symlink-depth) are only recognized
    before anything else. Then, if the next token does not start with '-', it is the stage selector. Everything
    else (including a leading `--`) is passed unchanged to the script of every selected stage."""
    tokens = list(tokens)
    engine, dry_run, engine_opts, symlink_depth = None, False, [], None
    while tokens:
        if tokens[0] == "--dry-run":
            dry_run = True
            tokens.pop(0)
        elif tokens[0] == "--engine" and len(tokens) > 1:
            engine = tokens[1]
            tokens = tokens[2:]
        elif tokens[0].startswith("--engine="):
            engine = tokens.pop(0).split("=", 1)[1]
        elif tokens[0] == "--engine-opts" and len(tokens) > 1:
            engine_opts += shlex.split(tokens[1])
            tokens = tokens[2:]
        elif tokens[0].startswith("--engine-opts="):
            engine_opts += shlex.split(tokens.pop(0).split("=", 1)[1])
        elif tokens[0] == "--opts" or tokens[0].startswith("--opts="):
            # The old name: without this, it would silently be passed to the scripts of every stage
            raise ValueError("`enb run --opts` was renamed `--engine-opts`; use "
                             "`enb run --engine-opts \"<options>\" [stage] ...`.")
        elif tokens[0] == "--symlink-depth" and len(tokens) > 1:
            symlink_depth = int(tokens[1])
            tokens = tokens[2:]
        elif tokens[0].startswith("--symlink-depth="):
            symlink_depth = int(tokens.pop(0).split("=", 1)[1])
        else:
            break
    stage = tokens.pop(0) if tokens and not tokens[0].startswith("-") else None
    if stage is None:
        _refuse_misplaced_stage(tokens)
    if tokens and tokens[0] == "--":
        tokens.pop(0)
    return engine, dry_run, stage, tokens, engine_opts, symlink_depth


def dataset_dir(project_dir: str, script_args: Sequence[str] = ()) -> str:
    """Return the base dataset dir of the stages of the project: --base_dataset_dir (script options or an enb.ini of
    the project) or `datasets/`."""
    value = enb.parallel._cluster.script_option_value(script_args, ("--base_dataset_dir",))
    if not value and enb.config.options.base_dataset_dir != enb.default_base_dataset_dir:
        value = enb.config.options.base_dataset_dir
    return os.path.abspath(os.path.join(project_dir, value or "datasets"))


def stages_cluster_csv(project_dir: str, names: Sequence[str]) -> tuple[str | None, str | None]:
    """(path, problem) of the cluster file that the `.ini` files of the stages `names` select with `ssh_cluster_csv_path`
    (relative to the project), for when it is not given in the command line: a single cluster is used in the whole
    `enb run`, so all those that select one have to select the same. The path is None if none does, or if they differ
    (the problem then says it, and the cluster of enb.ini is used)."""
    chosen = {enb.parallel._cluster.stage_cluster_csv(enb.config.aini.stage_ini_path(project_dir, name), project_dir)
              for name in names} - {None}
    if len(chosen) == 1:
        return chosen.pop(), None
    if chosen:
        return None, ("The stages select different cluster files in their .ini files (" + ", ".join(
            sorted(os.path.basename(path) for path in chosen)) + "): the one of enb.ini is used for all. Run the "
                      "stages separately, or select the file with --ssh_cluster_csv_path.")
    return None, None


def _create_cluster(cluster_csv: str, script_args: Sequence[str], engine: str, project_dir: str,
                    mounts: list[tuple[str, str]], dry_run: bool = False) -> tuple[enb.parallel._cluster.Cluster, list[str]]:
    """Return (cluster, extra_args): the :class:`enb.parallel._cluster.Cluster` of the remote nodes defined in the CSV, and the
    options of `<engine> run` that the stages need to be its head (host networking, the address to advertise and the
    CSV itself, mounted read-only at the same path)."""
    definition = enb.parallel._cluster.read_cluster(cluster_csv)
    nodes = definition.nodes
    ray_port, ray_port_count = enb.parallel._cluster.ray_ports(script_args)
    object_store = enb.parallel._cluster.script_option_value(script_args, ("--ray_object_store_gb",)) \
        or enb.config.options.ray_object_store_gb
    rejoin = enb.parallel._cluster.script_option_value(script_args, ("--ray_rejoin_seconds",))
    rejoin = enb.config.options.ray_rejoin_seconds if rejoin is None else float(rejoin)
    node_build = None
    if any(node.image_source == "build" for node in nodes):
        node_build = enb.parallel._node_build.NodeBuild(
            engine, image_name(project_dir), local_build_dir(project_dir),
            os.path.join(project_run_dir(project_dir), enb.parallel._node_build.RECORD_NAME))
    remote_cluster = enb.parallel._cluster.Cluster(nodes, engine, image_name(project_dir), project_dir, ray_port,
                                         ray_port_count, mounts, rejoin_seconds=rejoin,
                                         dataset_dir=dataset_dir(project_dir, script_args), node_build=node_build)
    remote_cluster.object_store_gb = float(object_store) if object_store else None
    remote_cluster.head_node = definition.head
    if dry_run:
        remote_cluster.status_dir = os.path.join(tempfile.gettempdir(), "enb_cluster_<random>")
    else:
        remote_cluster.status_dir = tempfile.mkdtemp(prefix="enb_cluster_")
        atexit.register(shutil.rmtree, remote_cluster.status_dir, ignore_errors=True)
        remote_cluster.write_head_token()
    ram_model_dir = os.path.join(project_run_dir(project_dir), RAM_MODEL_DIR_NAME)
    if not dry_run:
        os.makedirs(ram_model_dir, exist_ok=True)
    filters = enb.parallel._cluster.filters_json(nodes)
    extra_args = (["-e", f"{enb.parallel._ray.CLUSTER_FILTERS_VARIABLE}={filters}"] if filters else [])
    if definition.head.cpu_limit:
        extra_args += ["-e", f"{enb.parallel._ray.CLUSTER_HEAD_CPUS_VARIABLE}={definition.head.cpu_limit}"]
    # The head is not one of the `nodes` started through ssh: its ram_floor goes with theirs
    ram_floors = enb.parallel._cluster.ram_floors_json([definition.head, *nodes])
    if ram_floors:
        extra_args += ["-e", f"{enb.parallel._ray.CLUSTER_RAM_FLOORS_VARIABLE}={ram_floors}"]
    extra_args += ["--network=host", "-e", f"{enb.parallel._ray.CLUSTER_HEAD_IP_VARIABLE}={remote_cluster.head_ip}",
                  "-e", f"{enb.parallel._ray.CLUSTER_NODES_VARIABLE}={len(nodes)}",
                  "-e", f"{enb.parallel._ray.CLUSTER_NODES_FILE_VARIABLE}="
                        f"{enb.parallel._cluster.STATUS_DIR_IN_CONTAINER}/{enb.parallel._cluster.NODES_FILE_NAME}",
                  "-v", f"{remote_cluster.status_dir}:{enb.parallel._cluster.STATUS_DIR_IN_CONTAINER}",
                  # What the nodes learn of the RAM that rows need is kept with the container definition (`enb clean` removes it)
                  "-v", f"{ram_model_dir}:{enb.tables._ram_cache.DIR_IN_CONTAINER}",
                  "-e", f"{enb.tables._ram_cache.RAM_MODEL_DIR_VARIABLE}={enb.tables._ram_cache.DIR_IN_CONTAINER}",
                  *remote_cluster.head_options(),
                  "-v", f"{cluster_csv}:{cluster_csv}:ro"]
    return remote_cluster, extra_args


def _check_cluster(remote_cluster: enb.parallel._cluster.Cluster, box: _runbox.RunBox) -> bool:
    """Before the first stage, check the nodes of the cluster. The nodes that do not answer are noted in the `box`
    (and logged as warnings if it is not shown). Return False, after telling what is wrong, if a node answers but is
    set up wrong."""
    enb.logger.debug("enb run: checking the nodes of the cluster")
    wrong = remote_cluster.check_nodes()
    notes = {}
    for ip, (state, message) in remote_cluster.absent.items():
        address = next(node.address for node in remote_cluster.nodes if node.node_ip == ip)
        notes[address] = f"does not answer ({' '.join(message.split())}): the run starts without it, and it is tried " \
                         "again while the stages run"
    hardware = _runbox.probe_nodes(remote_cluster, absent=notes)
    box.update(notes=notes, hardware=hardware)
    box.finish()
    if not box.shown:
        for address, note in notes.items():
            enb.logger.warn(f"enb cluster: {address} {note}.")
    if notes:
        enb.logger.debug(enb.parallel._cluster.ufw_message(remote_cluster.nodes, remote_cluster.ray_port,
                                                           remote_cluster.ray_port_count))
    for node, message in wrong:
        enb.logger.error(f"enb cluster: the node {node.address} is set up wrong:\n{message}")
    if wrong:
        enb.logger.error(f"enb run: nothing was run. Fix {', '.join(node.address for node, _ in wrong)} (or remove "
                         "it from the cluster file) and run `enb run` again.")
    return not wrong


def _call_with_cluster(command: Sequence[str], project_dir: str,
                       remote_cluster: enb.parallel._cluster.Cluster) -> int:
    """Run the command of a stage, with the remote nodes of the cluster joining its ray head while it runs."""
    remote_cluster.start_when_head_is_up()
    try:
        return subprocess.call(command, cwd=project_dir)
    finally:
        remote_cluster.stop()


def run_project(selector: str | None = None, project_dir: str = ".", engine: str | None = None, dry_run: bool = False,
                script_args: Iterable[str] = (), engine_opts: Sequence[str] = (),
                symlink_depth: int | None = None) -> int:
    """Run the selected stages of the project in the container. Return the exit status.
    script_args are passed to the script of every selected stage; engine_opts are extra options
    appended to `<engine> run` (e.g. ["--shm-size=8g"]). symlink_depth is passed to
    :func:`symlink_mounts` (None uses DEFAULT_SYMLINK_SCAN_DEPTH)."""
    symlink_depth = symlink_depth if symlink_depth is not None else DEFAULT_SYMLINK_SCAN_DEPTH
    script_args = [a for a in script_args]
    if script_args and script_args[0] == "--":
        script_args = script_args[1:]
    project_dir = os.path.abspath(project_dir)
    try:
        stages = select_stages(list_stages(project_dir), selector)
    except ValueError as error:  # mixed stage names, or a selector that matches nothing
        enb.logger.error(str(error))
        return 1
    if not stages:
        enb.logger.error(f"No stage scripts (s<x.y>_*.py or stage<x.y>_*.py) found in {project_dir}")
        return 1
    created = create_container_definition(project_dir)
    run_notes = []
    if not created:
        refresh_enb_source(project_dir, run_notes)
    found_engine = find_engine(engine)
    if created and not dry_run:
        discard_previous_build(found_engine, project_dir)
    if found_engine is None and not dry_run:
        requirements = manual_requirements(project_dir)
        raise RuntimeError(
            "Neither podman nor docker was found. Install one of them and make sure it is in the PATH "
            "(or set ENB_CONTAINER_ENGINE), or run the stage scripts manually from the project dir "
            "with the following requirements:\n"
            + (requirements or "(no container definition is available to list them)"))
    gpu_message = gpu_args(found_engine or engine or "podman", engine_opts)[1]
    if gpu_message:
        enb.logger.warn(gpu_message)
    memory_message = memory_args(found_engine or engine or "podman", engine_opts)[1]
    if memory_message:
        enb.logger.warn(memory_message)
    sync_project_dependencies(project_dir)
    remote_cluster, mounts, extra_args = None, None, ()
    cluster_csv = enb.parallel._cluster.cluster_csv_path(script_args)
    if not cluster_csv:
        cluster_csv, problem = stages_cluster_csv(project_dir, [name for _, name in stages])
        if cluster_csv:
            script_args = [*script_args, "--ssh_cluster_csv_path", cluster_csv]
        if problem:
            enb.logger.warn(problem)
    if not cluster_csv and enb.config.options.ssh_cluster_csv_path \
            and os.path.samefile(project_dir, os.getcwd()):
        # Selected in an enb.ini (or the like) read by this enb process, whose working dir is the project: it is
        # relative to it. The scripts get the absolute path, which may be outside of the project
        cluster_csv = os.path.abspath(enb.config.options.ssh_cluster_csv_path)
        script_args = [*script_args, "--ssh_cluster_csv_path", cluster_csv]
    if cluster_csv:
        script_args = enb.parallel._cluster.absolute_cluster_option(script_args)
        mounts = symlink_mounts(project_dir, max_depth=symlink_depth)
        remote_cluster, extra_args = _create_cluster(cluster_csv, script_args, found_engine or engine or "podman",
                                                     project_dir, mounts, dry_run)
    # The stages whose own .ini file (named as their script) selects no cluster use only this computer: the nodes do not
    # join them, so none of their CPUs is used
    no_cluster = [name for _, name in stages if remote_cluster is not None and enb.parallel._cluster.stage_selects_no_cluster(
        enb.config.aini.stage_ini_path(project_dir, name))]
    commands = run_commands(project_dir, stages, found_engine or engine or "podman", script_args, engine_opts,
                            symlink_depth=symlink_depth, mounts=mounts, extra_args=extra_args, no_cluster=no_cluster)
    stage_names = [name for _, name in stages]
    # One screen for the whole run: taken before the first stage and given back when everything ended
    screen = None
    if not dry_run and hosted.HostScreen.wanted():
        screen = hosted.HostScreen(os.path.join(project_dir, ".enb"))
    box = _runbox.RunBox(", ".join(name.removesuffix(".py") for name in stage_names),
                         _runbox.node_data(remote_cluster), hosted=screen is not None)
    if dry_run:
        box.shown = False
        for note in run_notes:
            enb.logger.verbose(f"enb run: {note}")
    else:
        if screen is not None and not screen.enter():
            screen, box.hosted = None, False
        box.start()
        for note in run_notes:
            box.say(note)
    stage_times = {}  # script -> seconds that it took, of the stages that finished
    run_started = time.time()
    try:
        for index, command in enumerate(commands):
            if dry_run:
                print("+ " + shlex.join(command))
                if remote_cluster is not None and index == 0:
                    for line in remote_cluster.dry_run_commands():
                        print("+ " + line)
                    for line in enb.parallel._cluster.filter_summary(remote_cluster.nodes):
                        print(line)
                    print("\n" + enb.parallel._cluster.ufw_message(remote_cluster.nodes, remote_cluster.ray_port,
                                                          remote_cluster.ray_port_count) + "\n")
                sys.stdout.flush()
                continue
            # Only the image build is captured; the stages run with the terminal attached, untouched
            if index == 0:
                if build_is_up_to_date(found_engine, project_dir):
                    box.update(container=f"up to date (no change in the Containerfile or {DEPENDENCIES_FILE_NAME})")
                    continue
                previous_image_id = image_id(found_engine, image_name(project_dir))
                status = run_build(command, project_dir, box)
                if status == 0:
                    write_build_hash(project_dir)
                    remove_replaced_image(found_engine, previous_image_id, image_name(project_dir))
            else:
                enb.logger.debug(f"enb run: running {stage_names[index - 1]}")
                if index == 1 and remote_cluster is not None and not _check_cluster(remote_cluster, box):
                    return 1
                # Between here and the first thing that the stage writes, the container starts and enb is imported
                box.say(f"starting {stage_names[index - 1]} in the container...")
                box.finish()  # from here on the stage writes to the terminal
                # The stage learns how long the previous ones took, and when it started
                started = time.time()
                command = [*command[:2], *timing_variables(stage_times, started, run_started),
                           *(["-e", f"{hosted.VARIABLE}=/work/.enb/{hosted.TRANSCRIPT_NAME}"] if screen else []),
                           *command[2:]]
                if remote_cluster is None or stage_names[index - 1] in no_cluster:
                    if screen is None or hosted.imports_enb(os.path.join(project_dir, stages[index - 1][1])):
                        status = subprocess.call(command, cwd=project_dir)
                    else:
                        status = screen.run(command, project_dir)
                else:
                    status = _call_with_cluster(command, project_dir, remote_cluster)
                stage_times[stages[index - 1][1]] = time.time() - started
                if status != 0:
                    enb.logger.error(f"enb run: {stage_names[index - 1]} failed (status {status})")
            if status != 0:
                box.finish()
                if created:
                    enb.logger.error(FIRST_RUN_MESSAGE.format(run=project_run_dir(project_dir),
                                                              deps=DEPENDENCIES_FILE_NAME, cont=CONTAINER_FILE_NAME))
                return status
        if not dry_run:
            enb.logger.debug(f"enb run: finished ({', '.join(stage_names)})")
            if enb.config.options.run_reports and not build_run_reports(project_dir, stages, stage_times, screen):
                return 1
        return 0
    finally:
        box.finish()
        if screen is not None:
            screen.leave()


def _manifest_from_stages(project_dir: str, stages: Sequence[tuple[Any, str]]) -> dict[str, Any] | None:
    """What the stages told about their plots and tables (see MANIFESTS_FOLDER), merged, with the paths as the host sees
    them; None if no stage wrote it (they are then found with enb.reports.collect_manifest)."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    manifests = []
    for _, script in stages:
        path = os.path.join(project_dir, MANIFESTS_FOLDER, script + ".json")
        try:
            with open(path, encoding="utf-8") as file:
                text = file.read()
        except OSError:
            continue
        # the stage saw the project as /work
        text = text.replace(json.dumps("/work")[1:-1] + "/", json.dumps(project_dir)[1:-1] + "/")
        try:
            manifest = json.loads(text)
        except ValueError:
            continue
        if manifest.get("plots"):
            manifests.append(manifest)
    if not manifests:
        return None
    merged = enb.reports._merge_manifests(manifests)  # pylint: disable=protected-access
    merged["project"], merged["project_root"] = os.path.basename(os.path.abspath(project_dir)), os.path.abspath(project_dir)
    return merged  # (the stages saw the project as /work: neither its name nor its root is theirs)


def build_run_reports(project_dir: str, stages: Sequence[tuple[Any, str]], stage_times: Mapping[str, float],
                      screen: hosted.HostScreen | None = None) -> bool:
    """Build the reports of the project at the end of `enb run`, in a box of their own: the stages (all done) and, under them,
    a row for each report with a bar and the path of the file that it rendered. The reports that are up to date are only
    shown. Return False if some report failed."""
    import enb.reports  # pylint: disable=import-outside-toplevel
    names = enb.reports.run_report_names(project_dir)
    if not names:
        return True
    every_stage = list_stages(project_dir)  # the plots of the stages that this run did not run are in the reports too
    manifest = _manifest_from_stages(project_dir, every_stage)
    if manifest is None:
        messages: list[str] = []
        manifest = enb.reports.collect_manifest(project_dir, [name for _, name in every_stage], messages=messages)
        for message in messages:
            enb.logger.verbose(f"enb run: {message}")
    done = [dict(label=stage_label(name) or str(number), state="done", seconds=stage_times.get(name),
                 name=stage_title(name), description=None, fraction=1.0) for number, name in stages]
    box = _runbox.ReportsBox(project_dir, done, names, hosted=screen is not None)
    if screen is not None:
        screen.clear()
    box.start()
    try:
        results = enb.reports.build_reports(project_dir, manifest, names, on_event=box.event)
    finally:
        box.finish()
        if screen is not None:
            screen.leave()  # the box stays in the terminal, after the log of the stages
            if box.shown:
                box.write()
    for result in results:
        if not box.shown:  # the box that says it is shown from -v
            enb.logger.message(f"enb run: report {result.name}: " + (", ".join(os.path.relpath(p, project_dir) for p in result.pdfs)
                                                                  or result.status) + (" (up to date)" if result.status == "up to date" else ""))
        for message in result.messages:
            if not result.ok:
                enb.logger.error(f"enb run: report {result.name}: {message}")
            else:
                enb.logger.debug(f"enb run: report {result.name}: {message}")
    return all(result.ok for result in results)
