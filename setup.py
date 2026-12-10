#!/usr/bin/env python3
"""Installation script for the enb library.

Adapted from
https://www.jeffknupp.com/blog/2013/08/16/open-sourcing-a-python-project-the-right-way/.

Refer to the user manual (https://miguelinux314.github.io/experiment-notebook)
for additional information on how to install this software.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2019/09/19"

import os
import importlib
import configparser
import glob
import subprocess
from setuptools import setup

setup_package_list = ["setuptools", "wheel"]

for module_name in setup_package_list:
    try:
        importlib.import_module(module_name)
    except (ModuleNotFoundError, ImportError) as ex:
        raise ModuleNotFoundError(
            f"\n\n{'@' * 80}\n"
            f"{'@' * 80}\n"
            "\n"
            f"Package {module_name} needs to be installed in your python environment "
            f"to be able to install enb.\n"
            f"The full list of pre-installation requirements is: "
            f"{', '.join(setup_package_list)}.\n\n"
            f"Please run `pip install {' '.join(setup_package_list)}` "
            f"before installing enb\n\n"
            f"{'@' * 80}\n"
            f"{'@' * 80}\n"
            "\n") from ex

#: Files under enb/ that are in the repository but are not distributed
NOT_DISTRIBUTED = ("test_all_codecs/persistence_test_all_codecs.py", "test_all_codecs/plots", "plugin_vvc/test_data")


def enb_files(root):
    """The files under root/enb to distribute, relative to root. In a git checkout they are the tracked ones, so that
    local files (e.g. third-party software installed in a plugin folder) are never packaged; otherwise (an sdist or
    an exported copy, which only has what was distributed) all of them."""
    try:
        files = subprocess.run(["git", "ls-files", "-z", "--", "enb"], cwd=root, capture_output=True, check=True,
                               text=True).stdout.split("\0")
    except (OSError, subprocess.CalledProcessError):
        files = []
    if "enb/__init__.py" not in files:
        files = [os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/")
                 for folder, _, names in os.walk(os.path.join(root, "enb"))
                 if os.path.basename(folder) != "__pycache__" for name in names if not name.endswith(".pyc")]
    return sorted(f for f in files if f and os.path.exists(os.path.join(root, f))
                  and not any(skipped in f for skipped in NOT_DISTRIBUTED))


def packages_and_data(files):
    """The packages of the files and, for each, its other files (with those of the subfolders that are not packages),
    as the `packages` and `package_data` arguments of setup()."""
    folders = {f.rsplit("/", 1)[0] for f in files if f.endswith("/__init__.py")}
    data = {}
    for f in files:
        folder = f.rsplit("/", 1)[0]
        if f.endswith(".py") and folder in folders:
            continue
        while folder not in folders:
            folder = folder.rsplit("/", 1)[0]
        data.setdefault(folder.replace("/", "."), []).append(glob.escape(f[len(folder) + 1:]))
    return sorted(folder.replace("/", ".") for folder in folders), data


# Read the configuration from ./enb/config/enb.ini, section "enb"
enb_options = configparser.ConfigParser()
enb_options.read(os.path.join(os.path.dirname(os.path.abspath(__file__)), "enb", "config", "enb.ini"))
enb_options = enb_options["enb"]

def main():
    here = os.path.dirname(os.path.abspath(__file__))
    PACKAGES, PACKAGE_DATA = packages_and_data(enb_files(here))
    with open("README.md", "r") as readme_file:
        setup(
            # Metadata about the project
            name=enb_options["name"],
            version=enb_options["version"],
            url=enb_options["url"],
            download_url=enb_options["download_url"],
            license=enb_options["license"],
            author=enb_options["author"],
            author_email=enb_options["author_email"],
            description=enb_options["description"],
            long_description=readme_file.read(),
            long_description_content_type="text/markdown",
            platforms=enb_options["platforms"],
            python_requires=enb_options["python_requires"],
            classifiers=[
                "Programming Language :: Python",
                f"Development Status :: {enb_options['development_status']}",
                "Natural Language :: English",
                "Environment :: Console",
                "Intended Audience :: Developers",
                f"License :: OSI Approved :: {enb_options['license']}",
                "Operating System :: OS Independent",
                "Programming Language :: Python :: 3",
                "Topic :: Scientific/Engineering",
            ],

            # UI
            entry_points={
                # Main CLI entry point
                "console_scripts": ["enb=enb.__main__:main"]
            },

            # Dependencies
            setup_requires=setup_package_list,

            install_requires=[
                "appdirs",
                "imageio",
                "jinja2",
                "matplotlib",
                "natsort",
                "numpngw",
                "numpy",
                "pandas>=2.1.0",
                "pyarrow",
                "pathos",
                "pdf2image",
                "psutil",
                "requests",
                "rich",
                "scipy",
            ],

            # What is installed (and put in the sdist): see enb_files()
            packages=PACKAGES,
            package_data=PACKAGE_DATA,
            include_package_data=False)


if __name__ == "__main__":
    main()
