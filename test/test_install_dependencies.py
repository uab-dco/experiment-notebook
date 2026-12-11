#!/usr/bin/env python3
"""Tests for the installation (and update) of the pip dependencies of installables."""
import os
import sys
import tempfile
import unittest
from unittest import mock

import enb


class FakeInstallable(enb.plugins.Installable):
    name = None  # not listed as a real installable
    required_pip_modules = ["definitely-not-an-installed-package-xyz", "numpy>=0", "numpy>=99999"]


class TestInstallDependencies(unittest.TestCase):
    def test_unsatisfied_modules_are_detected_without_network(self):
        self.assertEqual(["definitely-not-an-installed-package-xyz", "numpy>=99999"],
                         FakeInstallable.unsatisfied_pip_modules())

    def test_pip_is_asked_to_upgrade(self):
        calls = []

        def fake_status_output(command):
            calls.append(command)
            return 0, ""

        class Fake(FakeInstallable):
            name = "fake"

        with mock.patch.object(enb.plugins.installable.subprocess, "getstatusoutput", fake_status_output), \
                mock.patch("enb._cli.project.add_project_pip_modules", return_value=[]):
            Fake.install_required_pip_modules()
        self.assertEqual(1, len(calls))
        self.assertIn("pip install --upgrade", calls[0])
        self.assertIn("numpy>=99999", calls[0])

    def test_only_unsatisfied_modules_are_requested(self):
        calls = []
        with mock.patch.object(enb.plugins.installable.subprocess, "getstatusoutput",
                               lambda command: calls.append(command) or (0, "")), \
                mock.patch("enb._cli.project.add_project_pip_modules", return_value=[]):
            FakeInstallable.install_required_pip_modules(only_unsatisfied=True)
        self.assertEqual(1, len(calls))
        self.assertNotIn("'numpy>=0'", calls[0])
        self.assertNotIn(" numpy>=0", calls[0])
        self.assertIn("definitely-not-an-installed-package-xyz", calls[0])

    def test_nothing_is_run_if_all_is_satisfied(self):
        class Satisfied(enb.plugins.Installable):
            name = None
            required_pip_modules = ["numpy>=0"]

        with mock.patch.object(enb.plugins.installable.subprocess, "getstatusoutput",
                               side_effect=AssertionError("pip must not be called")):
            Satisfied.install_required_pip_modules(only_unsatisfied=True)

    def test_failure_suggests_a_separate_stage(self):
        with mock.patch.object(enb.plugins.installable.subprocess, "getstatusoutput", lambda command: (1, "boom")):
            with self.assertRaises(enb.plugins.PipInstallError) as context:
                FakeInstallable.install_required_pip_modules()
        self.assertIn("boom", str(context.exception))
        self.assertIn("s0_install.py", str(context.exception))


class TestInstallFromScripts(unittest.TestCase):
    def setUp(self):
        self.fake = mock.MagicMock()

    def test_existing_plugin_only_updates_missing_dependencies(self):
        with tempfile.TemporaryDirectory() as target, \
                mock.patch.object(enb.plugins.installable, "get_installable_by_name", return_value=self.fake):
            enb.plugins.install("fake", target_dir=target, automatic_import=False)
        self.fake.install.assert_not_called()
        self.fake.install_required_pip_modules.assert_called_once_with(only_unsatisfied=True)

    def test_update_can_be_disabled(self):
        with tempfile.TemporaryDirectory() as target, \
                mock.patch.object(enb.plugins.installable, "get_installable_by_name", return_value=self.fake):
            enb.plugins.install("fake", target_dir=target, automatic_import=False, update_dependencies=False)
        self.fake.install.assert_not_called()
        self.fake.install_required_pip_modules.assert_not_called()

    def test_new_installation_installs_and_upgrades(self):
        with tempfile.TemporaryDirectory() as parent, \
                mock.patch.object(enb.plugins.installable, "get_installable_by_name", return_value=self.fake):
            target = os.path.join(parent, "new")
            enb.plugins.install("fake", target_dir=target, automatic_import=False)
        self.fake.install.assert_called_once()


if __name__ == '__main__':
    unittest.main()
