# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
# import os
# import sys
# sys.path.insert(0, os.path.abspath('.'))
import os
import sys
import zipfile
import glob
import shutil
import subprocess
import enb
sys.path.insert(0, os.path.realpath(os.path.join(os.path.abspath('..'), '..')))

# -- Project information -----------------------------------------------------

project = "Experiment Notebook (enb)"
version = f"v{enb.config.ini.get_key('enb', 'version')}"
release = version
copyright = f"2020-*, Miguel Hernández-Cabronero"
author = "Miguel Hernández-Cabronero, et al."

# The full version, including alpha/beta/rc tags
release = 'MIT License'


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    "sphinx.ext.intersphinx",
    "sphinx.ext.autodoc",
    "sphinx.ext.autosectionlabel",
    "sphinxcontrib.programoutput",
]

intersphinx_mapping = {
    'pandas': ('https://pandas.pydata.org/pandas-docs/dev', None),
    'ray': ('https://docs.ray.io/en/master/', None)
}

# Add any paths that contain templates here, relative to this directory.
templates_path = ['_templates']

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = []

def skip(app, what, name, obj, would_skip, options):
    if name.startswith("_") and not name in ("__init__",):
        return True
    if any(name == s for s in ("__doc__", "__dict__", "__module__")):
        return True

    return False

def scrub_local_paths(app, exception):
    """Do not publish the paths of the machine that built the documentation (e.g., the default values of attributes
    such as global_ini_path): the installation folder and the home folder are replaced in every html file."""
    if exception:
        return
    import os
    replacements = [(os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")),
                     "/path/to/enb"),
                    (os.path.expanduser("~"), "~")]
    for folder, _, names in os.walk(app.outdir):
        for name in names:
            if name.endswith((".html", ".js", ".txt", ".inv")) and not name.endswith(".inv"):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8", errors="surrogateescape") as file:
                    text = file.read()
                new_text = text
                for old, new in replacements:
                    new_text = new_text.replace(old, new)
                if new_text != text:
                    with open(path, "w", encoding="utf-8", errors="surrogateescape") as file:
                        file.write(new_text)


def setup(app):
    app.connect("autodoc-skip-member", skip)
    app.connect("build-finished", scrub_local_paths)

# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = 'sphinx_rtd_theme'
# Show the pages of every section in the navigation sidebar, not only those of the current one
html_theme_options = {"collapse_navigation": False, "navigation_depth": 3}

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ['_static']

html_css_files = [
    'css/enb-rtd.css',
]

html_js_files = [
    'js/enb-carousel.js',
    'js/enb-gallery.js',
]


#
html_context = {
    'display_github': True,
}

rst_prolog = """
:github_url: https://github.com/miguelinux314/experiment-notebook
"""

html_logo = "img/enb_logo_small.png"
html_show_sphinx = False
html_show_copyright = False

# pygments_style = "gruvbox-light"
pygments_style = "zenburn"

# Re-generate module autodoc
cwd = os.getcwd()
os.chdir(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
shutil.rmtree("doc/source/api/", ignore_errors=True)
invocation = "sphinx-apidoc -o doc/source/api enb"
status, output = subprocess.getstatusoutput(invocation)
if status != 0:
    raise Exception(f"Status = {status} != 0.\n"
                    f"Input=[{invocation}].\n"
                    f"Output=[{output}]")
# The docstrings of every package use the substitutions of tag_definition.rst
for _api_page in glob.glob("doc/source/api/enb*.rst"):
    with open(_api_page) as _page_file:
        _page = _page_file.read()
    with open(_api_page, "w") as _page_file:
        _page_file.write(".. include:: ../tag_definition.rst\n\n" + _page)
os.chdir(cwd)

# The skill file for AI agents is served at _static/enb_skill.md (a stable URL). Its only source is the agent-skill
# template plugin: refresh the copy here (test/test_agent_skill.py checks that both are identical).
_skill_source = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                             "enb", "plugins", "template_agent_skill", "enb_skill.md")
_skill_copy = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_static", "enb_skill.md")
with open(_skill_source, "rb") as _source_file:
    _skill_bytes = _source_file.read()
if not os.path.exists(_skill_copy) or open(_skill_copy, "rb").read() != _skill_bytes:
    with open(_skill_copy, "wb") as _copy_file:
        _copy_file.write(_skill_bytes)

# Generat ethe list of FileVersionTable instances
import enb
with open(os.path.join(os.path.dirname(__file__), "file_version_table.txt"), "w") as output_file:
    output_file.write("* ")
    output_file.write("\n* ".join(
        f":class:`{c.__module__}.{c.__name__}`: {c.__doc__.replace(chr(10), ' ')}"
        for c in sorted(enb.tools.get_all_subclasses(enb.datasets.FileVersionTable),
                        key=lambda cls:cls.__name__.lower())))
    output_file.write("\n")