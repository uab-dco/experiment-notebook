#!/usr/bin/env python3
"""Tests of the copy of the enb source shared by the container definitions of all the projects."""
import os
import shutil
import tempfile
import time
import unittest
import unittest.mock

import enb
import enb._cli.project as project


def write(root, relative, text):
    path = os.path.join(root, relative)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as output:
        output.write(text)


@unittest.skipIf(os.name == "nt", "the shared copies are for enb run, which is not supported on Windows")
class TestSharedSource(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="enb_test_shared_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.source = os.path.join(self.tmp, "source")
        write(self.source, "setup.py", "# setup\n")
        write(self.source, "enb/__init__.py", "x = 1\n")
        write(self.source, "enb/sub/mod.py", "y = 2\n")
        write(self.source, "enb/__pycache__/mod.pyc", "junk")
        patches = [unittest.mock.patch.object(enb, "user_config_dir", os.path.join(self.tmp, "config")),
                   unittest.mock.patch.object(project, "LOCAL_BUILD_CACHE_ROOT", os.path.join(self.tmp, "cache")),
                   unittest.mock.patch.object(project, "_enb_install_info", lambda: dict(
                       mode="source", source_root=self.source, editable=True, requirement="enb"))]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.projects = []
        for name in ("p1", "p2"):
            path = os.path.join(self.tmp, name)
            os.makedirs(path)
            self.projects.append(path)

    def link(self, project_dir):
        return os.path.join(project.project_run_dir(project_dir), project.ENB_SOURCE_DIR_NAME)

    def content_hash(self):
        return project._enb_source_fingerprints(self.source)[1]

    def shared_dirs(self):
        root = os.path.join(enb.user_config_dir, project.SHARED_SOURCES_NAME)
        return sorted(os.listdir(root)) if os.path.isdir(root) else []

    def age(self, path, seconds=2 * 3600):
        old = time.time() - seconds
        os.utime(path, (old, old))

    def test_two_projects_share_one_copy(self):
        for project_dir in self.projects:
            self.assertTrue(project.create_container_definition(project_dir))
        self.assertEqual([self.content_hash()[:16]], self.shared_dirs())
        shared = project.shared_source_dir(self.content_hash())
        for project_dir in self.projects:
            link = self.link(project_dir)
            self.assertTrue(os.path.islink(link))
            self.assertEqual(os.path.realpath(shared), os.path.realpath(link))
            with open(os.path.join(link, "enb", "sub", "mod.py")) as copied:
                self.assertEqual("y = 2\n", copied.read())
            self.assertFalse(os.path.exists(os.path.join(link, "enb", "__pycache__")))
        # Nothing changed: nothing happens
        self.assertFalse(project.refresh_enb_source(self.projects[0]))
        self.assertEqual([self.content_hash()[:16]], self.shared_dirs())

    def test_changed_source_gives_new_copy_and_old_is_pruned_when_unused_and_old(self):
        for project_dir in self.projects:
            project.create_container_definition(project_dir)
        old_name = self.shared_dirs()[0]
        write(self.source, "enb/__init__.py", "x = 2\n")
        notes = []
        self.assertTrue(project.refresh_enb_source(self.projects[0], notes))
        self.assertEqual(1, len(notes))
        self.assertIn("changed", notes[0])
        names = self.shared_dirs()
        self.assertEqual(2, len(names))
        new_name = self.content_hash()[:16]
        self.assertIn(new_name, names)
        # The second project still uses the old copy
        self.assertEqual(old_name, os.path.basename(os.path.realpath(self.link(self.projects[1]))))
        self.assertEqual(new_name, os.path.basename(os.path.realpath(self.link(self.projects[0]))))
        old_dir = project.shared_source_dir(old_name)
        self.age(old_dir)
        self.assertEqual([], project.prune_shared_sources())  # referenced
        self.assertTrue(project.refresh_enb_source(self.projects[1]))
        self.assertEqual([new_name], self.shared_dirs())  # unreferenced and old: pruned by the refresh
        # Unreferenced but recent: kept
        recent = os.path.join(enb.user_config_dir, project.SHARED_SOURCES_NAME, "recent0000000000")
        os.makedirs(recent)
        self.assertEqual([], project.prune_shared_sources())
        self.assertTrue(os.path.isdir(recent))
        self.age(recent)
        self.assertEqual([recent], project.prune_shared_sources())
        self.assertEqual([new_name], self.shared_dirs())

    def test_legacy_directory_is_migrated_to_a_link(self):
        project_dir = self.projects[0]
        project.create_container_definition(project_dir)
        link = self.link(project_dir)
        shared = os.path.realpath(link)
        os.remove(link)
        shutil.copytree(shared, link)  # what older versions of enb made
        self.assertFalse(os.path.islink(link))
        before = project.build_inputs_hash(project_dir)
        self.assertFalse(project.refresh_enb_source(project_dir))  # the source did not change
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.path.realpath(shared), os.path.realpath(link))
        with open(os.path.join(link, "enb", "__init__.py")) as copied:
            self.assertEqual("x = 1\n", copied.read())
        self.assertEqual(before, project.build_inputs_hash(project_dir))  # no rebuild of the image
        self.assertFalse(os.path.exists(link + ".new"))

    def test_link_to_a_deleted_copy_is_repaired(self):
        project_dir = self.projects[0]
        project.create_container_definition(project_dir)
        shutil.rmtree(os.path.realpath(self.link(project_dir)))
        self.assertFalse(project.refresh_enb_source(project_dir))
        with open(os.path.join(self.link(project_dir), "enb", "__init__.py")) as copied:
            self.assertEqual("x = 1\n", copied.read())

    def test_build_context_uses_hard_links_and_has_the_same_files(self):
        project_dir = self.projects[0]
        project.create_container_definition(project_dir)
        context = project.local_build_context(project_dir)
        copied = os.path.join(context, project.ENB_SOURCE_DIR_NAME)
        self.assertFalse(os.path.islink(copied))
        shared = os.path.realpath(self.link(project_dir))
        names = lambda root: sorted(os.path.relpath(os.path.join(d, f), root)
                                    for d, _, files in os.walk(root) for f in files)
        self.assertEqual(names(shared), names(copied))
        self.assertIn(os.path.join("enb", "sub", "mod.py"), names(copied))
        self.assertTrue(os.path.samefile(os.path.join(shared, "enb", "__init__.py"),
                                         os.path.join(copied, "enb", "__init__.py")))
        # Without hard links (e.g., another file system), the files are copied
        shutil.rmtree(context)
        with unittest.mock.patch.object(os, "link", side_effect=OSError("cross-device")):
            context = project.local_build_context(project_dir)
        self.assertEqual(names(shared), names(os.path.join(context, project.ENB_SOURCE_DIR_NAME)))
        self.assertFalse(os.path.samefile(os.path.join(shared, "enb", "__init__.py"),
                                          os.path.join(context, project.ENB_SOURCE_DIR_NAME, "enb", "__init__.py")))

    def test_clean_project_prunes_and_clean_all_removes_the_shared_copies(self):
        for project_dir in self.projects:
            project.create_container_definition(project_dir)
        with unittest.mock.patch.object(project, "find_engine", lambda engine=None: None):
            self.age(project.shared_source_dir(self.content_hash()))
            project.clean_project(self.projects[0])
            self.assertEqual(1, len(self.shared_dirs()))  # the other project uses it
            project.clean_project(self.projects[1])
            self.assertEqual([], self.shared_dirs())
        for project_dir in self.projects:
            project.create_container_definition(project_dir)
        result = project.clean_all_projects(engines=[])
        self.assertEqual(1, len(result["shared_sources"]))
        self.assertEqual([], self.shared_dirs())


if __name__ == "__main__":
    unittest.main()
