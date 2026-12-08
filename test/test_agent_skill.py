#!/usr/bin/env python3
"""Tests of the skill file for AI agents: the agent-skill template is listed and installs enb_skill.md, its
frontmatter is valid, and the copy served by the documentation is identical to it."""
__author__ = "Miguel Hernández-Cabronero"

import os
import re
import subprocess
import sys
import tempfile
import unittest

import enb.plugins

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILL_PATH = os.path.join(ENB_ROOT, "enb", "plugins", "template_agent_skill", "enb_skill.md")
DOCS_COPY_PATH = os.path.join(ENB_ROOT, "doc", "source", "_static", "enb_skill.md")


def enb_cli(*args, cwd):
    result = subprocess.run([sys.executable, "-m", "enb", *args], cwd=cwd, capture_output=True, text=True,
                            env=dict(os.environ, PYTHONPATH=ENB_ROOT), timeout=300, check=False)
    return result.returncode, re.sub(r"\x1b\[[0-9;]*m", "", result.stdout + result.stderr)


def frontmatter(text):
    """Return the dict of the `key: value` lines of the YAML frontmatter of text (empty if there is none)."""
    match = re.match(r"---\n(.*?)\n---\n", text, flags=re.S)
    if not match:
        return {}
    return dict(line.split(":", 1) for line in match.group(1).splitlines() if ":" in line)


class TestAgentSkill(unittest.TestCase):
    def test_listed_by_enb_install_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            status, output = enb_cli("install", "--list", "agent-skill", cwd=tmp)
        self.assertEqual(0, status, output)
        self.assertIn("agent-skill :: ", output)
        installable = enb.plugins.get_installable_by_name("agent-skill")
        self.assertIn("documentation", installable.tags)

    def test_install_copies_the_skill_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = os.path.join(tmp, "skill")
            status, output = enb_cli("install", "agent-skill", destination, cwd=tmp)
            self.assertEqual(0, status, output)
            self.assertEqual(["enb_skill.md"], sorted(os.listdir(destination)))
            with open(os.path.join(destination, "enb_skill.md"), "rb") as installed, open(SKILL_PATH, "rb") as source:
                self.assertEqual(source.read(), installed.read())

    def test_frontmatter(self):
        with open(SKILL_PATH, encoding="utf-8") as file:
            fields = frontmatter(file.read())
        self.assertEqual("enb", fields.get("name", "").strip())
        self.assertTrue(fields.get("description", "").strip())

    def test_docs_copy_is_identical(self):
        with open(SKILL_PATH, "rb") as source, open(DOCS_COPY_PATH, "rb") as copy:
            self.assertEqual(source.read(), copy.read(),
                             "doc/source/_static/enb_skill.md differs from the plugin file: copy it again "
                             "(building the documentation also refreshes it)")


if __name__ == '__main__':
    unittest.main()
