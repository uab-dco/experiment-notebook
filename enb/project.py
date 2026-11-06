#!/usr/bin/env python3
"""Implementation of the `enb init` and `enb run` commands.

`enb init [dir]` prepares a folder as an enb project: dataset and persistence folders, a dummy sample,
a dummy stage script (`s0_analyze.py`) and a container definition in `run/`.

`enb run [stage]` runs the stage scripts `s<x.y>_*.py` of the project, ordered by the number x.y
(as a float), inside the container defined in `run/`. The container installs the enb version that
created it, and the pinned versions of its dependencies, so that results are reproducible.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/11/05"

import ast
import importlib.metadata
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import urllib.parse
import urllib.request

import enb

RUN_DIR_NAME = "run"
CONTAINER_FILE_NAME = "Containerfile"
DEPENDENCIES_FILE_NAME = "dependencies.txt"
ENB_SOURCE_DIR_NAME = "enb_src"
DUMMY_IMAGE_NAME = "dummy-u16be-1x64x64.raw"
STAGE_RE = re.compile(r"^s(\d+(?:\.\d+)?)_.+\.py$")
STAGE_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")

DUMMY_SCRIPT_NAME = "s0_analyze.py"
DUMMY_SCRIPT = '''#!/usr/bin/env python3
"""Stage 0: gather the basic properties (size, hash, ...) of every file in the dataset.

Stages are the scripts named s<x.y>_<name>.py. `enb run` runs them in the order given by x.y,
inside the container defined in run/. Run `enb run 0` (or `enb run s0_analyze.py`) to run only this one.
"""
import enb


def main():
    df = enb.sets.FilePropertiesTable().get_df()
    print(df.T)


if __name__ == "__main__":
    main()
'''


# ----------------------------------------------------------------------------------------------- init

def dummy_image_bytes(width=64, height=64):
    """Return the contents of a deterministic 16-bit big-endian image (a gradient plus a pattern)."""
    samples = [(x * 512 + y * 256 + ((x * y) % 17) * 40) % 65536
               for y in range(height) for x in range(width)]
    return struct.pack(f">{len(samples)}H", *samples)


def _write_if_missing(path, content, executable=False):
    """Write content (str or bytes) unless path exists. Return True if it was written."""
    if os.path.exists(path):
        print(f"Keeping existing {path}")
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb" if isinstance(content, bytes) else "w") as output_file:
        output_file.write(content)
    if executable:
        os.chmod(path, 0o755)
    print(f"Created {path}")
    return True


def init_project(target_dir="."):
    """Set up target_dir as an enb project (see module docstring). Existing files are never overwritten."""
    target_dir = os.path.abspath(target_dir)
    for dirname in (os.path.basename(enb.default_base_dataset_dir),
                    os.path.basename(enb.default_persistence_dir),
                    "analysis", "plots"):
        os.makedirs(os.path.join(target_dir, dirname), exist_ok=True)
    _write_if_missing(os.path.join(target_dir, os.path.basename(enb.default_base_dataset_dir), DUMMY_IMAGE_NAME),
                      dummy_image_bytes())
    _write_if_missing(os.path.join(target_dir, DUMMY_SCRIPT_NAME), DUMMY_SCRIPT, executable=True)
    create_container_definition(target_dir)
    return 0


# ----------------------------------------------------------------------------------- container files

def _enb_install_info():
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


def _requirements_from_setup(source_root):
    """Return the install_requires list of the setup.py of source_root."""
    with open(os.path.join(source_root, "setup.py")) as setup_file:
        text = setup_file.read()
    match = re.search(r"install_requires\s*=\s*(\[.*?\])", text, re.S)
    return ast.literal_eval(match.group(1)) if match else []


def pinned_dependencies(requirements):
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


def _copy_enb_source(source_root, destination):
    """Copy the files needed to install enb from source_root into destination."""
    shutil.rmtree(destination, ignore_errors=True)
    os.makedirs(destination)
    for name in ("setup.py", "pyproject.toml", "README.md", "MANIFEST.in", "LICENSE.txt"):
        if os.path.isfile(os.path.join(source_root, name)):
            shutil.copy2(os.path.join(source_root, name), destination)
    shutil.copytree(os.path.join(source_root, "enb"), os.path.join(destination, "enb"),
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def create_container_definition(target_dir="."):
    """Create run/Containerfile, run/dependencies.txt and, if enb is installed from source,
    run/enb_src with a copy of it. Existing Containerfile and dependencies.txt are kept."""
    run_dir = os.path.join(os.path.abspath(target_dir), RUN_DIR_NAME)
    os.makedirs(run_dir, exist_ok=True)
    info = _enb_install_info()

    if info["mode"] == "source":
        requirements = _requirements_from_setup(info["source_root"])
        _copy_enb_source(info["source_root"], os.path.join(run_dir, ENB_SOURCE_DIR_NAME))
        install_lines = (f"COPY {ENB_SOURCE_DIR_NAME} /opt/enb_src\n"
                         f"RUN pip install --no-cache-dir --no-deps "
                         f"{'-e ' if info['editable'] else ''}/opt/enb_src\n")
        print(f"Copied the enb source from {info['source_root']} into {os.path.join(run_dir, ENB_SOURCE_DIR_NAME)}")
    else:
        dist_requires = importlib.metadata.distribution("enb").requires \
            if info["mode"] in ("pypi", "vcs") and _dist_installed() else None
        requirements = [r for r in (dist_requires or []) if "extra ==" not in r]
        install_lines = f"RUN pip install --no-cache-dir --no-deps '{info['requirement']}'\n"

    _write_if_missing(os.path.join(run_dir, DEPENDENCIES_FILE_NAME),
                      "# Pinned pip dependencies of enb (versions installed when `enb init` was run).\n"
                      "# Add your own packages here; the container installs them before enb.\n"
                      + "\n".join(pinned_dependencies(requirements)) + "\n")
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    _write_if_missing(os.path.join(run_dir, CONTAINER_FILE_NAME),
                      f"# Container used by `enb run`. Edit {DEPENDENCIES_FILE_NAME} to add packages.\n"
                      f"FROM python:{python_version}-slim\n"
                      f"COPY {DEPENDENCIES_FILE_NAME} /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"RUN pip install --no-cache-dir -r /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"{install_lines}"
                      f"ENV PYTHONUNBUFFERED=1\n"
                      f"WORKDIR /work\n")
    return run_dir


def _dist_installed():
    try:
        importlib.metadata.distribution("enb")
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


# ------------------------------------------------------------------------------------------------ run

def list_stages(project_dir="."):
    """Return the list of (number, file name) of the stage scripts of project_dir, ordered by number
    (as a float) and then by name."""
    stages = []
    for name in os.listdir(project_dir):
        match = STAGE_RE.match(name)
        if match and os.path.isfile(os.path.join(project_dir, name)):
            stages.append((float(match.group(1)), name))
    return sorted(stages)


def select_stages(stages, selector=None):
    """Return the stages (see :func:`list_stages`) selected by selector: None for all of them,
    a number x.y, or a script name (with or without directory and `.py`)."""
    if selector is None:
        return stages
    if STAGE_NUMBER_RE.match(selector):
        selected = [s for s in stages if s[0] == float(selector)]
    else:
        base = os.path.basename(selector)
        base = base if base.endswith(".py") else base + ".py"
        selected = [s for s in stages if s[1] == base]
    if not selected:
        raise ValueError(f"No stage matches {selector!r}. Available: {', '.join(n for _, n in stages) or 'none'}")
    return selected


def find_engine(requested=None):
    """Return the container engine executable: requested, $ENB_CONTAINER_ENGINE, or the first of
    podman and docker found in the PATH. Return None if there is none."""
    for candidate in (requested, os.environ.get("ENB_CONTAINER_ENGINE"), "podman", "docker"):
        if candidate and shutil.which(candidate):
            return candidate
    return None


def manual_requirements(project_dir):
    """Return a text listing the requirements to run the stages without a container, as read from
    the container definition in project_dir/run (what is not available is omitted)."""
    run_dir = os.path.join(project_dir, RUN_DIR_NAME)
    lines = []
    try:
        with open(os.path.join(run_dir, CONTAINER_FILE_NAME)) as container_file:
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
        with open(os.path.join(run_dir, DEPENDENCIES_FILE_NAME)) as dependencies_file:
            packages = [l.strip() for l in dependencies_file if l.strip() and not l.startswith("#")]
        if packages:
            lines.append(f"- pip packages ({RUN_DIR_NAME}/{DEPENDENCIES_FILE_NAME}): " + ", ".join(packages))
    except OSError:
        pass
    return "\n".join(lines)


def image_name(project_dir):
    base = re.sub(r"[^a-z0-9_.-]+", "-", os.path.basename(os.path.abspath(project_dir)).lower()).strip("-.")
    return f"enb-run-{base or 'project'}"


def run_commands(project_dir, stages, engine, script_args=()):
    """Return the list of commands (argument lists) that build the image and run each stage,
    passing script_args to every stage script."""
    project_dir = os.path.abspath(project_dir)
    run_dir = os.path.join(project_dir, RUN_DIR_NAME)
    image = image_name(project_dir)
    commands = [[engine, "build", "-t", image, "-f", os.path.join(run_dir, CONTAINER_FILE_NAME), run_dir]]
    user_args = ["--userns=keep-id"] if os.path.basename(engine) == "podman" \
        else ["--user", f"{os.getuid()}:{os.getgid()}"]
    # A pseudo-terminal (when we have one) makes the stage output, including progress bars, appear in real time
    tty_args = (["-i"] if sys.stdin.isatty() else []) + (["-t"] if sys.stdout.isatty() else [])
    for _, script in stages:
        commands.append([engine, "run", "--rm", *tty_args, "-e", "PYTHONUNBUFFERED=1", *user_args, "-v", f"{project_dir}:/work",
                         "-w", "/work", image, "python", script, *script_args])
    return commands


def run_project(selector=None, project_dir=".", engine=None, dry_run=False, script_args=()):
    """Run the selected stages of the project in the container. Return the exit status.
    script_args are passed to the script of the selected stage (they require a selected stage)."""
    script_args = [a for a in script_args]
    if script_args and script_args[0] == "--":
        script_args = script_args[1:]
    if script_args and selector is None:
        raise ValueError("Extra arguments can only be passed to a selected stage: "
                         "use `enb run <stage> [args...]`.")
    project_dir = os.path.abspath(project_dir)
    stages = select_stages(list_stages(project_dir), selector)
    if not stages:
        print(f"No stage scripts (s<x.y>_*.py) found in {project_dir}")
        return 1
    if not os.path.isfile(os.path.join(project_dir, RUN_DIR_NAME, CONTAINER_FILE_NAME)):
        print(f"No {RUN_DIR_NAME}/{CONTAINER_FILE_NAME} found: creating the default container definition.")
        create_container_definition(project_dir)
    found_engine = find_engine(engine)
    if found_engine is None and not dry_run:
        requirements = manual_requirements(project_dir)
        raise RuntimeError(
            "Neither podman nor docker was found. Install one of them and make sure it is in the PATH "
            "(or set ENB_CONTAINER_ENGINE), or run the stage scripts manually from the project dir "
            "with the following requirements:\n"
            + (requirements or "(no container definition is available to list them)"))
    commands = run_commands(project_dir, stages, found_engine or engine or "podman", script_args)
    for command in commands:
        print("+ " + shlex.join(command))
        sys.stdout.flush()
        if dry_run:
            continue
        status = subprocess.call(command, cwd=project_dir)
        if status != 0:
            print(f"Command failed with status {status}")
            return status
    return 0
