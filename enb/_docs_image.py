#!/usr/bin/env python3
"""The container that builds the documents (LaTeX, pandoc) so that no experiment has to install them.

There is one image on the machine, `enb-docs:<hash>`, shared by all the projects; the hash is that of its Containerfile, so
the image is rebuilt only when what it installs changes. Its definition lives in the global configuration folder of enb
(`<user config dir>/docs/`, e.g. `~/.config/enb/docs/`), never in a project or a synced folder, and the image itself is in the
local storage of the container engine. A document is built by running a command in a container of that image with the
project folder mounted, so that the plots and tables are found where the report expects them.

Documents are built on the host if it has the tools (see `tools` in :func:`enb.reports.build_report`): this module is what
is used otherwise, or when asked for.
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/19"

import hashlib
import os
import subprocess
from typing import TYPE_CHECKING

import enb

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

#: Name of the image (the tag is the hash of the Containerfile)
IMAGE = "enb-docs"
#: What the image has: LaTeX (with the classes of the publishers and the bibliography tools), pandoc and poppler
CONTAINERFILE = """\
# Container that builds the documents of `enb report`: written by enb in {folder}.
# Its tag is the hash of this file: change it (e.g. to add a package) and the image is built again.
FROM debian:stable-slim
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \\
        texlive-latex-recommended texlive-latex-extra texlive-fonts-recommended texlive-fonts-extra \\
        texlive-publishers lmodern \\
        texlive-science texlive-bibtex-extra texlive-plain-generic texlive-lang-european \\
        latexmk biber pandoc poppler-utils librsvg2-bin make fontconfig ca-certificates \\
    && rm -rf /var/lib/apt/lists/*
WORKDIR /work
"""


class DocsImageError(RuntimeError):
    """The container engine or the image cannot be used. The message says what to do."""


def docs_folder() -> str:
    """Folder (in the global configuration of enb) with the definition of the image."""
    return os.path.join(enb.user_config_dir, "docs")


def containerfile_text() -> str:
    return CONTAINERFILE.format(folder=docs_folder())


def image_tag() -> str:
    """`enb-docs:<first 12 hex digits of the hash of the Containerfile>`."""
    return f"{IMAGE}:{hashlib.sha256(containerfile_text().encode()).hexdigest()[:12]}"


def find_engine() -> str | None:
    """The container engine of the machine ("podman" or "docker"), or None."""
    from enb._cli import project  # pylint: disable=import-outside-toplevel
    return project.find_engine()


def image_exists(engine: str, tag: str | None = None) -> bool:
    return subprocess.run([engine, "image", "inspect", tag or image_tag()], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, check=False).returncode == 0


def ensure_image(engine: str | None = None, say: Callable[[str], None] | None = None) -> tuple[str, str]:
    """`(engine, tag)` of the image, built now if it does not exist (it takes a few minutes and downloads about a gigabyte
    of packages, once per machine). DocsImageError if there is no container engine or the build fails."""
    say = say or (lambda text: None)
    engine = engine or find_engine()
    if engine is None:
        raise DocsImageError("no container engine (podman or docker) to build the documents in: install LaTeX and pandoc on "
                             "this machine instead (e.g. `sudo apt install latexmk texlive-latex-extra pandoc`)")
    tag = image_tag()
    if image_exists(engine, tag):
        return engine, tag
    folder = docs_folder()
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "Containerfile"), "w", encoding="utf-8") as file:
        file.write(containerfile_text())
    say(f"building the image {tag} of the documents with {engine} (once per machine; its definition is in {folder})")
    result = subprocess.run([engine, "build", "-t", tag, "-f", os.path.join(folder, "Containerfile"), folder],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", check=False)
    if result.returncode != 0:
        raise DocsImageError(f"{engine} could not build {tag}: " + "; ".join(result.stdout.strip().splitlines()[-4:]))
    remove_images(engine, keep=tag)  # the images that older definitions made are not needed any more
    return engine, tag


def run(argv: Sequence[str], project_root: str, workdir: str, engine: str | None = None, tag: str | None = None,
        timeout: float = 1800) -> subprocess.CompletedProcess:
    """Run the command `argv` in a container of the image, with `project_root` mounted at `/work` and `workdir` (a folder
    of the project) as the working directory. The files that it writes belong to the user."""
    if engine is None or tag is None:
        engine, tag = ensure_image(engine)
    project_root, workdir = os.path.abspath(project_root), os.path.abspath(workdir)
    relative = os.path.relpath(workdir, project_root)
    if relative.startswith(".."):
        raise DocsImageError(f"{workdir} is not inside the project {project_root}")
    # The project is mounted as it is: no `:Z`, which would relabel the whole project (with SELinux) for this container
    # alone and take it away from another one that runs at the same time (another report, or `enb run`)
    user = ["--userns=keep-id", "--security-opt", "label=disable"] if os.path.basename(engine) == "podman" \
        else (["--user", f"{os.getuid()}:{os.getgid()}"] if hasattr(os, "getuid") else [])
    command = [engine, "run", "--rm", *user, "-v", f"{project_root}:/work", "-w", os.path.join("/work", relative).replace(os.sep, "/"),
               "-e", "HOME=/tmp", tag, *argv]
    return subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout,
                          check=False)


def remove_images(engine: str | None = None, keep: str | None = None) -> list[str]:
    """Remove the images `enb-docs:*` of the machine except `keep`; return the tags that were removed."""
    engine = engine or find_engine()
    if engine is None:
        return []
    listing = subprocess.run([engine, "images", "--format", "{{.Repository}}:{{.Tag}}"], capture_output=True, text=True,
                             check=False).stdout.split()
    tags = [t for t in listing if (t.startswith(f"localhost/{IMAGE}:") or t.startswith(f"{IMAGE}:"))
            and not (keep and t.endswith(keep.split(":", 1)[1]))]
    for tag in tags:
        subprocess.run([engine, "rmi", tag], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return tags
