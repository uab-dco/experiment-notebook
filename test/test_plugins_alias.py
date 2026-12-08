#!/usr/bin/env python3
"""`enb.plugins` is the former name of `enb.plugin` and keeps working as an alias of the same modules."""
import subprocess
import sys
import unittest

from test_all import options  # noqa: F401 (sets up the test environment)
import enb


class TestPluginsAlias(unittest.TestCase):
    def test_same_objects(self):
        import enb.plugins
        import enb.plugins.installable
        import enb.plugin.installable
        self.assertIs(enb.plugins, enb.plugin)
        self.assertIs(enb.plugins.installable, enb.plugin.installable)
        self.assertIs(enb.plugins.Installable, enb.plugin.Installable)
        from enb.plugins import Plugin, Template
        self.assertIs(Plugin, enb.plugin.Plugin)
        self.assertIs(Template, enb.plugin.Template)

    def test_a_fresh_interpreter_imports_the_old_submodules(self):
        code = ("import enb.plugins.installable as a, enb.plugin.installable as b, sys; "
                "assert a is b; assert sys.modules['enb.plugins.installable'] is b; "
                "from enb.plugins.template import Template; import enb.plugin.template as t; assert Template is t.Template; "
                "print('ok')")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("ok", result.stdout)

    def test_unknown_old_submodule_fails_normally(self):
        with self.assertRaises(ImportError):
            import enb.plugins.does_not_exist  # noqa: F401


if __name__ == '__main__':
    unittest.main()
