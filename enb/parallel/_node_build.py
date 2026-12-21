#!/usr/bin/env python3
"""Build the image of the project in a node of a cluster (``image_source`` = ``build`` in the cluster CSV), instead of
sending the image of the head to it (see :mod:`enb.parallel._cluster`).

The node gets the versions of the head, it does not resolve them again: from the image that the head built, enb
reads the version of Python and of every package (``pip freeze``), and the digest of its base image. The node is then
sent only the build inputs: the Containerfile (with its base image given by that digest, and pip constrained to the
frozen versions), dependencies.txt, the list of constraints and the copy of enb, if any. Its own engine builds the
image, labelled with a hash of those inputs, so that nothing is built again while they do not change. The new image
takes the name of the project image only once its Python and package versions are found to be those of the head.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/14"

from typing import TYPE_CHECKING
import contextlib
import dataclasses
import hashlib
import io
import json
import os
import re
import shlex
import tarfile
import tempfile
import threading

import enb

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
    from enb.parallel._cluster import ClusterNode

#: Folder of the node (relative to the home of its user) where the build inputs are sent
BUILD_DIR = os.path.join(".config", "enb", "node_build")
#: Label of the images built in the nodes: a hash of everything they were built from
INPUTS_LABEL = "enb.node_build_inputs"
#: Tag of an image being built in a node: it only takes the name of the project image once its versions are checked
BUILDING_TAG = "enb-building"
#: Name, in the build inputs, of the file with the versions of the head that pip is constrained to
CONSTRAINTS_NAME = "enb_constraints.txt"
#: File (in the folder of the container definition of the project) where the versions of the head image are recorded
RECORD_NAME = "image_versions.json"
#: Seconds after which a build is given up (other commands are killed much sooner)
BUILD_TIMEOUT_SECONDS = 6 * 3600
#: Lines of the output of a failed build that are shown
OUTPUT_TAIL_LINES = 30
VERSIONS_MARKER = "ENB_IMAGE_VERSIONS="
#: Run inside an image to know what it has
VERSIONS_CODE = f"""\
import json, platform, re, subprocess, sys
from importlib.metadata import distributions
packages = {{}}
for dist in distributions():
    name = dist.metadata["Name"]
    if name:
        packages.setdefault(re.sub(r"[-_.]+", "-", name).lower(), dist.version)
freeze = subprocess.check_output([sys.executable, "-m", "pip", "freeze", "--all"], text=True,
                                 stderr=subprocess.DEVNULL).splitlines()
print({VERSIONS_MARKER!r} + json.dumps(dict(python=platform.python_version(), packages=packages, freeze=freeze)))
"""
FROM_RE = re.compile(r"^(?P<head>\s*FROM\s+(?:--\S+\s+)*)(?P<ref>\S+)(?P<tail>(?:\s+AS\s+(?P<alias>\S+))?\s*)$",
                     re.IGNORECASE)


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def version_command(engine: str, image: str) -> list[str]:
    """The command that prints what the image has (see parse_versions)."""
    return [engine, "run", "--rm", "--network=none", "--entrypoint", "python", image, "-c", VERSIONS_CODE]


def parse_versions(output: str) -> dict:
    """Return dict(python=..., packages={name: version}, freeze=[...]) from the output of version_command."""
    for line in output.splitlines():
        if line.startswith(VERSIONS_MARKER):
            return json.loads(line[len(VERSIONS_MARKER):])
    raise RuntimeError(f"Cannot read the versions of the image: {output.strip()}")


def constraint_lines(freeze: Iterable[str], packages: Mapping[str, str]) -> list[str]:
    """Return the constraints for pip that give the versions of `freeze` (the lines of `pip freeze`). enb is left
    out (it is installed from the copy of the head), as are editable installs. A package installed from a URL or a
    file (`name @ ...`) is constrained to its version: the build inputs say where to take it from, and pip would
    see the URL with the hash that `pip freeze` adds to it as a conflicting one."""
    constraints = []
    for line in freeze:
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        name = re.split(r"[=<>\[; @]", line, maxsplit=1)[0]
        if _canonical(name) == "enb":
            continue
        if re.search(r"\s@\s", line):
            line = f"{name}=={packages[_canonical(name)]}"
        constraints.append(line)
    return constraints


def differences(head: Mapping, node: Mapping) -> list[str]:
    """Return one line for Python and for each package whose version is not the same in both (ray first)."""
    lines = []
    if head["python"] != node["python"]:
        lines.append(f"python: {head['python']} in the head, {node['python']} in the node")
    names = sorted(set(head["packages"]) | set(node["packages"]), key=lambda name: (name != "ray", name))
    for name in names:
        in_head, in_node = head["packages"].get(name), node["packages"].get(name)
        if in_head != in_node:
            lines.append(f"{name}: {in_head or 'not installed'} in the head, {in_node or 'not installed'} in the node")
    return lines


# ---------------------------------------------------------------------------------------------- base images

def split_repository(reference: str) -> str:
    """The repository of an image reference, without its tag nor digest."""
    reference = reference.split("@", 1)[0]
    last = reference.rsplit("/", 1)[-1]
    return reference.rsplit(":", 1)[0] if ":" in last else reference


def qualified_repository(repository: str) -> str:
    """The repository with its registry, as docker understands it: `python` is `docker.io/library/python`."""
    first, _, rest = repository.partition("/")
    if not rest:
        return f"docker.io/library/{repository}"
    if first in ("docker.io", "index.docker.io"):
        return f"docker.io/{rest}" if "/" in rest else f"docker.io/library/{rest}"
    if "." in first or ":" in first or first == "localhost":
        return repository
    return f"docker.io/{repository}"


def _pick_digest(repository: str, repo_digests: Iterable[str]) -> str | None:
    """The `repository@digest` among the RepoDigests of an image that is of the repository, or None."""
    repo_digests = [d.partition("@") for d in repo_digests or []]
    for name, _, digest in repo_digests:
        if qualified_repository(name) == qualified_repository(repository):
            return f"{qualified_repository(repository)}@{digest}"
    if "/" not in repository:  # a short name that the engine of the head resolves to another registry
        for name, _, digest in repo_digests:
            if name.endswith("/" + repository):
                return f"{name}@{digest}"
    return None


def from_stages(containerfile: str) -> list[tuple[int, str, str | None]]:
    """Return (line number, image reference, alias) of every FROM of the Containerfile."""
    stages, continued = [], False
    for number, line in enumerate(containerfile.splitlines()):
        match = None if continued else FROM_RE.match(line)
        if match:
            stages.append((number, match.group("ref"), match.group("alias")))
        if not line.lstrip().startswith("#"):
            continued = line.rstrip().endswith("\\")
    return stages


def external_bases(containerfile: str) -> tuple[list[str], str]:
    """Return (references of the images that the Containerfile starts from, that of the final image)."""
    stages = from_stages(containerfile)
    if not stages:
        raise RuntimeError("The Containerfile has no FROM line.")
    aliases, references, final = {}, [], None
    for _, reference, alias in stages:
        if reference.lower() in aliases:  # an earlier stage
            final = aliases[reference.lower()]
        else:
            final = reference
            if reference != "scratch" and reference not in references:
                references.append(reference)
        if alias:
            aliases[alias.lower()] = final
    return references, final


def node_containerfile(containerfile: str, bases: Mapping[str, str]) -> str:
    """The Containerfile that the nodes build: the bases replaced as told, and pip constrained in every stage."""
    numbers = {number for number, _, _ in from_stages(containerfile)}
    lines = []
    for number, line in enumerate(containerfile.splitlines()):
        if number not in numbers:
            lines.append(line)
            continue
        match = FROM_RE.match(line)
        lines.append(match.group("head") + bases.get(match.group("ref"), match.group("ref")) + match.group("tail"))
        # An ARG, not an ENV: the variable is there while building, and not in the containers
        lines += [f"COPY {CONSTRAINTS_NAME} /opt/{CONSTRAINTS_NAME}",
                  f"ARG PIP_CONSTRAINT=/opt/{CONSTRAINTS_NAME}"]
    return "\n".join(lines) + "\n"


# ----------------------------------------------------------------------------------------- what the head has

@dataclasses.dataclass(frozen=True)
class BuildInputs:
    """What a node needs to build the image of the head."""
    containerfile: str
    constraints: str
    #: (name in the build context, path in the head) of the other files and folders
    files: tuple
    #: dict(python=..., packages={name: version}) of the head image
    versions: dict
    #: Hash of all of the above
    digest: str


class NodeBuild:
    """The build inputs for the nodes, taken (once) from the image that the head built from `context_dir`."""

    def __init__(self, local_engine: str, image: str, context_dir: str, record_path: str) -> None:
        self.local_engine = local_engine
        self.image = image
        self.context_dir = context_dir
        #: Where the versions of the head image are recorded
        self.record_path = record_path
        self._inputs = None
        self._lock = threading.Lock()

    def inputs(self) -> BuildInputs:
        """Return the BuildInputs, raising RuntimeError if they cannot be obtained."""
        with self._lock:
            if self._inputs is None:
                try:
                    self._inputs = self._make_inputs()
                except OSError as ex:
                    raise RuntimeError(f"Cannot prepare the build inputs for the nodes: {ex}") from ex
            return self._inputs

    def _engine(self, *args: str) -> tuple[int, str]:
        return enb.parallel._cluster.run([self.local_engine, *args])

    def _make_inputs(self) -> BuildInputs:
        with open(os.path.join(self.context_dir, "Containerfile"), encoding="utf-8") as containerfile_file:
            containerfile = containerfile_file.read()
        record = self._record(containerfile)
        constraints = "".join(line + "\n" for line in constraint_lines(record["freeze"], record["packages"]))
        final_containerfile = node_containerfile(containerfile, record["bases"])
        files = [("dependencies.txt", os.path.join(self.context_dir, "dependencies.txt"))]
        if "enb_src" in containerfile:
            files.append(("enb_src", os.path.join(self.context_dir, "enb_src")))
        versions = dict(python=record["python"], packages=record["packages"])

        digest = hashlib.sha256()
        for text in (final_containerfile, constraints, json.dumps(versions, sort_keys=True)):
            digest.update(text.encode() + b"\0")
        for name, path in files:
            paths = [path] if not os.path.isdir(path) else sorted(
                os.path.join(folder, file_name) for folder, _, file_names in os.walk(path) for file_name in file_names)
            for file_path in paths:
                with open(file_path, "rb") as input_file:
                    digest.update(f"{name}/{os.path.relpath(file_path, path)}\0".encode()
                                  + hashlib.sha256(input_file.read()).digest())
        return BuildInputs(final_containerfile, constraints, tuple(files), versions, digest.hexdigest())

    def _record(self, containerfile: str) -> dict:
        """What the head image has, as recorded in record_path (which is written if it is not of this image)."""
        status, output = self._engine("image", "inspect", "--format", "{{.Id}}", self.image)
        if status != 0:
            raise RuntimeError(f"The image {self.image} does not exist locally: {output.strip()}")
        image_id = output.strip().splitlines()[-1]
        try:
            with open(self.record_path, encoding="utf-8") as record_file:
                record = json.load(record_file)
            if record["image_id"] == image_id:
                return record
        except (OSError, ValueError, KeyError, TypeError):
            pass
        status, output = enb.parallel._cluster.run(version_command(self.local_engine, self.image))
        if status != 0:
            raise RuntimeError(f"Cannot read the versions of the image {self.image}: {output.strip()}")
        record = dict(image_id=image_id, bases=self._pinned_bases(containerfile), **parse_versions(output))
        with open(self.record_path, "w", encoding="utf-8") as record_file:
            json.dump(record, record_file, indent=1)
        return record

    def _inspect(self, name: str) -> dict | None:
        """dict(layers=..., digests=...) of a local image, or None."""
        template = '{"layers": {{json .RootFS.Layers}}, "digests": {{json .RepoDigests}}}'
        status, output = self._engine("image", "inspect", "--format", template, name)
        if status != 0:
            return None
        return next((json.loads(line) for line in output.splitlines() if line.startswith("{")), None)

    def _pinned_bases(self, containerfile: str) -> dict[str, str]:
        """{reference of a FROM line: the same image as repository@digest}, for those that can be told."""
        references, final = external_bases(containerfile)
        if "$" in final:
            raise RuntimeError(f"The image cannot be built in the nodes: the FROM line of the Containerfile uses a "
                               f"variable ({final}). Name the base image there.")
        bases = {}
        for reference in references:
            if "@" in reference or "$" in reference:
                continue
            if reference == final:
                bases[reference] = self._final_base(reference)
            else:  # of a build stage: not part of the final image, so take what the tag names now
                info = self._inspect(reference)
                digest = info and _pick_digest(split_repository(reference), info["digests"])
                if digest:
                    bases[reference] = digest
        return bases

    def _final_base(self, reference: str) -> str:
        """The repository@digest of the base image of the head image: a local image of that repository whose layers
        are the first ones of the head image (the tag may name a newer one by now, and docker may not even have it)."""
        head = self._inspect(self.image)
        repository = split_repository(reference)

        def digest_if_base(name: str) -> str | None:
            info = self._inspect(name)
            if not head or not info or not info["layers"] or head["layers"][:len(info["layers"])] != info["layers"]:
                return None
            return _pick_digest(repository, info["digests"])

        found = digest_if_base(reference)
        if not found:
            status, output = self._engine("images", "--no-trunc", "--format", "{{.ID}} {{.Repository}}")
            candidates = [line.split()[0] for line in output.splitlines()
                          if len(line.split()) == 2
                          and qualified_repository(line.split()[1]) == qualified_repository(repository)] \
                if status == 0 else []
            found = next(filter(None, map(digest_if_base, dict.fromkeys(candidates))), None)
        if not found:
            self._engine("pull", reference)
            found = digest_if_base(reference)
        if not found:
            raise RuntimeError(
                f"Cannot tell the registry digest of the base image of {self.image} ({reference}): the tag names "
                "another image since the head image was built, or it is a local image. Build the head image again "
                f"(remove {os.path.join(os.path.dirname(self.record_path), '.build.sha256')} and run `enb run`), or "
                "remove image_source=build from the cluster file.")
        return found


# -------------------------------------------------------------------------------------------- in the node

def _node_value(node: ClusterNode, image: str, template: str) -> str | None:
    """What `template` gives for an image of the node, or None if it has no such image (or no such value)."""
    cluster = enb.parallel._cluster
    status, output = cluster.run_ssh(node, cluster.remote_command(
        [node.engine, "image", "inspect", "--format", "enb_value=" + template, image]))
    if status != 0:
        return None
    return next((line.partition("=")[2].strip() or None
                 for line in output.splitlines() if line.startswith("enb_value=")), None)


def _image_label(node: ClusterNode, image: str) -> str | None:
    return _node_value(node, image, '{{index .Config.Labels "' + INPUTS_LABEL + '"}}')


def _image_id(node: ClusterNode, image: str) -> str | None:
    return _node_value(node, image, "{{.Id}}")


def _folder(image: str) -> str:
    """The folder of the node for the build inputs, as a part of a remote command."""
    return f'"$HOME"/{shlex.quote(os.path.join(BUILD_DIR, image))}'


def receive_command(image: str) -> str:
    """The command of the node that takes the build inputs (a tar.gz) from its standard input."""
    folder = _folder(image)
    return f"rm -rf {folder} && mkdir -p {folder} && tar -xzf - -C {folder}"


def build_command(node: ClusterNode, image: str, digest: str) -> str:
    """The command of the node that builds the image from the build inputs."""
    cluster = enb.parallel._cluster
    return cluster.remote_command(
        [node.engine, "build", "-t", f"{image}:{BUILDING_TAG}", "--label", f"{INPUTS_LABEL}={digest}",
         "-f", cluster.Raw(_folder(image) + "/Containerfile"), cluster.Raw(_folder(image))])


def write_archive(inputs: BuildInputs, path: str) -> None:
    """Write the tar.gz with the build inputs."""
    def normalize(member: tarfile.TarInfo) -> tarfile.TarInfo | None:
        if member.name.endswith(".pyc") or os.path.basename(member.name) == "__pycache__":
            return None
        member.uid = member.gid = 0
        member.uname = member.gname = ""
        member.mode = 0o755 if member.isdir() or member.mode & 0o100 else 0o644
        return member

    with tarfile.open(path, "w:gz", compresslevel=6) as archive:
        for name, text in (("Containerfile", inputs.containerfile), (CONSTRAINTS_NAME, inputs.constraints)):
            member = tarfile.TarInfo(name)
            member.size, member.mode = len(text.encode()), 0o644
            archive.addfile(member, io.BytesIO(text.encode()))
        for name, source in inputs.files:
            archive.add(source, arcname=name, filter=normalize)


def send_inputs(node: ClusterNode, inputs: BuildInputs, image: str, log: Callable[[str], None]) -> None:
    """Send the build inputs to the node."""
    cluster = enb.parallel._cluster
    with tempfile.TemporaryDirectory(prefix="enb_node_build_") as temporary_dir:
        archive_path = os.path.join(temporary_dir, "inputs.tar.gz")
        write_archive(inputs, archive_path)
        log(f"enb cluster: sending the build inputs of {image} to {node.address} "
            f"({os.path.getsize(archive_path) / 1e6:.1f} MB)")
        status, output = cluster.run(cluster.ssh_command(node, receive_command(image)),
                                     input_pipe_from=["cat", archive_path])
    if status != 0:
        raise RuntimeError(f"Cannot send the build inputs to {node.address} (status {status}): {output.strip()}")


@contextlib.contextmanager
def _long_command(seconds: float) -> Iterator[None]:
    """Let the commands of this thread run for `seconds` before they are killed."""
    context = enb.parallel._cluster._Commands.context
    previous, context.timeout = getattr(context, "timeout", None), seconds
    try:
        yield
    finally:
        context.timeout = previous


def has_current_image(node: ClusterNode, node_build: NodeBuild, image: str) -> bool:
    """True if the node has the project image built from the current inputs, so that `build_in_node` would build
    nothing."""
    return _image_label(node, image) == node_build.inputs().digest


def build_in_node(node: ClusterNode, node_build: NodeBuild, image: str,
                  log: Callable[[str], None] | None = None) -> bool:
    """Make sure the node has the project image, building it there with the versions of the head unless it has one
    built from the same inputs. Return True if the image of the node changed. Raise RuntimeError if the image cannot
    be built, or if it does not get the versions of the head (the previous image of the node is then kept)."""
    cluster = enb.parallel._cluster
    log = log or enb.logger.debug  # the progress box shows the state of each node
    inputs = node_build.inputs()
    if _image_label(node, image) == inputs.digest:
        return False
    previous_id = _image_id(node, image)
    building = f"{image}:{BUILDING_TAG}"
    stale_id = None
    # An image with other versions than the head's is left with this tag, and is not built again
    if _image_label(node, building) != inputs.digest:
        stale_id = _image_id(node, building)
        send_inputs(node, inputs, image, log)
        log(f"enb cluster: building the image {image} in {node.address} (the first time it can take long)")
        with _long_command(BUILD_TIMEOUT_SECONDS):
            status, output = cluster.run_ssh(node, build_command(node, image, inputs.digest))
        if status != 0:
            lines = [line for line in output.strip().splitlines() if line.strip()]
            raise RuntimeError(f"Cannot build the image in {node.address} (status {status}): "
                               f"{lines[-1] if lines else 'no output'}\nThe end of the build output:\n"
                               + "\n".join(lines[-OUTPUT_TAIL_LINES:]))
    status, output = cluster.run_ssh(node, cluster.remote_command(version_command(node.engine, building)))
    if status != 0:
        raise RuntimeError(f"Cannot read the versions of the image built in {node.address}: {output.strip()}")
    wrong = differences(inputs.versions, parse_versions(output))
    if wrong:
        raise RuntimeError(
            f"The image built in {node.address} does not have the versions of the head: {'; '.join(wrong)}. It is not "
            f"used. It stays in the node as {building}, and is not built again while the inputs do not change (to "
            f"force it, run `{node.engine} rmi {building}` there).")
    status, output = cluster.run_ssh(node, cluster.remote_command([node.engine, "tag", building, image]))
    if status != 0:
        raise RuntimeError(f"Cannot name the image built in {node.address}: {output.strip()}")
    cluster.run_ssh(node, cluster.remote_command([node.engine, "rmi", building]))  # only that name
    new_id = _image_id(node, image)
    for old_id in dict.fromkeys((previous_id, stale_id)):
        # The replaced images are left without a name and several GB big: remove them (not if in use)
        if old_id and old_id != new_id:
            cluster.run_ssh(node, cluster.remote_command([node.engine, "rmi", old_id]))
    cluster.run_ssh(node, f"rm -rf {_folder(image)}")
    return True


def dry_run_lines(node: ClusterNode, image: str, ssh_command: Callable[[ClusterNode, str], Sequence[str]]) -> list[str]:
    """The lines of `enb run --dry-run` for a node that builds the image."""
    return [f"# {node.address} builds the image itself, with the versions of the head's, unless it has it already",
            "# tar.gz of Containerfile, dependencies.txt, " + CONSTRAINTS_NAME + " and enb_src | "
            + shlex.join(ssh_command(node, receive_command(image))),
            shlex.join(ssh_command(node, build_command(node, image, "<hash of the inputs>")))]
