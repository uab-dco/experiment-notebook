#!/usr/bin/env python3
"""Tests for `enb run` (enb/_cli/project.py). No container engine is needed: `run` is tested with --dry-run.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

import enb
import enb._cli.project

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_CONFIG_HOME = None

#: Body of a container engine that only knows `images`, `image history` and `rmi`, over a JSON list of images
FAKE_ENGINE = """
images = json.load(open(state))
args = sys.argv[1:]
if args[0] == "images":
    for image, repository, *_ in images:
        print(image, repository, "<none>" if repository == "<none>" else "latest")
elif args[:2] == ["image", "history"]:
    print(next(i for i in images if i[0] == args[-1])[3])
elif args[0] == "rmi":
    found = [i for i in images if args[1] in (i[0], i[1] + ":latest")]
    if not found or found[0][4] or any(i[2] == found[0][0] for i in images):
        sys.exit(1)
    images.remove(found[0])
    json.dump(images, open(state, "w"))
else:
    sys.exit(2)
"""


def setUpModule():
    """The container definitions go to the user configuration dir: use a temporary one, here and in the
    `enb` processes started by these tests."""
    global _CONFIG_HOME
    # The enb processes see the real path of their folder, also where the temporary one is a link (macOS)
    tempfile.tempdir = os.path.realpath(tempfile.gettempdir())
    _CONFIG_HOME = tempfile.mkdtemp(prefix="enb_test_config_")
    os.environ["XDG_CONFIG_HOME"] = _CONFIG_HOME
    # The build contexts (a copy of enb each) of the temporary projects of the tests go to a temporary cache too
    os.environ["XDG_CACHE_HOME"] = os.path.join(_CONFIG_HOME, "cache")
    enb._cli.project.LOCAL_BUILD_CACHE_ROOT = os.path.join(_CONFIG_HOME, "cache", "enb", "run_build")
    enb.user_config_dir = os.path.join(_CONFIG_HOME, "enb")
    os.makedirs(enb.user_config_dir, exist_ok=True)


def tearDownModule():
    import shutil
    shutil.rmtree(_CONFIG_HOME, ignore_errors=True)
    tempfile.tempdir = None


# `enb run` asks the Linux of the host for its memory, and the tests of the container need a POSIX shell
# `enb run` is not supported on Windows: these tests need links to folders, shell scripts as container engines or
# signals sent to the process itself
posix_containers = unittest.skipIf(os.name == "nt", "enb run (containers) is not supported on Windows")
# `enb run` reads the host's memory from /proc
linux_only = unittest.skipUnless(sys.platform.startswith("linux"), "reads /proc/meminfo, or uses glibc: Linux only")


def plain(text):
    """Remove ANSI escapes and line breaks (the logger wraps lines)."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text).replace("\n", "")


def enb_cli(*args, cwd):
    env = dict(os.environ, PYTHONPATH=ENB_ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    return subprocess.run([sys.executable, "-m", "enb", *args], cwd=cwd, env=env,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


@posix_containers
class TestFirstRun(unittest.TestCase):
    def test_run_creates_container_definition_and_explains_requirements(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            result = enb_cli("-v", "run", "--dry-run", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            for name in ("Containerfile", "dependencies.txt"):
                self.assertTrue(os.path.exists(os.path.join(enb._cli.project.project_run_dir(d), name)), name)
            self.assertFalse(os.path.exists(os.path.join(d, "run")))
            self.assertFalse(os.path.exists(os.path.join(d, "datasets", "dummy-u16be-1x64x64.raw")))
            self.assertFalse(os.path.exists(os.path.join(d, "s0_analyze.py")))
            text = plain(result.stdout)
            self.assertIn(enb._cli.project.project_run_dir(d), text)
            self.assertIn("add them", text)
            with open(os.path.join(enb._cli.project.project_run_dir(d), "Containerfile")) as f:
                container = f.read()
            self.assertIn("dependencies.txt", container)
            self.assertIn("pip install", container)

    def test_changed_enb_source_is_copied_again(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb_cli("run", "--dry-run", cwd=d)
            run_dir = enb._cli.project.project_run_dir(d)
            copy = os.path.join(run_dir, enb._cli.project.ENB_SOURCE_DIR_NAME, "enb", "__init__.py")
            if not os.path.isdir(os.path.join(run_dir, enb._cli.project.ENB_SOURCE_DIR_NAME)):
                self.skipTest("enb is not installed from source here")
            self.assertTrue(os.path.isfile(copy))
            # The copy is old: the source has changed since it was made (recorded in the marker), so it is replaced
            # by a link to a new shared copy. Here, enb_src is made an old copy of its own, to see the difference
            link = os.path.join(run_dir, enb._cli.project.ENB_SOURCE_DIR_NAME)
            shared = os.path.realpath(link)
            os.remove(link)
            shutil.copytree(shared, link)
            with open(copy, "a") as old:
                old.write("# old\n")
            with open(os.path.join(run_dir, enb._cli.project.ENB_SOURCE_MARKER_NAME), "w") as marker:
                marker.write("0\n1\n")
            hash_before = enb._cli.project.build_inputs_hash(d)
            self.assertTrue(enb._cli.project.refresh_enb_source(d))
            self.assertTrue(os.path.isfile(copy))
            self.assertNotEqual(hash_before, enb._cli.project.build_inputs_hash(d))
            # Nothing changed: not copied again
            self.assertFalse(enb._cli.project.refresh_enb_source(d))

    def test_failed_first_build_explains_requirements_instead_of_crashing(self):
        """The first `enb run` of a project (container definition just created) whose image build fails (here, a
        fake engine that fails on everything) reports the failure and the requirements message; it used to raise a
        NameError (target_dir) on that path."""
        with tempfile.TemporaryDirectory() as d:
            engine = os.path.join(d, "failing_engine")
            with open(engine, "w") as f:
                f.write("#!/bin/sh\nexit 3\n")
            os.chmod(engine, 0o755)
            project_dir = os.path.join(d, "proj")
            os.makedirs(project_dir)
            open(os.path.join(project_dir, "s0_a.py"), "w").close()
            result = enb_cli("run", "--engine", engine, cwd=project_dir)
            text = plain(result.stdout)
            self.assertNotEqual(result.returncode, 0, text)
            self.assertNotIn("NameError", text)
            self.assertNotIn("Traceback", text)
            self.assertIn("building the container failed (status 3)", text)
            self.assertIn("no container definition found", text)
            self.assertIn(enb._cli.project.project_run_dir(project_dir), text)

    def test_replaced_image_is_removed_after_a_build(self):
        from unittest import mock
        calls = []

        def fake_run(command, **kwargs):
            calls.append(command)
            return mock.Mock(returncode=0, stdout="sha256:new\n")

        with mock.patch.object(enb._cli.project.subprocess, "run", fake_run), \
                mock.patch.object(enb._cli.project.subprocess, "call", lambda command, **kw: calls.append(command) or 0):
            self.assertTrue(enb._cli.project.remove_replaced_image("podman", "sha256:old", "enb-run-x"))
            self.assertEqual(["podman", "rmi", "sha256:old"], calls[-1])
            calls.clear()
            self.assertFalse(enb._cli.project.remove_replaced_image("podman", "sha256:new", "enb-run-x"))
            self.assertFalse(enb._cli.project.remove_replaced_image("podman", None, "enb-run-x"))
            self.assertFalse(any(c[1] == "rmi" for c in calls))

    @linux_only
    def test_the_swap_of_the_host_is_read(self):
        with open("/proc/meminfo") as meminfo:
            expected = [int(l.split()[1]) * 1024 for l in meminfo if l.startswith("SwapTotal:")][0]
        self.assertEqual(expected, enb._cli.project.host_swap_bytes())

    def test_memory_args_protect_the_host(self):
        from unittest import mock
        patcher = mock.patch.object(enb._cli.project, "host_swap_bytes", return_value=2 ** 33)
        patcher.start()
        self.addCleanup(patcher.stop)
        with mock.patch.object(enb._cli.project, "host_ram_bytes", return_value=100 * 2 ** 30), \
                mock.patch.object(enb._cli.project, "memory_limit_unavailable_reason", return_value=None):
            args, message = enb._cli.project.memory_args("podman")
            self.assertIsNone(message)
            self.assertEqual(0.95, enb._cli.project.CONTAINER_MEMORY_FRACTION)
            limit = int(100 * 2 ** 30 * enb._cli.project.CONTAINER_MEMORY_FRACTION)
            self.assertEqual([f"--oom-score-adj={enb._cli.project.CONTAINER_OOM_SCORE_ADJ}", f"--memory={limit}",
                              f"--memory-swap={limit + 2 ** 33}"], args)  # plus the swap of the host
            # the options of the user win
            self.assertEqual([], enb._cli.project.memory_args("podman", ["--oom-score-adj=0", "--memory=5g"])[0])
            self.assertEqual(["--oom-score-adj=1000"], enb._cli.project.memory_args("podman", ["-m", "5g"])[0])
            self.assertEqual(["--oom-score-adj=1000"], enb._cli.project.memory_args("podman", ["--memory-swap=5g"])[0])
        with mock.patch.object(enb._cli.project, "host_ram_bytes", return_value=100 * 2 ** 30), \
                mock.patch.object(enb._cli.project, "memory_limit_unavailable_reason", return_value="no memory controller"):
            args, message = enb._cli.project.memory_args("podman")
            self.assertEqual(["--oom-score-adj=1000"], args)
            self.assertIn("no memory controller", message)
            self.assertIn("cannot set a memory limit", message)
            self.assertIsNone(enb._cli.project.memory_args("podman", ["--memory=5g"])[1])

    def test_dry_run_has_the_memory_options(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            text = plain(enb_cli("run", "--dry-run", cwd=d).stdout).replace(" ", "")
            self.assertIn("--oom-score-adj=1000", text)
            text = plain(enb_cli("run", "--dry-run", "--engine-opts", "--memory=5g --oom-score-adj=100",
                                 cwd=d).stdout).replace(" ", "")
            self.assertIn("--oom-score-adj=100", text)
            self.assertNotIn("--oom-score-adj=1000", text)

    @linux_only
    def test_release_free_memory(self):
        import enb
        self.assertTrue(enb._misc.release_free_memory(force=True))
        self.assertFalse(enb._misc.release_free_memory())  # not grown since the last release

    def test_old_build_contexts_are_pruned(self):
        import time
        with tempfile.TemporaryDirectory() as cache:
            from unittest import mock
            with mock.patch.object(enb._cli.project, "LOCAL_BUILD_CACHE_ROOT", cache):
                old, recent, kept = (os.path.join(cache, n) for n in ("old", "recent", "kept"))
                for path in (old, recent, kept):
                    os.makedirs(path)
                    open(os.path.join(path, "f"), "w").close()
                long_ago = time.time() - (enb._cli.project.BUILD_CACHE_MAX_AGE_DAYS + 1) * 24 * 3600
                os.utime(old, (long_ago, long_ago))
                os.utime(kept, (long_ago, long_ago))
                self.assertEqual(1, enb._cli.project.prune_old_build_contexts(keep=kept))
                self.assertEqual({"recent", "kept"}, set(os.listdir(cache)))

    def test_second_run_keeps_files_and_does_not_repeat_message(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb_cli("run", "--dry-run", cwd=d)
            path = os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt")
            with open(path, "a") as f:
                f.write("tifffile==1.0\n")
            result = enb_cli("-v", "run", "--dry-run", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertNotIn("add them", plain(result.stdout))
            with open(path) as f:
                self.assertIn("tifffile==1.0", f.read())

    def test_project_dependencies_are_used(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            with open(os.path.join(d, "dependencies.txt"), "w") as f:
                f.write("# mine\ntifffile==2026.10.15\nNumPy==2.0.0  # conflicts with enb's pin\nenb==1.0\n-e ./pkg\n")
            result = enb_cli("-v", "run", "--dry-run", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            with open(os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt")) as f:
                lines = [l.strip() for l in f]
            self.assertIn("tifffile==2026.10.15", lines)
            self.assertIn("NumPy==2.0.0  # conflicts with enb's pin", lines)
            self.assertIn("-e ./pkg", lines)
            self.assertFalse([l for l in lines if l.lower().startswith("numpy==") and not l.startswith("NumPy")])
            self.assertFalse([l for l in lines if l.startswith("enb==")])
            self.assertIn("scipy", "".join(lines))
            self.assertNotIn("add them", plain(result.stdout))
            self.assertIn("dependencies.txt in the project dir", plain(result.stdout).replace("\n", " "))

    def test_project_dependencies_changes_are_picked_up(self):
        with tempfile.TemporaryDirectory() as d:
            project_file = os.path.join(d, "dependencies.txt")
            run_file = os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt")
            with open(project_file, "w") as f:
                f.write("tifffile==2026.10.15\n")
            enb._cli.project.create_container_definition(d)
            self.assertFalse(enb._cli.project.sync_project_dependencies(d))          # nothing changed
            with open(project_file, "w") as f:
                f.write("tifffile==2026.10.15\ntorch==2.0.0\n")
            self.assertTrue(enb._cli.project.sync_project_dependencies(d))
            with open(run_file) as f:
                self.assertIn("torch==2.0.0", f.read())
            with open(run_file + ".bak") as f:
                self.assertNotIn("torch==2.0.0", f.read())
            self.assertFalse(enb._cli.project.sync_project_dependencies(d))          # now in sync
            # Without a project file, the file of run/ is the user's
            os.remove(project_file)
            with open(run_file, "a") as f:
                f.write("mine==1\n")
            self.assertFalse(enb._cli.project.sync_project_dependencies(d))
            with open(run_file) as f:
                self.assertIn("mine==1", f.read())

    def test_add_project_pip_modules(self):
        with tempfile.TemporaryDirectory() as d:
            # No dependencies.txt yet: nothing is created, nothing changes
            self.assertEqual(enb._cli.project.add_project_pip_modules(["torch"], "some-plugin", d), [])
            self.assertFalse(os.path.isfile(os.path.join(d, "dependencies.txt")))

            with open(os.path.join(d, "dependencies.txt"), "w") as f:
                f.write("tifffile==2026.10.15\n")
            added = enb._cli.project.add_project_pip_modules(["h5py", "tifffile"], "hdf5", d)
            self.assertEqual(added, ["h5py"])          # tifffile is already there
            with open(os.path.join(d, "dependencies.txt")) as f:
                text = f.read()
            self.assertIn("h5py", text)
            self.assertIn("enb install hdf5", text)
            # Idempotent: a second install does not add it again
            self.assertEqual(enb._cli.project.add_project_pip_modules(["h5py"], "hdf5", d), [])

            # With run/ already created, it is kept in sync too
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            added = enb._cli.project.add_project_pip_modules(["sortedcontainers"], "lcnl", d)
            self.assertEqual(added, ["sortedcontainers"])
            with open(os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt")) as f:
                self.assertIn("sortedcontainers", f.read())

    def test_build_is_skipped_if_nothing_changed(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            with unittest.mock.patch.object(enb._cli.project, "image_exists", lambda engine, image: True):
                self.assertFalse(enb._cli.project.build_is_up_to_date("podman", d))     # never built
                with open(os.path.join(enb._cli.project.project_run_dir(d), enb._cli.project.BUILD_HASH_NAME), "w") as f:
                    f.write(enb._cli.project.build_inputs_hash(d) + "\n")
                self.assertTrue(enb._cli.project.build_is_up_to_date("podman", d))
                with open(os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt"), "a") as f:
                    f.write("torch\n")
                self.assertFalse(enb._cli.project.build_is_up_to_date("podman", d))    # changed
            with open(os.path.join(enb._cli.project.project_run_dir(d), enb._cli.project.BUILD_HASH_NAME), "w") as f:
                f.write(enb._cli.project.build_inputs_hash(d) + "\n")
            with unittest.mock.patch.object(enb._cli.project, "image_exists", lambda engine, image: False):
                self.assertFalse(enb._cli.project.build_is_up_to_date("podman", d))    # image removed

    def test_write_build_hash_is_atomic_and_matches_build_is_up_to_date(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            hash_path = os.path.join(enb._cli.project.project_run_dir(d), enb._cli.project.BUILD_HASH_NAME)
            with unittest.mock.patch.object(enb._cli.project, "image_exists", lambda engine, image: True):
                self.assertFalse(enb._cli.project.build_is_up_to_date("podman", d))
                enb._cli.project.write_build_hash(d)
                self.assertFalse(os.path.isfile(hash_path + ".tmp"))          # no leftover temp file
                self.assertTrue(enb._cli.project.build_is_up_to_date("podman", d))
                with open(hash_path) as f:
                    self.assertEqual(f.read(), enb._cli.project.build_inputs_hash(d) + "\n")

    def test_write_build_hash_defers_sigint_to_after_the_write(self):
        import signal
        import unittest.mock
        # (a job in the background of a shell that is not interactive starts with SIGINT ignored)
        self.addCleanup(signal.signal, signal.SIGINT, signal.signal(signal.SIGINT, signal.default_int_handler))
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            original_open = open
            def open_and_self_interrupt(path, *a, **kw):
                file = original_open(path, *a, **kw)
                if str(path).endswith(enb._cli.project.BUILD_HASH_NAME + ".tmp"):
                    os.kill(os.getpid(), signal.SIGINT)        # arrives while the write is shielded
                return file
            with unittest.mock.patch("builtins.open", open_and_self_interrupt):
                with self.assertRaises(KeyboardInterrupt):
                    enb._cli.project.write_build_hash(d)
            # The write (and the atomic rename) completed before the deferred signal was raised
            with open(os.path.join(enb._cli.project.project_run_dir(d), enb._cli.project.BUILD_HASH_NAME)) as f:
                self.assertEqual(f.read(), enb._cli.project.build_inputs_hash(d) + "\n")
            self.assertEqual(signal.getsignal(signal.SIGINT), signal.default_int_handler)

    def test_local_build_context_mirrors_run_dir_and_is_incremental(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            local_dir = enb._cli.project.local_build_context(d)
            self.assertNotEqual(os.path.realpath(local_dir), os.path.realpath(enb._cli.project.project_run_dir(d)))
            with open(os.path.join(local_dir, "Containerfile")) as a, \
                    open(os.path.join(enb._cli.project.project_run_dir(d), "Containerfile")) as b:
                self.assertEqual(a.read(), b.read())
            # Calling it again with nothing changed does not touch the already-staged Containerfile
            staged_mtime = os.stat(os.path.join(local_dir, "Containerfile")).st_mtime_ns
            self.assertEqual(enb._cli.project.local_build_context(d), local_dir)
            self.assertEqual(os.stat(os.path.join(local_dir, "Containerfile")).st_mtime_ns, staged_mtime)
            # A change in run/dependencies.txt is picked up
            with open(os.path.join(enb._cli.project.project_run_dir(d), "dependencies.txt"), "a") as f:
                f.write("torch\n")
            enb._cli.project.local_build_context(d)
            with open(os.path.join(local_dir, "dependencies.txt")) as f:
                self.assertIn("torch", f.read())

    def test_new_run_dir_discards_previous_build_and_changed_enb_src_is_noticed(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            enb._cli.project.create_container_definition(d)
            enb_src = os.path.join(enb._cli.project.project_run_dir(d), "enb_src")
            if os.path.islink(enb_src):  # a link to the shared copy of the source: put a folder of the test instead
                os.remove(enb_src)
            os.makedirs(enb_src, exist_ok=True)
            with open(os.path.join(enb_src, "x.py"), "w") as f:
                f.write("old")
            first_hash = enb._cli.project.build_inputs_hash(d)
            local_dir = enb._cli.project.local_build_context(d)
            with open(os.path.join(local_dir, "enb_src", "x.py")) as f:
                self.assertEqual(f.read(), "old")
            # A different enb_src changes the build hash and refreshes the local copy
            with open(os.path.join(enb_src, "x.py"), "w") as f:
                f.write("newer")
            self.assertNotEqual(enb._cli.project.build_inputs_hash(d), first_hash)
            enb._cli.project.local_build_context(d)
            with open(os.path.join(local_dir, "enb_src", "x.py")) as f:
                self.assertEqual(f.read(), "newer")
            # Creating run/ again removes the local copy and the image
            calls = []
            with unittest.mock.patch.object(enb._cli.project, "image_exists", lambda engine, image: True), \
                    unittest.mock.patch.object(enb._cli.project.subprocess, "call", lambda command, **kw: calls.append(command) or 0):
                enb._cli.project.discard_previous_build("podman", d)
            self.assertFalse(os.path.exists(local_dir))
            self.assertEqual(calls, [["podman", "rmi", "-f", enb._cli.project.image_name(d)]])
            enb._cli.project.discard_previous_build(None, d)           # no engine: only the local copy

    def test_local_build_context_does_not_crash_without_a_run_dir(self):
        # run_commands is also called with paths that have no run/ (e.g. in command-construction tests)
        local_dir = enb._cli.project.local_build_context("/tmp/x")
        self.assertTrue(local_dir.startswith(enb._cli.project.LOCAL_BUILD_CACHE_ROOT))
        self.assertEqual(enb._cli.project.local_build_context("/tmp/x"), local_dir)    # stable across calls

    def test_symlink_scan_skips_directories_with_many_entries(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, data = os.path.join(base, "proj"), os.path.join(base, "data")
            os.makedirs(os.path.join(proj, "datasets", "deep"))
            os.makedirs(os.path.join(proj, "small"))
            os.makedirs(data)
            for i in range(6):
                open(os.path.join(proj, "datasets", f"f{i}"), "w").close()
            os.symlink(data, os.path.join(proj, "datasets", "deep", "hidden"))   # not searched: big parent
            os.symlink(data, os.path.join(proj, "datasets", "link"))              # entry of the big dir: found
            with unittest.mock.patch.object(enb._cli.project, "MAX_SCAN_DIR_ENTRIES", 5):
                self.assertEqual(enb._cli.project.symlink_mounts(proj), [(data, data)])
                os.remove(os.path.join(proj, "datasets", "link"))
                self.assertEqual(enb._cli.project.symlink_mounts(proj), [])
            self.assertEqual(enb._cli.project.symlink_mounts(proj), [(data, data)])        # with the default limit

    def test_symlink_scan_announces_when_slow(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "a", "b"))
            with unittest.mock.patch.object(enb._cli.project, "SCAN_NOTICE_SECONDS", -1), \
                    unittest.mock.patch.object(enb._cli.project.enb.logger, "verbose") as verbose:
                enb._cli.project.symlink_mounts(d)
            self.assertTrue(any("scanning for symlinks" in str(c) for c in verbose.call_args_list))

    def test_symlink_scan_depth_limit(self):
        import unittest.mock
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, data = os.path.join(base, "proj"), os.path.join(base, "data")
            deep_dir = os.path.join(proj, "a", "b", "c")
            os.makedirs(deep_dir)
            os.makedirs(data)
            os.symlink(data, os.path.join(deep_dir, "link"))  # proj/a/b/c/link: 3 levels below proj
            self.assertEqual(enb._cli.project.symlink_mounts(proj), [])  # default depth (2) does not reach it
            self.assertEqual(enb._cli.project.symlink_mounts(proj, max_depth=3), [(data, data)])
            self.assertEqual(enb._cli.project.symlink_mounts(proj, max_depth=0), [])
            with unittest.mock.patch.object(enb._cli.project.enb.logger, "debug") as debug, \
                    unittest.mock.patch.object(enb._cli.project.enb.logger, "verbose") as verbose:
                enb._cli.project.symlink_mounts(proj)
            self.assertTrue(any("were not scanned for symlinks" in str(c) for c in debug.call_args_list))
            self.assertFalse(any("were not scanned for symlinks" in str(c) for c in verbose.call_args_list))

    def test_symlink_scan_skips_vcs_and_cache_dirs(self):
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, data = os.path.join(base, "proj"), os.path.join(base, "data")
            os.makedirs(data)
            for skipped in ("node_modules", ".venv", "venv", ".tox", ".pytest_cache", ".mypy_cache"):
                os.makedirs(os.path.join(proj, skipped))
                os.symlink(data, os.path.join(proj, skipped, "link"))
            self.assertEqual(enb._cli.project.symlink_mounts(proj, max_depth=5), [])

    def test_init_command_makes_a_project_not_a_container_definition(self):
        """`enb init` was once the creation of the container definition (that is made by the first `enb run`); it now starts
        a project: stages and documents to complete."""
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(0, enb_cli("init", cwd=d).returncode)
            self.assertTrue(os.path.isfile(os.path.join(d, "s1_experiment.py")))
            self.assertFalse(os.path.exists(enb._cli.project.project_run_dir(d)))


@posix_containers
class TestEnbSourceCopy(unittest.TestCase):
    def test_dangling_symlinks_are_skipped_and_valid_ones_are_copied(self):
        with tempfile.TemporaryDirectory() as root:
            plugin = os.path.join(root, "enb", "plugins", "plugin_x")
            os.makedirs(plugin)
            with open(os.path.join(plugin, "code.py"), "w") as code:
                code.write("x = 1\n")
            os.symlink(os.path.join(root, "gone", "binary"), os.path.join(plugin, "dangling"))
            os.symlink(os.path.join(plugin, "code.py"), os.path.join(plugin, "valid"))
            destination = os.path.join(root, "copy")
            enb._cli.project._copy_enb_source(root, destination)
            copied = os.path.join(destination, "enb", "plugins", "plugin_x")
            self.assertEqual(["code.py", "valid"], sorted(os.listdir(copied)))
            self.assertTrue(os.path.isfile(os.path.join(copied, "valid")))
            self.assertEqual(enb._cli.project._enb_source_fingerprints(root), enb._cli.project._enb_source_fingerprints(root))


class TestCliCommandsDoNotCrash(unittest.TestCase):
    """Importing a submodule inside main() once made `enb` a local name there, so the commands without such an
    import (plugin list, show version...) crashed with UnboundLocalError after finishing."""

    def test_plugin_list_and_show_version_exit_cleanly(self):
        with tempfile.TemporaryDirectory() as d:
            for args in (("plugin", "list", "zstd"), ("show", "version")):
                result = enb_cli(*args, cwd=d)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("Traceback", result.stdout)


@posix_containers
class TestRun(unittest.TestCase):
    def test_run_command_is_unbuffered(self):
        commands = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman", ["--opt"])
        self.assertIn("PYTHONUNBUFFERED=1", commands[1])
        self.assertEqual(commands[1][-2:], ["s0_a.py", "--opt"])

    def test_a_stage_without_cluster_gets_neither_the_cluster_options_nor_the_nodes_variables(self):
        args = ["--quick", "--ssh_cluster_csv_path", "/c.csv", "--opt=1", "--ssh_csv=/d.csv"]
        commands = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py"), (1.0, "s1_b.py")], "podman", args,
                                                 extra_args=["-e", "ENB_CLUSTER_X=1"], no_cluster=["s1_b.py"])
        self.assertEqual(["--quick", "--ssh_cluster_csv_path", "/c.csv", "--opt=1", "--ssh_csv=/d.csv"], commands[1][-5:])
        self.assertIn("ENB_CLUSTER_X=1", commands[1])
        self.assertEqual(["s1_b.py", "--quick", "--opt=1"], commands[2][-3:])  # only this computer
        self.assertNotIn("ENB_CLUSTER_X=1", commands[2])

    def test_the_ini_of_a_stage_selects_no_cluster_with_an_empty_value_or_none(self):
        import tempfile  # pylint: disable=import-outside-toplevel
        select = enb.parallel._cluster.stage_selects_no_cluster
        self.assertFalse(select(None))
        with tempfile.TemporaryDirectory() as folder:
            for text, expected in (("ssh_cluster_csv_path = None", True), ("ssh_cluster_csv_path =", True),
                                   ("ssh_cluster_csv_path = 'none'", True), ("ssh_cluster_csv_path = c.csv", False),
                                   ("quick = 2", False)):
                path = os.path.join(folder, "s0_a.ini")
                with open(path, "w") as ini_file:
                    ini_file.write(f"[enb.config.options]\n{text}\n")
                self.assertEqual(expected, select(path), text)
                self.assertEqual(path, enb.config.aini.stage_ini_path(folder, "s0_a.py"))
            self.assertIsNone(enb.config.aini.stage_ini_path(folder, "s1_b.py"))

    def test_the_cluster_file_of_the_ini_of_the_stages_is_used_by_enb_run(self):
        import tempfile  # pylint: disable=import-outside-toplevel
        choose = enb._cli.project.stages_cluster_csv
        with tempfile.TemporaryDirectory() as folder:
            def write(name, text):
                with open(os.path.join(folder, name), "w") as ini_file:
                    ini_file.write(f"[enb.config.options]\n{text}\n")
            self.assertEqual((None, None), choose(folder, ["s0_a.py"]))  # no ini: what enb.ini says
            write("s0_a.ini", "ssh_cluster_csv_path = other.csv")
            self.assertEqual((os.path.join(folder, "other.csv"), None), choose(folder, ["s0_a.py", "s1_b.py"]))
            write("s1_b.ini", "ssh_cluster_csv_path = None")  # no cluster in that stage: it does not choose one
            self.assertEqual((os.path.join(folder, "other.csv"), None), choose(folder, ["s0_a.py", "s1_b.py"]))
            write("s1_b.ini", "ssh_cluster_csv_path = more.csv")
            found, problem = choose(folder, ["s0_a.py", "s1_b.py"])
            self.assertIsNone(found)
            self.assertIn("different cluster files", problem)
            self.assertEqual((os.path.join(folder, "other.csv"), None), choose(folder, ["s0_a.py"]))

    def test_the_container_gets_the_terminal_of_the_host(self):
        with unittest.mock.patch.dict(os.environ, {"TERM": "screen", "COLORTERM": "truecolor"}), \
                unittest.mock.patch.object(sys.stdout, "isatty", return_value=True):
            command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman")[1]
            self.assertEqual(["-e", "TERM=screen", "-e", "COLORTERM=truecolor"],
                             command[command.index("TERM=screen") - 1:command.index("COLORTERM=truecolor") + 1])
        with unittest.mock.patch.dict(os.environ, {"TERM": "screen"}), unittest.mock.patch.object(sys.stdout, "isatty", return_value=False):
            self.assertFalse([a for a in enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman")[1]
                              if a.startswith("TERM=")])

    @linux_only
    def test_run_command_shm_size_default_and_opts(self):
        ram = enb._cli.project.host_ram_bytes()
        self.assertGreater(ram, 0)
        command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman")[1]
        self.assertIn(f"--shm-size={int(ram * 0.9)}", command)
        command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman", engine_opts=["--cpus", "2"])[1]
        self.assertIn(f"--shm-size={int(ram * 0.9)}", command)
        self.assertEqual(command[command.index("--cpus") + 1], "2")
        self.assertLess(command.index("--cpus"), command.index("-w"))
        for user_opts in (["--shm-size=1g"], ["--shm-size", "1g"]):
            command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman", engine_opts=user_opts)[1]
            self.assertEqual([a for a in command if a.startswith("--shm-size")], user_opts[:1])
            self.assertEqual(sum("shm" in a for a in command), 1)
        # The build command is not affected
        self.assertFalse(any("shm" in a or a == "--cpus" for a in enb._cli.project.run_commands(
            "/tmp/x", [(0.0, "s0_a.py")], "podman", engine_opts=["--cpus", "2"])[0]))

    def test_gpu_args(self):
        import unittest.mock
        cdi_ok = lambda path, mode: True
        with unittest.mock.patch("os.path.exists", lambda p: True):
            with unittest.mock.patch("os.access", cdi_ok):
                self.assertEqual(enb._cli.project.gpu_args("podman"), (["--device", "nvidia.com/gpu=all"], None))
                self.assertEqual(enb._cli.project.gpu_args("/usr/bin/podman", ["--cpus", "2"])[0],
                                 ["--device", "nvidia.com/gpu=all"])
                # The user's choice wins
                self.assertEqual(enb._cli.project.gpu_args("podman", ["--device", "nvidia.com/gpu=0"]), ([], None))
                self.assertEqual(enb._cli.project.gpu_args("podman", ["--device=nvidia.com/gpu=0"]), ([], None))
                self.assertEqual(enb._cli.project.gpu_args("docker", ["--gpus", "device=1"]), ([], None))
                # An unrelated --device does not disable the GPU
                self.assertEqual(enb._cli.project.gpu_args("podman", ["--device", "/dev/fuse"])[0],
                                 ["--device", "nvidia.com/gpu=all"])
            with unittest.mock.patch("shutil.which", lambda name: "/usr/bin/" + name):
                self.assertEqual(enb._cli.project.gpu_args("docker"), (["--gpus", "all"], None))
            # GPU but no toolkit
            with unittest.mock.patch("os.access", lambda path, mode: False), \
                    unittest.mock.patch("shutil.which", lambda name: None):
                for engine in ("podman", "docker"):
                    args, message = enb._cli.project.gpu_args(engine)
                    self.assertEqual(args, [])
                    self.assertIn("nvidia-container-toolkit", message)
        # No GPU in the host
        with unittest.mock.patch("os.path.exists", lambda p: False):
            self.assertEqual(enb._cli.project.gpu_args("podman"), ([], None))
            command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman")[1]
            self.assertNotIn("nvidia.com/gpu=all", command)
        with unittest.mock.patch("os.path.exists", lambda p: True), unittest.mock.patch("os.access", cdi_ok):
            command = enb._cli.project.run_commands("/tmp/x", [(0.0, "s0_a.py")], "podman")[1]
            self.assertIn("nvidia.com/gpu=all", command)
            self.assertLess(command.index("nvidia.com/gpu=all"), command.index("-w"))

    def test_symlink_mounts(self):
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, data, other = (os.path.join(base, n) for n in ("proj", "data", "other"))
            for d in (os.path.join(proj, "sub", "deeper"), os.path.join(proj, "inner"), data, other,
                      os.path.join(data, "nested")):
                os.makedirs(d)
            os.symlink(data, os.path.join(proj, "datasets"))                       # absolute, top level
            os.symlink(os.path.join(data, "nested"), os.path.join(proj, "sub", "deeper", "n"))  # nested in a mount
            os.symlink(other, os.path.join(proj, "sub", "deeper", "o"))            # absolute, deep
            os.symlink("../../inner", os.path.join(proj, "sub", "deeper", "i"))    # relative, inside the project
            os.symlink("../data", os.path.join(proj, "rel"))                       # relative, escapes the project
            os.symlink(os.path.join(base, "missing"), os.path.join(proj, "dangling"))
            mounts = enb._cli.project.symlink_mounts(proj)
            self.assertIn((data, data), mounts)
            self.assertIn((other, other), mounts)
            self.assertNotIn((os.path.join(data, "nested"), os.path.join(data, "nested")), mounts)
            self.assertIn((data, os.path.normpath("/data")), mounts)                # "../data" from /work is /data
            self.assertEqual(len(mounts), 3, mounts)
            command = enb._cli.project.run_commands(proj, [(0.0, "s0_a.py")], "podman")[1]
            self.assertIn(f"{data}:{data}", command)

    def test_symlink_mounts_follows_links_inside_an_external_mount(self):
        # A project symlink may point to an external dataset repo that itself has symlinks pointing further
        # outside (e.g. a convenience link to another location); those should be resolved and mounted too,
        # chained from the first, scanned with the same max_depth as the project itself (each newly mounted
        # root gets its own fresh depth budget).
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, repo, real, other = (os.path.join(base, n) for n in ("proj", "repo", "real", "other"))
            os.makedirs(proj)
            os.makedirs(real)
            os.makedirs(os.path.join(repo, "sub"))
            os.makedirs(os.path.join(repo, "a", "b", "c"))
            os.makedirs(other)
            os.symlink(real, os.path.join(repo, "original"))                  # at the top of the external repo
            os.symlink(other, os.path.join(repo, "sub", "deeper"))            # within the default depth: followed
            os.symlink(other, os.path.join(repo, "a", "b", "c", "too_deep"))  # beyond the default depth: not
            os.symlink(repo, os.path.join(proj, "datasets"))                  # the project's own link into the repo
            mounts = enb._cli.project.symlink_mounts(proj)
            self.assertIn((repo, repo), mounts)
            self.assertIn((real, real), mounts)
            self.assertIn((other, other), mounts)
            # max_depth=0 still finds a symlink right at the top of each newly mounted root (repo, then real),
            # since the root's own direct entries are always scanned; it just does not enqueue any subdirectory.
            mounts = enb._cli.project.symlink_mounts(proj, max_depth=0)
            self.assertIn((repo, repo), mounts)
            self.assertIn((real, real), mounts)
            self.assertNotIn((other, other), mounts)
            mounts = enb._cli.project.symlink_mounts(proj, max_depth=3)
            self.assertIn((other, other), mounts)
            os.remove(os.path.join(repo, "sub", "deeper"))
            self.assertEqual(enb._cli.project.symlink_mounts(proj, max_depth=2).count((other, other)), 0)
            self.assertEqual(enb._cli.project.symlink_mounts(proj, max_depth=3).count((other, other)), 1)

    def test_symlink_mounts_tolerates_unreadable_links(self):
        # e.g. a symlink inside an sshfs mount without its "follow_symlinks" option: readlink raises EPERM
        # even though scandir/lstat correctly reports the entry as a symlink.
        import unittest.mock
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj, data = os.path.join(base, "proj"), os.path.join(base, "data")
            os.makedirs(proj)
            os.makedirs(data)
            os.symlink(data, os.path.join(proj, "ok"))
            os.symlink(data, os.path.join(proj, "unreadable"))
            real_readlink = os.readlink

            def flaky_readlink(path, *args, **kwargs):
                if os.path.basename(path) == "unreadable":
                    raise PermissionError(1, "Operation not permitted")
                return real_readlink(path, *args, **kwargs)

            with unittest.mock.patch("os.readlink", flaky_readlink), \
                    unittest.mock.patch.object(enb._cli.project.enb.logger, "warn") as warn:
                mounts = enb._cli.project.symlink_mounts(proj)
            self.assertEqual(mounts, [(data, data)])
            self.assertTrue(any("could not be read" in str(c) for c in warn.call_args_list))

    def test_symlink_mount_limit_and_conflicts(self):
        with tempfile.TemporaryDirectory() as base:
            base = os.path.realpath(base)
            proj = os.path.join(base, "proj")
            os.makedirs(proj)
            for i in range(enb._cli.project.MAX_SYMLINK_MOUNTS + 1):
                os.makedirs(os.path.join(base, f"d{i}"))
                os.symlink(os.path.join(base, f"d{i}"), os.path.join(proj, f"l{i}"))
            with self.assertRaises(ValueError):
                enb._cli.project.symlink_mounts(proj)
        with tempfile.TemporaryDirectory() as base:
            proj = os.path.join(os.path.realpath(base), "proj")
            os.makedirs(proj)
            os.symlink("/usr/share", os.path.join(proj, "bad"))
            with self.assertRaises(ValueError):
                enb._cli.project.symlink_mounts(proj)

    def test_no_engine_message_lists_requirements(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            env = dict(os.environ, PYTHONPATH=ENB_ROOT, PATH=os.path.dirname(sys.executable),
                       ENB_CONTAINER_ENGINE="")
            result = subprocess.run([sys.executable, "-m", "enb", "run"], cwd=d, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            self.assertNotEqual(result.returncode, 0)
            text = plain(result.stdout)
            self.assertIn("Neither podman nor docker", text)
            self.assertIn("Python:", text)
            self.assertIn("pip packages", text)
            self.assertIn("numpy==", text)

    def _build(self, exit_status, level):
        import contextlib, io
        script = ("import sys\nprint('STEP 1/2: FROM python:3.13-slim')\n"
                  "print('STEP 2/2: RUN pip install -r /tmp/d.txt')\n"
                  "print('Collecting numpy  pip noise')\n"
                  "print('time=\"2026-11-06T18:29:04+01:00\" level=warning msg=\"can\\'t raise ambient capability "
                  "CAP_SETUID: operation not permitted\"', file=sys.stderr)\n"
                  f"print('ERROR: pip failed', file=sys.stderr)\nsys.exit({exit_status})\n")
        buffer = io.StringIO()
        logger = enb.logger
        original = logger.selected_log_level
        logger.selected_log_level = logger.name_to_level[level]
        try:
            with contextlib.redirect_stdout(buffer):
                status = enb._cli.project.run_build([sys.executable, "-c", script], ".")
        finally:
            logger.selected_log_level = original
        return status, re.sub(r"\x1b\[[0-9;]*m", "", buffer.getvalue())

    def test_build_levels_on_success(self):
        status, text = self._build(0, "message")
        self.assertEqual((status, text.strip()), (0, ""))
        status, text = self._build(0, "verbose")
        self.assertEqual(status, 0)
        self.assertIn("building the container", text)
        self.assertIn("the container is ready", text)
        for detail in ("step 1/2", "Collecting", "ERROR", "ambient"):
            self.assertNotIn(detail, text)
        status, text = self._build(0, "debug")
        self.assertIn("step 1/2", text)
        self.assertIn("step 2/2", text)
        for detail in ("Collecting numpy", "ERROR: pip failed", "ambient"):
            self.assertIn(detail, text)

    def test_build_errors_are_shown_at_any_level(self):
        status, text = self._build(3, "error")
        self.assertEqual(status, 3)
        self.assertIn("Collecting numpy", text)
        self.assertIn("ERROR: pip failed", text)
        self.assertIn("failed (status 3)", text)
        self.assertNotIn("ambient", text)
        self.assertNotIn("step 1/2", text)

    def test_split_run_args(self):
        split = enb._cli.project.split_run_args
        self.assertEqual(split([]), (None, False, None, [], [], None))
        self.assertEqual(split(["--opt", "3", "-v"]), (None, False, None, ["--opt", "3", "-v"], [], None))
        self.assertEqual(split(["1.5", "--opt", "3"]), (None, False, "1.5", ["--opt", "3"], [], None))
        self.assertEqual(split(["--dry-run", "--engine=docker", "s1_b", "--", "-x"]),
                         ("docker", True, "s1_b", ["-x"], [], None))
        self.assertEqual(split(["--engine", "podman", "--a", "b"]), ("podman", False, None, ["--a", "b"], [], None))
        self.assertEqual(split(["--engine-opts", "--shm-size=1g --cpus 2", "1.5", "--engine-opts", "x"]),
                         (None, False, "1.5", ["--engine-opts", "x"], ["--shm-size=1g", "--cpus", "2"], None))
        self.assertEqual(split(["--engine-opts=--memory 4g", "--dry-run"])[4], ["--memory", "4g"])
        self.assertEqual(split(["--symlink-depth", "5", "1.5"]), (None, False, "1.5", [], [], 5))
        self.assertEqual(split(["--symlink-depth=0"])[5], 0)
        # The old --opts name is an error (it used to be silently passed to the scripts), only in leading position
        for tokens in (["--opts", "--shm-size=1g", "1.5"], ["--opts=--shm-size=1g"], ["--dry-run", "--opts", "x"]):
            with self.assertRaisesRegex(ValueError, "--engine-opts"):
                split(tokens)
        self.assertEqual(split(["1.5", "--opts", "x"])[3], ["--opts", "x"])
        # A stage after the values of script options is an error, not "run every stage"
        for tokens in (["--ssh_csv", "c.csv", "--ray_port_count", "1000", "2.0"], ["--a", "b", "s1_x.py"],
                       ["--dry-run", "--a", "1", "0-2"]):
            with self.assertRaisesRegex(ValueError, "put the stage first"):
                split(tokens)
        self.assertEqual(split(["--a", "3", "-v"])[3], ["--a", "3", "-v"])
        self.assertEqual(split(["--a", "1", "--", "2.0"])[3], ["--a", "1", "--", "2.0"])

    @linux_only
    def test_dry_run_shows_shm_size_and_opts(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            text = plain(enb_cli("run", "--dry-run", cwd=d).stdout)
            self.assertIn("--shm-size=", text)
            text = plain(enb_cli("run", "--dry-run", "--engine-opts", "--shm-size=3g --cpus 2",
                                 cwd=d).stdout).replace("\n", "")
            self.assertIn("--shm-size=3g", text)
            self.assertIn("--cpus", text)
            self.assertEqual(text.count("--shm-size"), 1)

    def test_options_without_stage_go_to_all_scripts(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("s0_a.py", "s1_b.py"):
                open(os.path.join(d, name), "w").close()
            result = enb_cli("run", "--dry-run", "--alpha", "3", "-v", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            text = plain(result.stdout).replace(" ", "")
            self.assertIn("s0_a.py--alpha3-v", text)
            self.assertIn("s1_b.py--alpha3-v", text)

    def test_stage_order_is_numeric(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("s10_c.py", "s2_b.py", "s1.5_x.py", "s0_a.py", "notastage.py", "s3.py"):
                open(os.path.join(d, name), "w").close()
            self.assertEqual([n for _, n in enb._cli.project.list_stages(d)], ["s0_a.py", "s1.5_x.py", "s2_b.py", "s10_c.py"])

    def test_touch_stages_orders_modification_times(self):
        with tempfile.TemporaryDirectory() as d:
            names = ("s10_c.py", "s2_b.py", "s1.5_x.py", "s0_a.py", "notastage.py")
            for name in names:
                open(os.path.join(d, name), "w").close()
                os.utime(os.path.join(d, name), (1000, 1000))
            touched = enb._cli.project.touch_stages(d)
            order = [n for _, n in touched]
            self.assertEqual(order, ["s0_a.py", "s1.5_x.py", "s2_b.py", "s10_c.py"])
            times = [os.stat(os.path.join(d, n)).st_mtime_ns for n in order]
            self.assertEqual(times, sorted(times))
            self.assertEqual(len(set(times)), len(times))
            self.assertEqual(os.stat(os.path.join(d, "notastage.py")).st_mtime, 1000)
            result = enb_cli("touch", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(re.findall(r"s[\d.]+_\w+\.py", plain(result.stdout)), order)

    def test_stage_order_has_whole_number_after_the_point(self):
        """s4.10 comes after s4.9 (and s4.2), as the decimal part is a whole number and not a fraction."""
        names = ["s4.0_a.py", "s4.1_b.py", "s4.2_c.py", "s4.9_d.py", "s4.10_e.py", "s4.11_f.py", "s5_g.py"]
        with tempfile.TemporaryDirectory() as d:
            for name in reversed(names):
                open(os.path.join(d, name), "w").close()
                os.utime(os.path.join(d, name), (1000, 1000))
            self.assertEqual([n for _, n in enb._cli.project.list_stages(d)], names)
            self.assertEqual([n for _, n in enb._cli.project.touch_stages(d)], names)
            times = [os.stat(os.path.join(d, n)).st_mtime_ns for n in names]
            self.assertEqual(times, sorted(times))
            stages = enb._cli.project.list_stages(d)
            select = enb._cli.project.select_stages
            self.assertEqual([n for _, n in select(stages, "4.10")], ["s4.10_e.py"])
            self.assertEqual([n for _, n in select(stages, "4.1")], ["s4.1_b.py"])
            self.assertEqual([n for _, n in select(stages, "4.2-4.10")], names[2:5])
            self.assertEqual([n for _, n in select(stages, "4")], names[:6])

    def test_select_stages(self):
        N = enb._cli.project.StageNumber.parse
        stages = [(N("0"), "s0_a.py"), (N("0.5"), "s0.5_b.py"), (N("1"), "s1_c.py"), (N("1.5"), "s1.5_d.py"), (N("2"), "s2_e.py")]
        # An exact decimal selector, with or without the leading "s", matches only that substage
        self.assertEqual(enb._cli.project.select_stages(stages, "1.5"), [(N("1.5"), "s1.5_d.py")])
        self.assertEqual(enb._cli.project.select_stages(stages, "s1.5"), [(N("1.5"), "s1.5_d.py")])
        # A bare integer, with or without the leading "s", matches every substage of that group
        self.assertEqual(enb._cli.project.select_stages(stages, "0"), [(N("0"), "s0_a.py"), (N("0.5"), "s0.5_b.py")])
        self.assertEqual(enb._cli.project.select_stages(stages, "s0"), [(N("0"), "s0_a.py"), (N("0.5"), "s0.5_b.py")])
        self.assertEqual(enb._cli.project.select_stages(stages, "s0.0"), [(N("0"), "s0_a.py")])
        # A bare integer range selects every substage of every group in it, inclusive
        self.assertEqual(enb._cli.project.select_stages(stages, "0-1"), stages[:4])
        self.assertEqual(enb._cli.project.select_stages(stages, "s0-1"), stages[:4])
        self.assertEqual(enb._cli.project.select_stages(stages, "1-2"), stages[2:])
        self.assertEqual(enb._cli.project.select_stages(stages, "some/dir/s0_a.py"), [(N("0"), "s0_a.py")])
        self.assertEqual(enb._cli.project.select_stages(stages, "s0_a"), [(N("0"), "s0_a.py")])
        self.assertEqual(enb._cli.project.select_stages(stages), stages)
        with self.assertRaises(ValueError):
            enb._cli.project.select_stages(stages, "7")

    def test_run_dir_is_in_the_config_dir_named_after_the_project_path(self):
        run_dir = enb._cli.project.project_run_dir("/some/where/my project")
        self.assertEqual(os.path.dirname(os.path.dirname(run_dir)), enb.user_config_dir)
        self.assertEqual(os.path.basename(run_dir), "-some-where-my project")

    def test_clean_removes_the_container_definition_and_the_local_build_context(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            self.assertEqual(enb_cli("run", "--dry-run", cwd=d).returncode, 0)
            self.assertTrue(os.path.isdir(enb._cli.project.project_run_dir(d)))
            os.makedirs(enb._cli.project.local_build_dir(d), exist_ok=True)
            result = enb_cli("clean", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertFalse(os.path.exists(enb._cli.project.project_run_dir(d)))
            self.assertFalse(os.path.exists(enb._cli.project.local_build_dir(d)))
            self.assertTrue(os.path.isfile(os.path.join(d, "s0_a.py")))
            self.assertIn("Nothing to remove", plain(enb_cli("clean", cwd=d).stdout))

    def test_clean_all_removes_what_enb_run_keeps_for_every_project(self):
        enb_history = "pip install --no-cache-dir -r /tmp/dependencies.txt"
        images = [
            # id, repository, parent, history, used by a container
            ["base", "docker.io/library/python", None, "CMD python3", False],
            ["layer", "<none>", "base", enb_history, False],
            ["one", "localhost/enb-run-one", "layer", enb_history, False],
            ["busy", "enb-run-busy", "base", enb_history, True],
            ["orphan", "<none>", "base", "COPY dir:0 in /opt/enb_src", False],
            ["foreign", "<none>", "base", "pip install torch", False],
            ["other", "localhost/music", "base", "pip install torch", False],
        ]
        with tempfile.TemporaryDirectory() as d:
            # A fake engine, the only one in the PATH, so that no real image can be removed
            state = os.path.join(d, "images.json")
            with open(state, "w") as f:
                json.dump(images, f)
            engine = os.path.join(d, "podman")
            with open(engine, "w") as f:
                f.write(f"#!{sys.executable}\nimport json, sys\nstate = {state!r}\n" + FAKE_ENGINE)
            os.chmod(engine, 0o755)
            definitions = [enb._cli.project.project_run_dir(os.path.join(d, name)) for name in ("a", "b")]
            context = enb._cli.project.local_build_dir(os.path.join(d, "a"))
            for path in definitions + [context]:
                os.makedirs(path)

            with unittest.mock.patch.dict(os.environ, PATH=d, ENB_CONTAINER_ENGINE=""):
                result = enb_cli("clean", "--all", cwd=d)

            self.assertEqual(result.returncode, 0, result.stdout)
            with open(state) as f:
                self.assertEqual({image[0] for image in json.load(f)}, {"base", "busy", "foreign", "other"})
            for path in definitions + [context]:
                self.assertFalse(os.path.exists(path), path)
            self.assertIn("Removed 3 images", plain(result.stdout))
            self.assertIn("enb-run-busy:latest", plain(result.stdout))

    def test_run_dry_run_creates_container_if_missing(self):
        with tempfile.TemporaryDirectory() as d:
            open(os.path.join(d, "s0_a.py"), "w").close()
            open(os.path.join(d, "s1_b.py"), "w").close()
            result = enb_cli("run", "--dry-run", cwd=d)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertTrue(os.path.isfile(os.path.join(enb._cli.project.project_run_dir(d), "Containerfile")))
            self.assertLess(result.stdout.index("s0_a.py"), result.stdout.index("s1_b.py"))
            single = enb_cli("run", "--dry-run", "1", cwd=d)
            self.assertIn("s1_b.py", single.stdout)
            self.assertNotIn("s0_a.py", single.stdout.split("build")[-1])
            with_args = enb_cli("run", "--dry-run", "1", "--alpha", "x y", "-v", cwd=d)
            self.assertEqual(with_args.returncode, 0, with_args.stdout)
            self.assertIn("s1_b.py--alpha'xy'-v", plain(with_args.stdout).replace(" ", ""))
            self.assertNotEqual(enb_cli("run", "9", "--dry-run", cwd=d).returncode, 0)



class TestImageName(unittest.TestCase):
    def test_folders_with_the_same_name_have_different_images(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            first, second = os.path.join(one, "exp"), os.path.join(two, "exp")
            os.mkdir(first)
            os.mkdir(second)
            self.assertRegex(enb._cli.project.image_name(first), r"^enb-run-exp-[0-9a-f]{8}$")
            self.assertNotEqual(enb._cli.project.image_name(first), enb._cli.project.image_name(second))
            self.assertEqual(enb._cli.project.image_name(first), enb._cli.project.image_name(first + "/../exp"))


if __name__ == '__main__':
    unittest.main()
