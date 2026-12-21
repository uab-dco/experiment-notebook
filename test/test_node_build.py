#!/usr/bin/env python3
"""Tests for the nodes that build the image themselves (image_source=build, enb/parallel/_node_build.py).
No ssh nor container engine is needed: they are replaced by a fake that keeps the images of the head and of the node.
"""
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

import enb
import enb._cli.project
import enb.parallel._cluster
import enb.parallel._node_build

BASE_DIGEST = "sha256:" + "d" * 64
PINNED_BASE = "docker.io/library/python@" + BASE_DIGEST
CONTAINERFILE = """FROM python:3.13-slim
COPY dependencies.txt /tmp/dependencies.txt
RUN pip install --no-cache-dir -r /tmp/dependencies.txt
COPY enb_src /opt/enb_src
RUN pip install --no-cache-dir --no-deps -e /opt/enb_src
"""
VERSIONS = dict(
    python="3.13.5",
    packages={"enb": "2.0.0", "numpy": "2.5.4", "ray": "2.58.2", "six": "1.17.0", "tool": "0.3"},
    freeze=["# Editable install with no version control (enb==2.0.0)", "-e /opt/enb_src", "numpy==2.5.4",
            "ray==2.58.2", "six @ https://example.org/six-1.17.0.tar.gz#sha256=ab", "tool @ file:///opt/tool"])


def write(directory, name, text):
    path = os.path.join(directory, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as output:
        output.write(text)
    return path


class FakeEngines:
    """Replacement of enb.parallel._cluster.run: a head with podman and one node, reached by ssh, with its images."""

    def __init__(self):
        self.calls = []
        #: {name or id: (layers, RepoDigests)} of the images of the head, besides the project one
        self.head_images = {"python:3.13-slim": (["base"], ["docker.io/library/python@" + BASE_DIGEST])}
        self.pulled = None
        self.head_layers = ["base", "packages"]
        self.head_id = "sha256:head"
        self.head_versions = VERSIONS
        #: {name: (id, label)} of the images of the node
        self.node_images = {}
        self.node_versions = VERSIONS
        self.archives = []
        self.builds = 0
        self.build_status = (0, "")
        self.build_timeouts = []

    def texts(self):
        return [" ".join(c) for c in self.calls]

    def __call__(self, command, input_pipe_from=None, input_text=None):
        self.calls.append(list(command))
        if command[0] == "rsync":
            return 0, ""
        if command[0] != "ssh":
            return self.head(command[1:])
        remote = command[-1]
        if input_pipe_from is not None:
            if input_pipe_from[0] == "cat":
                with tarfile.open(input_pipe_from[1]) as archive:
                    self.archives.append({member.name: archive.extractfile(member).read().decode()
                                          for member in archive.getmembers() if member.isfile()})
            return 0, ""
        return self.node(shlex.split(remote))

    def head(self, args):
        if args[:2] == ["image", "inspect"]:
            template, name = args[3], args[4]
            if template == "{{.Id}}":
                return 0, self.head_id + "\n"
            if name == "enb-run-p":
                return 0, json.dumps(dict(layers=self.head_layers, digests=[])) + "\n"
            if name not in self.head_images:
                return 1, "no such image"
            layers, digests = self.head_images[name]
            return 0, json.dumps(dict(layers=layers, digests=digests)) + "\n"
        if args[0] == "images":
            return 0, "".join(f"{name} docker.io/library/python\n" for name in self.head_images if ":" not in name)
        if args[0] == "pull":
            if self.pulled:
                self.head_images[args[1]] = self.pulled
            return 0, ""
        if args[0] == "run":
            return 0, "a warning\n" + enb.parallel._node_build.VERSIONS_MARKER + json.dumps(self.head_versions) + "\n"
        raise AssertionError(args)

    def node(self, args):
        if args[1:3] == ["image", "inspect"]:
            template, name = args[4], args[5]
            if name not in self.node_images:
                return 1, "no such image"
            identifier, label = self.node_images[name]
            return 0, "enb_value=" + (identifier if template.endswith("{{.Id}}") else label) + "\n"
        if args[1:2] == ["ps"]:
            return 0, "abcdef\n"
        if args[1:2] == ["build"]:
            self.build_timeouts.append(getattr(enb.parallel._cluster._Commands.context, "timeout", None))
            self.builds += 1
            if self.build_status[0] == 0:
                label = args[args.index("--label") + 1].split("=", 1)[1]
                self.node_images[args[args.index("-t") + 1]] = (f"sha256:built{self.builds}", label)
            return self.build_status
        if args[1:2] == ["run"]:
            return 0, enb.parallel._node_build.VERSIONS_MARKER + json.dumps(self.node_versions) + "\n"
        if args[1:2] == ["tag"]:
            self.node_images[args[3]] = self.node_images[args[2]]
        elif args[1:2] == ["rmi"]:
            self.node_images.pop(args[2], None)
        return 0, ""


class NodeBuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.context = os.path.join(self.tmp.name, "context")
        write(self.context, "Containerfile", CONTAINERFILE)
        write(self.context, "dependencies.txt", "numpy\nray\n")
        write(self.context, "enb_src/enb/__init__.py", "# enb\n")
        write(self.context, "enb_src/enb/__pycache__/x.pyc", "")
        self.record_path = os.path.join(self.tmp.name, "run", "image_versions.json")
        os.makedirs(os.path.dirname(self.record_path))
        self.engines = FakeEngines()
        patcher = mock.patch.object(enb.parallel._cluster, "run", self.engines)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.node = enb.parallel._cluster.ClusterNode("node4", "10.42.0.2", "10.42.0.1", image_source="build")

    def node_build(self):
        return enb.parallel._node_build.NodeBuild("podman", "enb-run-p", self.context, self.record_path)

    def ensure(self):
        """What a new `enb run` does for the node."""
        return enb.parallel._cluster.ensure_image(self.node, "podman", "enb-run-p", self.node_build())


class TestColumn(unittest.TestCase):
    def read(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            path = write(tmp, "c.csv", "address,node_ip,image_source,image\nhead,10.0.0.1,,\n" + text)
            return enb.parallel._cluster.read_cluster_csv(path, ["10.0.0.1"])

    def test_values(self):
        nodes = self.read("a,10.0.0.2,,\nb,10.0.0.3,Build,\nc,10.0.0.4,send,reg/x:1\nd,10.0.0.5,,reg/x:1\ne,10.0.0.6,SEND,\n")
        # build is the default; a node with an image of its own is neither built for nor sent anything
        self.assertEqual(["build", "build", "send", "send", "send"], [n.image_source for n in nodes])
        with tempfile.TemporaryDirectory() as tmp:
            path = write(tmp, "c.csv", "address,node_ip\nhead,10.0.0.1\na,10.0.0.2\n")
            self.assertEqual("build", enb.parallel._cluster.read_cluster_csv(path, ["10.0.0.1"])[0].image_source)

    def test_invalid(self):
        with self.assertRaisesRegex(ValueError, "Invalid image_source.*row a.*'pull'"):
            self.read("a,10.0.0.2,pull,\n")
        with self.assertRaisesRegex(ValueError, "both an image and image_source=build"):
            self.read("a,10.0.0.2,build,reg/x:1\n")


class TestBuildInNode(NodeBuildTest):
    def test_only_the_build_inputs_are_sent_and_the_node_builds(self):
        self.assertTrue(self.ensure())
        texts = self.engines.texts()
        self.assertFalse(any("load" in t.split()[-2:] or "save" in t.split() for t in texts))
        archive, = self.engines.archives
        self.assertEqual({"Containerfile", "enb_constraints.txt", "dependencies.txt", "enb_src/enb/__init__.py"},
                         set(archive))
        containerfile = archive["Containerfile"].splitlines()
        self.assertEqual([f"FROM {PINNED_BASE}", "COPY enb_constraints.txt /opt/enb_constraints.txt",
                          "ARG PIP_CONSTRAINT=/opt/enb_constraints.txt"], containerfile[:3])
        self.assertEqual(CONTAINERFILE.splitlines()[1:], containerfile[3:])
        # The versions of the head, not what dependencies.txt says, and nothing of enb
        self.assertEqual("numpy==2.5.4\nray==2.58.2\nsix==1.17.0\ntool==0.3\n", archive["enb_constraints.txt"])
        label = self.engines.node_images["enb-run-p"][1]
        build, = [t for t in texts if "podman build" in t]
        self.assertIn(f"-t enb-run-p:enb-building --label enb.node_build_inputs={label}", build)
        self.assertNotIn("enb-run-p:enb-building", self.engines.node_images)
        self.assertTrue(any(t.endswith('rm -rf "$HOME"/.config/enb/node_build/enb-run-p') for t in texts))
        with open(self.record_path) as record_file:
            record = json.load(record_file)
        self.assertEqual(("3.13.5", "sha256:head", {"python:3.13-slim": PINNED_BASE}),
                         (record["python"], record["image_id"], record["bases"]))
        self.assertEqual(VERSIONS["freeze"], record["freeze"])

    def test_nothing_is_built_while_the_inputs_do_not_change(self):
        self.ensure()
        del self.engines.calls[:]
        self.assertFalse(self.ensure())
        self.assertEqual((1, 1), (self.engines.builds, len(self.engines.archives)))
        # the versions of the same head image are not read again
        self.assertFalse(any(t.startswith("podman run") for t in self.engines.texts()))

    def test_changed_inputs_are_built_and_the_replaced_image_is_removed(self):
        self.ensure()
        write(self.context, "enb_src/enb/__init__.py", "# enb, changed\n")
        self.assertTrue(self.ensure())
        self.assertEqual(2, self.engines.builds)
        self.assertEqual(1, len([t for t in self.engines.texts() if t.endswith("podman rmi sha256:built1")]))
        self.assertEqual("sha256:built2", self.engines.node_images["enb-run-p"][0])

    def test_an_image_sent_before_is_replaced(self):
        self.engines.node_images["enb-run-p"] = ("sha256:sent", "")
        self.assertTrue(self.ensure())
        self.assertTrue(any(t.endswith("podman rmi sha256:sent") for t in self.engines.texts()))

    def test_other_versions_are_refused_naming_them_and_not_built_again(self):
        self.engines.node_images["enb-run-p"] = ("sha256:sent", "")
        self.engines.node_versions = dict(python="3.13.6", freeze=[],
                                          packages=dict(VERSIONS["packages"], ray="2.59.0", extra="1"))
        del self.engines.node_versions["packages"]["six"]
        for _ in range(2):
            with self.assertRaises(RuntimeError) as context:
                self.ensure()
            message = str(context.exception)
            self.assertIn("python: 3.13.5 in the head, 3.13.6 in the node; ray: 2.58.2 in the head, 2.59.0", message)
            self.assertIn("extra: not installed in the head, 1 in the node", message)
            self.assertIn("six: 1.17.0 in the head, not installed in the node", message)
        self.assertEqual(1, self.engines.builds)
        # the image that the node had is kept
        self.assertEqual("sha256:sent", self.engines.node_images["enb-run-p"][0])
        self.assertFalse(any(t.endswith("rmi sha256:sent") for t in self.engines.texts()))

    def test_a_failed_build_tells_why(self):
        self.engines.build_status = (1, "STEP 1/9\nERROR: no route to the index\n")
        with self.assertRaisesRegex(RuntimeError, r"Cannot build the image in node4 \(status 1\): ERROR: no route"):
            self.ensure()
        self.assertNotIn("enb-run-p", self.engines.node_images)

    def cluster(self, *nodes):
        for name, value in (("mount_project", mock.MagicMock()), ("wait_for_head", mock.Mock(return_value=True))):
            patcher = mock.patch.object(enb.parallel._cluster, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(enb.parallel._cluster.time, "sleep", lambda *_: None)
        patcher.start()
        self.addCleanup(patcher.stop)
        return enb.parallel._cluster.Cluster(list(nodes), "podman", "enb-run-p", self.tmp.name, 11000, 1000,
                                             node_build=self.node_build())

    def test_checking_does_not_wait_for_a_build(self):
        """The stage starts without a node that has to build its image: its link builds it and joins it."""
        self.engines.build_status = (1, "ERROR: disk full")  # not even tried before the first stage
        cluster = self.cluster(self.node)
        self.assertEqual([], cluster.check_nodes())
        self.assertEqual(0, self.engines.builds)
        self.assertEqual({}, cluster.absent)

    def test_the_node_is_building_and_then_joined(self):
        cluster = self.cluster(self.node)
        self.assertEqual([], cluster.check_nodes())
        link, = cluster.create_links()
        seen = []
        real = enb.parallel._cluster.ensure_image

        def spy(*args, **kwargs):
            seen.append(link.state)
            return real(*args, **kwargs)

        with mock.patch.object(enb.parallel._cluster, "ensure_image", spy):
            link.step()
        self.assertEqual(["building"], seen)
        self.assertEqual(("joined", 1), (link.state, self.engines.builds))
        self.assertIsNone(getattr(enb.parallel._cluster._Commands.context, "timeout", None))

    def test_a_node_with_the_current_image_is_checked_completely(self):
        cluster = self.cluster(self.node)
        cluster.create_links()[0].step()  # builds it
        self.assertFalse(cluster.needs_build(self.node))
        builds = self.engines.builds
        self.assertEqual([], cluster.check_nodes())
        self.assertEqual(builds, self.engines.builds)
        self.assertTrue(any("run" in c[-1] and "--rm" in c[-1] for c in self.engines.calls),
                        "the container of the check is run")

    def test_a_node_whose_build_fails_is_tried_again_while_the_stage_runs(self):
        cluster = self.cluster(self.node)
        link, = cluster.create_links()
        self.engines.build_status = (1, "ERROR: no network")
        self.assertIsNotNone(link.step())
        self.assertEqual("error", link.state)
        self.assertIn("no network", link.error)
        self.engines.build_status = (0, "")
        link.step()
        self.assertEqual(("joined", 2), (link.state, self.engines.builds))

    def test_each_node_as_its_row_says(self):
        other = enb.parallel._cluster.ClusterNode("node5", "10.42.0.3", "10.42.0.1", image_source="send")
        cluster = self.cluster(self.node, other)
        with mock.patch.object(enb.logger, "verbose") as verbose:
            for link in cluster.create_links():
                link.step()
        verbose.assert_not_called()  # nothing is printed while a stage runs
        texts = self.engines.texts()
        self.assertEqual(["node5"], [c[-2] for c in self.engines.calls if c[-1] == "podman load"])
        self.assertEqual(1, len([t for t in texts if "podman build" in t and "node4" in t]))
        self.assertEqual(2, len([t for t in texts if "run -d" in t]))
        dry_run = "\n".join(cluster.dry_run_commands())
        self.assertIn("node4 builds the image itself", dry_run)
        self.assertIn("podman build -t enb-run-p:enb-building", dry_run)
        self.assertIn("node5 'podman load'", dry_run)
        self.assertEqual(1, dry_run.count("'podman load'"))


class TestBaseImage(NodeBuildTest):
    def base(self):
        return self.node_build().inputs().containerfile.split()[1]

    def test_the_tag_names_a_newer_image_and_the_old_one_is_still_there(self):
        self.engines.head_images = {"python:3.13-slim": (["new"], ["docker.io/library/python@sha256:new"]),
                                    "old": (["base"], ["docker.io/library/python@" + BASE_DIGEST])}
        self.assertEqual(PINNED_BASE, self.base())
        self.assertFalse(any("pull" in c for c in self.engines.calls))

    def test_the_base_is_not_in_the_store_of_the_head(self):
        # as with docker, that builds with buildkit; its RepoDigests have no registry
        self.engines.head_images = {}
        self.engines.pulled = (["base"], ["python@" + BASE_DIGEST])
        self.assertEqual(PINNED_BASE, self.base())

    def test_the_base_cannot_be_told(self):
        self.engines.head_images = {}
        self.engines.pulled = (["newer"], ["python@sha256:new"])
        with self.assertRaisesRegex(RuntimeError, r"Cannot tell the registry digest.*python:3.13-slim.*\.build\.sha256"):
            self.ensure()
        self.assertEqual(0, self.engines.builds)

    def test_multi_stage_and_variables(self):
        containerfile = ("FROM debian:13 AS tools\nRUN echo \\\nFROM nothing\n"
                         "FROM --platform=linux/amd64 python:3.13-slim AS base\n"
                         "FROM base\nCOPY --from=tools /x /x\n")
        self.assertEqual((["debian:13", "python:3.13-slim"], "python:3.13-slim"),
                         enb.parallel._node_build.external_bases(containerfile))
        lines = enb.parallel._node_build.node_containerfile(
            containerfile, {"python:3.13-slim": PINNED_BASE}).splitlines()
        self.assertIn(f"FROM --platform=linux/amd64 {PINNED_BASE} AS base", lines)
        self.assertIn("FROM debian:13 AS tools", lines)
        self.assertIn("FROM nothing", lines)
        self.assertEqual(3, lines.count("ARG PIP_CONSTRAINT=/opt/enb_constraints.txt"))
        write(self.context, "Containerfile", "ARG V=3.13\nFROM python:${V}-slim\n")
        with self.assertRaisesRegex(RuntimeError, "uses a variable"):
            self.node_build().inputs()

    def test_repositories(self):
        for given, expected in (("python", "docker.io/library/python"), ("docker.io/python", "docker.io/library/python"),
                                ("user/x", "docker.io/user/x"), ("quay.io/x/y", "quay.io/x/y"),
                                ("localhost:5000/x", "localhost:5000/x")):
            self.assertEqual(expected, enb.parallel._node_build.qualified_repository(given))
        self.assertEqual("localhost:5000/x", enb.parallel._node_build.split_repository("localhost:5000/x:1@sha256:a"))


class TestInTheShell(unittest.TestCase):
    def test_the_node_receives_the_inputs_in_an_empty_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            write(tmp, "src/enb_src/enb/a.py", "x = 1\n")
            write(tmp, "src/dependencies.txt", "numpy\n")
            inputs = enb.parallel._node_build.BuildInputs(
                "FROM x\n", "numpy==1\n", (("dependencies.txt", os.path.join(tmp, "src", "dependencies.txt")),
                                          ("enb_src", os.path.join(tmp, "src", "enb_src"))), {}, "hash")
            archive = os.path.join(tmp, "a.tar.gz")
            enb.parallel._node_build.write_archive(inputs, archive)
            folder = os.path.join(tmp, "home", ".config", "enb", "node_build", "enb-run-my p")
            write(folder, "left_over", "")
            with open(archive, "rb") as archive_file:
                subprocess.run(["sh", "-c", enb.parallel._node_build.receive_command("enb-run-my p")],
                               stdin=archive_file, env=dict(os.environ, HOME=os.path.join(tmp, "home")), check=True)
            self.assertEqual({"Containerfile", "enb_constraints.txt", "dependencies.txt", "enb_src"},
                             set(os.listdir(folder)))
            with open(os.path.join(folder, "enb_src", "enb", "a.py")) as received:
                self.assertEqual("x = 1\n", received.read())

    def test_versions_of_a_python_environment(self):
        output = subprocess.run([sys.executable, "-c", enb.parallel._node_build.VERSIONS_CODE], check=True,
                                stdout=subprocess.PIPE, text=True).stdout
        versions = enb.parallel._node_build.parse_versions(output)
        self.assertEqual("%d.%d.%d" % sys.version_info[:3], versions["python"])
        self.assertIn("numpy", versions["packages"])
        self.assertTrue(any(line.lower().startswith("numpy") for line in versions["freeze"]))


class TestRunProject(unittest.TestCase):
    def test_build_inputs_only_if_a_node_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            for value, expected in (("build", True), ("send", False)):
                path = write(tmp, "c.csv", f"address,node_ip,image_source\nhead,10.42.0.1,\nnode4,10.42.0.2,{value}\n")
                with mock.patch.object(enb.parallel._cluster, "local_addresses", return_value={"10.42.0.1"}):
                    cluster, _ = enb._cli.project._create_cluster(path, [], "docker", tmp, [], dry_run=True)
                self.assertEqual(expected, cluster.node_build is not None)
                if expected:
                    self.assertEqual(enb._cli.project.local_build_dir(tmp), cluster.node_build.context_dir)
                    self.assertEqual(os.path.join(enb._cli.project.project_run_dir(tmp), "image_versions.json"),
                                     cluster.node_build.record_path)


if __name__ == "__main__":
    unittest.main()
