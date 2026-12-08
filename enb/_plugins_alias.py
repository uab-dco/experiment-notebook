"""`enb.plugins` is the former name of the package `enb.plugin`: it keeps working, as an alias of the very same modules
(`import enb.plugins`, `from enb.plugins import Plugin`, `import enb.plugins.installable`, ... give the objects of
`enb.plugin`, not copies of them)."""
import importlib
import importlib.abc
import importlib.util
import sys

OLD_NAME = "enb.plugins"
NEW_NAME = "enb.plugin"


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, new_name):
        self.new_name = new_name

    def create_module(self, spec):
        return importlib.import_module(self.new_name)

    def exec_module(self, module):
        pass  # already executed under its real name


class _AliasFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if not fullname.startswith(OLD_NAME + "."):
            return None
        new_name = NEW_NAME + fullname[len(OLD_NAME):]
        try:
            real_spec = importlib.util.find_spec(new_name)
        except (ImportError, ValueError):
            return None
        if real_spec is None:
            return None
        return importlib.util.spec_from_loader(fullname, _AliasLoader(new_name),
                                               is_package=real_spec.submodule_search_locations is not None)


def install(package):
    """Register `package` (the imported `enb.plugin`) as `enb.plugins`."""
    sys.modules[OLD_NAME] = package
    if not any(isinstance(finder, _AliasFinder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _AliasFinder())
