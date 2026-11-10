#!/usr/bin/env python3
"""Implementation of the `enb run` command.

`enb run [stage]` runs the stage scripts `s<x.y>_*.py` of the project, ordered by the number x.y
(as a float), inside the container defined in `run/`. The container installs the enb version that
created it, and the pinned versions of its dependencies, so that results are reproducible.
The first time, if `run/` has no container definition, `enb run` creates it (`run/Containerfile` and
`run/dependencies.txt`) and tells the user to list the Python packages the stage scripts need in
`run/dependencies.txt`.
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
import subprocess
import sys
import urllib.parse
import urllib.request

import enb

RUN_DIR_NAME = "run"
CONTAINER_FILE_NAME = "Containerfile"
DEPENDENCIES_FILE_NAME = "dependencies.txt"
ENB_SOURCE_DIR_NAME = "enb_src"
FIRST_RUN_MESSAGE = (
    "\nenb run: no container definition found, so a default one was created in {run}/ ({cont}, {deps}).\n"
    "  >> If your stage scripts import packages other than enb's own dependencies, add them to\n"
    "  >> {run}/{deps} (one pip requirement per line, e.g. `tifffile==2026.10.15`).\n"
    "  >> The container is rebuilt on every `enb run`, so the change is picked up the next time.\n")
STAGE_RE = re.compile(r"^s(\d+(?:\.\d+)?)_.+\.py$")
STAGE_NUMBER_RE = re.compile(r"^\d+(?:\.\d+)?$")

def _write_if_missing(path, content, executable=False):
    """Write content (str or bytes) unless path exists. Return True if it was written."""
    if os.path.exists(path):
        enb.logger.debug(f"Keeping existing {path}")
        return False
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb" if isinstance(content, bytes) else "w") as output_file:
        output_file.write(content)
    if executable:
        os.chmod(path, 0o755)
    enb.logger.debug(f"Created {path}")
    return True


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


def merge_dependencies(enb_lines, project_text):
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
    run/enb_src with a copy of it. Existing Containerfile and dependencies.txt are kept.
    Return True if the container definition was created now, False if it already existed."""
    run_dir = os.path.join(os.path.abspath(target_dir), RUN_DIR_NAME)
    if os.path.isfile(os.path.join(run_dir, CONTAINER_FILE_NAME)):
        return False
    os.makedirs(run_dir, exist_ok=True)
    info = _enb_install_info()

    if info["mode"] == "source":
        requirements = _requirements_from_setup(info["source_root"])
        _copy_enb_source(info["source_root"], os.path.join(run_dir, ENB_SOURCE_DIR_NAME))
        install_lines = (f"COPY {ENB_SOURCE_DIR_NAME} /opt/enb_src\n"
                         f"RUN pip install --no-cache-dir --no-deps "
                         f"{'-e ' if info['editable'] else ''}/opt/enb_src\n"
                         f"RUN chmod -R a+rX /opt/enb_src\n")
        enb.logger.debug(f"Copied the enb source from {info['source_root']} into {os.path.join(run_dir, ENB_SOURCE_DIR_NAME)}")
    else:
        dist_requires = importlib.metadata.distribution("enb").requires \
            if info["mode"] in ("pypi", "vcs") and _dist_installed() else None
        requirements = [r for r in (dist_requires or []) if "extra ==" not in r]
        install_lines = f"RUN pip install --no-cache-dir --no-deps '{info['requirement']}'\n"

    project_dependencies = os.path.join(os.path.abspath(target_dir), DEPENDENCIES_FILE_NAME)
    dependency_lines = pinned_dependencies(requirements)
    header = ("# Pinned pip dependencies of enb (versions installed when this file was created).\n"
              "# ADD THE PYTHON PACKAGES REQUIRED BY YOUR STAGE SCRIPTS BELOW (one pip requirement per line,\n"
              "# pinned, e.g. tifffile==2026.10.15). The container installs them before enb.\n")
    from_project = os.path.isfile(project_dependencies)
    if from_project:
        with open(project_dependencies) as project_file:
            dependency_lines = merge_dependencies(dependency_lines, project_file.read())
        header = ("# Pinned pip dependencies of enb (versions installed when this file was created), followed by\n"
                  f"# the contents of the project's {DEPENDENCIES_FILE_NAME} (copied when this file was created;\n"
                  "# edit THIS file from now on, `enb run` does not copy it again).\n")
    _write_if_missing(os.path.join(run_dir, DEPENDENCIES_FILE_NAME), header + "\n".join(dependency_lines) + "\n")
    python_version = f"{sys.version_info.major}.{sys.version_info.minor}"
    _write_if_missing(os.path.join(run_dir, CONTAINER_FILE_NAME),
                      f"# Container used by `enb run`. Edit {DEPENDENCIES_FILE_NAME} to add packages.\n"
                      f"FROM python:{python_version}-slim\n"
                      f"COPY {DEPENDENCIES_FILE_NAME} /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"RUN pip install --no-cache-dir -r /tmp/{DEPENDENCIES_FILE_NAME}\n"
                      f"{install_lines}"
                      f"ENV PYTHONUNBUFFERED=1\n"
                      f"WORKDIR /work\n")
    if from_project:
        enb.logger.verbose(f"\nenb run: no container definition found, so one was created in {RUN_DIR_NAME}/ with the pip "
              f"dependencies of enb plus those of {DEPENDENCIES_FILE_NAME} in the project dir (copied now; "
              f"to change them, edit {RUN_DIR_NAME}/{DEPENDENCIES_FILE_NAME}).\n")
    else:
        enb.logger.verbose(FIRST_RUN_MESSAGE.format(run=RUN_DIR_NAME, deps=DEPENDENCIES_FILE_NAME,
                                                    cont=CONTAINER_FILE_NAME))
    return True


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


MAX_SYMLINK_MOUNTS = 256
# Fraction of the host RAM passed as --shm-size to the container (a ceiling, used on demand)
SHM_RAM_FRACTION = 0.9
CONTAINER_PROJECT_DIR = "/work"
#: Container paths that a mount must never shadow.
FORBIDDEN_MOUNT_ROOTS = ("/usr", "/bin", "/sbin", "/lib", "/lib64", "/etc", "/proc", "/sys", "/dev", "/opt/enb_src")
SKIPPED_SCAN_DIRS = (RUN_DIR_NAME, ".git", "__pycache__")


def _is_inside(path, directory):
    return path == directory or path.startswith(directory.rstrip(os.sep) + os.sep)


def symlink_mounts(project_dir):
    """Return the list of (host_path, container_path) bind mounts needed so that every symlink under project_dir
    (searched recursively, not following symlinks; `run/`, `.git` and `__pycache__` are skipped) works inside the
    container, where the project is mounted at /work.

    For each symlink, the text of the link is resolved as it would be inside the container (relative to the
    container location of the link). If the result is inside the project there is nothing to do; otherwise the
    real host file or directory (chains of links are fully resolved on the host) is mounted at exactly that
    container path. Mounts nested in another mount are dropped. Links found inside the mounted external trees
    are not followed (they are outside the project, and scanning them could mean walking terabytes).

    Raise ValueError if more than MAX_SYMLINK_MOUNTS mounts are needed, if two links need different host paths
    at the same container path, or if a mount would shadow a system path. External links whose target does not
    exist are reported and skipped.
    """
    project_dir = os.path.realpath(project_dir)
    mounts = {}
    dangling = []

    def container_path(host_path):
        return CONTAINER_PROJECT_DIR + os.sep + os.path.relpath(host_path, project_dir) \
            if _is_inside(host_path, project_dir) else host_path

    def follow(link_host, link_container):
        """Resolve the link whose host location is link_host and container location link_container."""
        text = os.readlink(link_host)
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

    for root, dirnames, filenames in os.walk(project_dir):
        dirnames[:] = [d for d in dirnames if d not in SKIPPED_SCAN_DIRS[1:]
                       and not (root == project_dir and d == RUN_DIR_NAME)]
        for name in dirnames + filenames:
            path = os.path.join(root, name)
            if os.path.islink(path):
                follow(path, container_path(path))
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


def short(text, width=MAX_STEP_LINE):
    text = " ".join(text.split())
    return text if len(text) <= width else text[:width - 3] + "..."


def run_build(command, cwd):
    """Run the image build command, reporting through enb.logger: a `verbose` message when the build starts and another when
    the container is ready, and all the output of the build, including one short message per build step
    (`STEP n/m: ...`) and the podman, pip, apt and harmless runc warning lines, at the `debug` level, and, if the build fails, the status and the output of the build (minus HARMLESS_BUILD_OUTPUT_RE)
    as `error` messages (unless the `debug` level already showed it). Return the exit status."""
    captured = []
    enb.logger.verbose("enb run: building the container")
    with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, errors="replace", bufsize=1) as process:
        for line in process.stdout:
            text = line.rstrip("\n")
            match = STEP_RE.match(text.strip())
            if match:
                enb.logger.debug(f"enb run: building the container, step {match.group(1)}/{match.group(2)}: "
                                 f"{short(match.group(3), 70)}")
            else:
                enb.logger.debug(text)
            if not HARMLESS_BUILD_OUTPUT_RE.search(line):
                captured.append(line)
        status = process.wait()
    if status != 0:
        if not enb.logger.debug_active:
            enb.logger.error("".join(captured).rstrip("\n"))
        enb.logger.error(f"enb run: building the container failed (status {status})")
    else:
        enb.logger.verbose("enb run: the container is ready")
    return status


def host_ram_bytes():
    """Return the total RAM of the host in bytes, or None if it cannot be determined."""
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def default_shm_size_args(engine_opts=()):
    """Return the --shm-size argument for `<engine> run`: 90% of the host RAM, which is only a ceiling
    (/dev/shm is RAM-backed and used on demand). The container engines default to 64 MB, too small for
    the row context of big tables. Return [] if the user's engine options already set --shm-size
    (theirs wins) or the host RAM is unknown."""
    if any(o == "--shm-size" or o.startswith("--shm-size=") for o in engine_opts):
        return []
    ram = host_ram_bytes()
    return [f"--shm-size={int(ram * SHM_RAM_FRACTION)}"] if ram else []


NVIDIA_CDI_SPECS = ("/run/cdi/nvidia.yaml", "/etc/cdi/nvidia.yaml")
NVIDIA_DEVICE = "/dev/nvidia0"
NVIDIA_TOOLKIT_MESSAGE = (
    "An NVIDIA GPU was found (" + NVIDIA_DEVICE + ") but the NVIDIA container toolkit is not set up, so the container "
    "will not see the GPU. Install it once on the host (Debian/Ubuntu, with the NVIDIA CUDA repository configured): "
    "`sudo apt install nvidia-container-toolkit`. Its systemd units then write the CDI spec "
    "/run/cdi/nvidia.yaml (podman); for docker also run `sudo nvidia-ctk runtime configure --runtime=docker` "
    "and restart docker. See the enb agent guide, section on GPUs.")


def gpu_args(engine, engine_opts=()):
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


def run_commands(project_dir, stages, engine, script_args=(), engine_opts=()):
    """Return the list of commands (argument lists) that build the image and run each stage,
    passing script_args to every stage script. engine_opts are extra options of `<engine> run`."""
    engine_opts = list(engine_opts)
    project_dir = os.path.abspath(project_dir)
    run_dir = os.path.join(project_dir, RUN_DIR_NAME)
    image = image_name(project_dir)
    commands = [[engine, "build", "-t", image, "-f", os.path.join(run_dir, CONTAINER_FILE_NAME), run_dir]]
    user_args = ["--userns=keep-id"] if os.path.basename(engine) == "podman" \
        else ["--user", f"{os.getuid()}:{os.getgid()}"]
    # A pseudo-terminal (when we have one) makes the stage output, including progress bars, appear in real time
    tty_args = (["-i"] if sys.stdin.isatty() else []) + (["-t"] if sys.stdout.isatty() else [])
    # Symlinks to data outside the project (the recommended way to provide datasets) are mounted where the link points
    link_args = [a for host, cont in symlink_mounts(project_dir) for a in ("-v", f"{host}:{cont}")]
    for _, script in stages:
        commands.append([engine, "run", "--rm", *tty_args, "-e", "PYTHONUNBUFFERED=1", *user_args,
                         *default_shm_size_args(engine_opts), *gpu_args(engine, engine_opts)[0], *engine_opts, "-v", f"{project_dir}:/work", *link_args,
                         "-w", "/work", image, "python", script, *script_args])
    return commands


def split_run_args(tokens):
    """Split the tokens following `enb run` into (engine, dry_run, stage, script_args, engine_opts).
    engine_opts is the list of extra container engine options given with --opts "<options>".
    The options of `enb run` itself (--engine, --dry-run, --opts) are only recognized before anything else.
    Then, if the next token does not start with '-', it is the stage selector. Everything else
    (including a leading `--`) is passed unchanged to the script of every selected stage."""
    tokens = list(tokens)
    engine, dry_run, engine_opts = None, False, []
    while tokens:
        if tokens[0] == "--dry-run":
            dry_run = True
            tokens.pop(0)
        elif tokens[0] == "--engine" and len(tokens) > 1:
            engine = tokens[1]
            tokens = tokens[2:]
        elif tokens[0].startswith("--engine="):
            engine = tokens.pop(0).split("=", 1)[1]
        elif tokens[0] == "--opts" and len(tokens) > 1:
            engine_opts += shlex.split(tokens[1])
            tokens = tokens[2:]
        elif tokens[0].startswith("--opts="):
            engine_opts += shlex.split(tokens.pop(0).split("=", 1)[1])
        else:
            break
    stage = tokens.pop(0) if tokens and not tokens[0].startswith("-") else None
    if tokens and tokens[0] == "--":
        tokens.pop(0)
    return engine, dry_run, stage, tokens, engine_opts


def run_project(selector=None, project_dir=".", engine=None, dry_run=False, script_args=(), engine_opts=()):
    """Run the selected stages of the project in the container. Return the exit status.
    script_args are passed to the script of every selected stage; engine_opts are extra options
    appended to `<engine> run` (e.g. ["--shm-size=8g"])."""
    script_args = [a for a in script_args]
    if script_args and script_args[0] == "--":
        script_args = script_args[1:]
    project_dir = os.path.abspath(project_dir)
    stages = select_stages(list_stages(project_dir), selector)
    if not stages:
        enb.logger.error(f"No stage scripts (s<x.y>_*.py) found in {project_dir}")
        return 1
    created = create_container_definition(project_dir)
    found_engine = find_engine(engine)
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
    commands = run_commands(project_dir, stages, found_engine or engine or "podman", script_args, engine_opts)
    stage_names = [name for _, name in stages]
    for index, command in enumerate(commands):
        if dry_run:
            print("+ " + shlex.join(command))
            sys.stdout.flush()
            continue
        # Only the image build is captured; the stages run with the terminal attached, untouched
        if index == 0:
            status = run_build(command, project_dir)
        else:
            enb.logger.verbose(f"enb run: running {stage_names[index - 1]}")
            status = subprocess.call(command, cwd=project_dir)
            if status != 0:
                enb.logger.error(f"enb run: {stage_names[index - 1]} failed (status {status})")
        if status != 0:
            if created:
                enb.logger.error(FIRST_RUN_MESSAGE.format(run=RUN_DIR_NAME, deps=DEPENDENCIES_FILE_NAME,
                                               cont=CONTAINER_FILE_NAME))
            return status
    if not dry_run:
        enb.logger.verbose(f"enb run: finished ({', '.join(stage_names)})")
    return 0
