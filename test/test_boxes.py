#!/usr/bin/env python3
"""Tests for the boxes of the console: the settings shown at the start and `enb.report_table` (enb/_console/boxes.py).
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/13"

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

from full_glyphs import setUpModule  # pylint: disable=unused-import
import enb
from enb._console import boxes, reporting
from main_guard import guard

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STAGE = "s3.4_performance_runs_landsat"

MOCKUP = """\
╭─ enb @ /data/paper123_exp ───────────────────────────────────────╮
╰──────────────────────────────────────────────────────────────────╯"""  # the dataset and the limits are not here


FILTERS = [dict(node_ip="192.0.2.11", pattern="a|b|c|d|e|f|g"), dict(node_ip="192.0.2.14", pattern="h|i|j|k|l|m")]


def settings_data(**changes):
    data = dict(
        stage=f"{STAGE}.py", project=".", datasets={"/data/paper123_datasets": {"all files": None}},
        persistence=dict(folder="/data/paper123_exp/final/persistence", save_period_s=300),
        outputs=dict(plots=f"plots/{STAGE}", analysis=f"analysis/{STAGE}"),
        computing=dict(cpu_limit=20, memory_limit="off", cluster="cluster.csv"),
        run=dict(quick="off", force=False, render_only=False, cohort="all"))
    data.update(changes)
    return data


def ray_snapshot():
    return [dict(node_id="h", ip="192.0.2.13", hostname="head-host", name="head-host", head=True, cpus=20, running=0),
            dict(node_id="a", ip="192.0.2.11", hostname="a", name="192.0.2.11", head=False, cpus=4, running=0),
            dict(node_id="b", ip="192.0.2.14", hostname="b", name="192.0.2.14", head=False, cpus=8, running=0)]


def node_states(**changes):
    return [dict(dict(name=node["ip"], ip=node["ip"], state="joined", since=None, error=None, next_retry=None),
                 **changes.get(node["node_id"], {}))
            for node in ray_snapshot()[1:]]


@contextlib.contextmanager
def option(name, value):
    """Set an option of enb while the block runs."""
    previous = getattr(enb.config.options, name)
    setattr(enb.config.options, name, value)
    try:
        yield
    finally:
        setattr(enb.config.options, name, previous)


def with_filters(filters=FILTERS):
    return mock.patch.dict(os.environ, {enb.parallel._ray.CLUSTER_FILTERS_VARIABLE: json.dumps(filters)})


class Recorder(reporting.Reporter):
    def __init__(self, log_level="debug"):
        self.log_level = log_level
        self.messages = []

    def on_log(self, message):
        self.messages.append(message)


class RecorderCase(unittest.TestCase):
    def recorder(self, log_level="debug"):
        recorder = Recorder(log_level)
        reporting.Reporters.log.append(recorder)
        self.addCleanup(reporting.Reporters.log.remove, recorder)
        return recorder


class TestStartupBox(unittest.TestCase):
    def test_the_box_has_the_settings(self):
        data = dict(kind="startup", settings=settings_data(), nodes=[], project_path="/data/paper123_exp")
        self.assertEqual(MOCKUP, boxes.box_text(data, width=68))  # the logged box has no machines: they go stale

    def test_without_a_cluster_there_is_no_cluster_section(self):
        settings = settings_data(computing=dict(cpu_limit=20, memory_limit="off", cluster="none"))
        text = boxes.box_text(dict(kind="startup", settings=settings, nodes=[]))
        self.assertNotIn("cluster", text)
        self.assertEqual([80] * 2, [len(line) for line in text.split("\n")])
        self.assertNotIn("\x1b", text)

    def test_only_the_standard_settings_are_shown_and_what_is_not_the_default(self):
        settings = settings_data(project="sub/dir", run=dict(quick=2, force=True, render_only=True, cohort="scenes"),
                                 datasets={"data": {"scenes": 2, "masks": 1}, "other": {"all": 4}})
        text = boxes.box_text(dict(kind="startup", settings=settings, nodes=[]), width=100)
        self.assertIn("options    cohort scenes · quick 2 · force · render only", text)
        for hidden in ("datasets", "plots", "analysis", "persistence", "project", "cluster"):
            self.assertNotIn(hidden, text)
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[]), width=100)
        self.assertNotIn("options", text)  # all the defaults

    def test_a_narrow_box_keeps_the_width(self):
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[]), width=44)
        self.assertEqual({44}, {len(line) for line in text.split("\n")})


class TestRunBox(unittest.TestCase):
    NODES = [dict(name="head-host", head=True, cpus=None, ram_floor=0.1, datasets=".*", note=None),
             dict(name="192.0.2.11", head=False, cpus=8, ram_floor=0.2, datasets="mhdc|a|b|c|d", note=None),
             dict(name="192.0.2.14", head=False, cpus=None, ram_floor=None, datasets="a|b|c",
                  note="does not answer (No route): tried again later")]

    def box(self, nodes=None, width=68, **changes):
        data = dict(kind="run", title=STAGE, container="up to date", nodes=self.NODES if nodes is None else nodes)
        return boxes.box_text(dict(data, **changes), width=width)

    def test_the_machines_as_configured_and_the_note_of_the_one_that_did_not_answer(self):
        text = self.box(width=80)
        self.assertRegex(text, r"head-host +head +all CPUs +memory limit 90% +all datasets")
        self.assertRegex(text, r"192\.0\.2\.11 +node +8 CPUs +memory limit 80% +custom filter")
        self.assertRegex(text, r"192\.0\.2\.14 +node +all CPUs +custom filter")
        self.assertIn("does not answer (No route): tried again later", text)
        self.assertIn("cluster · 3 machines", text)
        for stale in ("joined", "joining", "down", "building"):
            self.assertNotIn(stale, text)

    def test_without_nodes_there_is_only_the_container(self):
        text = self.box(nodes=[], container="built")
        self.assertIn("container  built", text)
        self.assertNotIn("cluster", text)

    def test_the_width_is_kept(self):
        for width in (44, 68, 120):
            with self.subTest(width=width):
                self.assertEqual({width}, {len(line) for line in self.box(width=width).split("\n")})


    def test_the_filters_of_the_nodes(self):
        with with_filters():
            nodes = reporting.merge_nodes(ray_snapshot(), node_states())
        self.assertEqual([".*", "a|b|c|d|e|f|g", "h|i|j|k|l|m"], [node["datasets"] for node in nodes])
        for pattern, shown in ((".*", "all datasets"), (None, "all datasets"), ("mhdc", "custom filter"),
                               ("raw/(a|b)", "custom filter"), ("lowres=^raw/low", "lowres"),
                               ("cohort:scenes", "cohort scenes"), ("cohort:a|b", "cohorts a, b"),
                               ("cohort:a|b|c|d", "4 cohorts")):
            self.assertEqual(shown, boxes.describe_filter(pattern), pattern)


class TestShowOnce(RecorderCase):
    def show(self, **ray):
        enb._console.settings._shown = False
        self.addCleanup(setattr, enb._console.settings, "_shown", True)
        recorder = self.recorder()
        for name, value in ray.items():
            patch = mock.patch.object(enb.parallel._ray, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        with with_filters(), contextlib.redirect_stdout(io.StringIO()):
            enb._console.settings.show_once()
            enb._console.settings.show_once()
        return [message for message in recorder.messages if message.data]

    def test_once_with_the_data_of_the_box(self):
        messages = self.show(nodes_snapshot=ray_snapshot(), cluster_node_states=node_states())
        self.assertEqual(1, len(messages))
        message = messages[0]
        self.assertEqual("verbose", message.level)
        data = json.loads(json.dumps(message.data))  # plain values only
        self.assertEqual("startup", data["kind"])
        self.assertEqual(data["settings"], json.loads(json.dumps(enb.settings().as_dict())))
        self.assertEqual([], data["nodes"])  # the machines are in the progress box, live
        self.assertEqual(message.text, boxes.box_text(message.data))
        self.assertNotIn("CPUs ·", message.text.split("computing")[0])

    def test_nothing_in_a_worker(self):
        self.assertEqual([], self.show(is_parallel_process=True))


class TestRayStartMessages(RecorderCase):
    """What was printed while ray was started goes to the debug log, as the box of the settings tells it, except the
    line that says what is waited for (see enb._console.startup)."""

    def test_only_debug_messages_and_what_is_waited_for(self):
        _ray = enb.parallel._ray
        ray = mock.MagicMock()
        ray.is_initialized.return_value = False
        ray.nodes.return_value = [dict(Alive=True, NodeManagerAddress=ip, Resources=dict(CPU=4))
                                  for ip in ("10.0.0.1", "10.0.0.2")]
        ray.cluster_resources.return_value = dict(CPU=8)
        recorder = self.recorder()
        environment = {_ray.CLUSTER_HEAD_IP_VARIABLE: "10.0.0.1", _ray.CLUSTER_NODES_VARIABLE: "1"}
        options = mock.MagicMock(ray_port=11000, ray_port_count=500, ray_temp_dir=None, ray_head_cpus=None,
                                 cpu_limit=None, ray_object_store_gb=None, disable_swap=True,
                                 _initial_module_names=list(sys.modules))
        with mock.patch.dict(os.environ, environment), \
                mock.patch.object(_ray, "ray", ray, create=True), \
                mock.patch.object(_ray, "is_ray_enabled", return_value=True), \
                mock.patch.object(_ray, "clean_stale_sessions"), mock.patch.object(_ray, "warn_if_low_space"), \
                mock.patch.object(_ray.subprocess, "getstatusoutput", return_value=(0, "")), \
                mock.patch.object(_ray, "_head_node", None), \
                mock.patch.object(_ray, "options", options), \
                contextlib.redirect_stdout(io.StringIO()):
            _ray.init_ray()
        texts = [message.text for message in recorder.messages]
        for expected in ("Initializing ray cluster", "Stoping any previous", "Starting ray",
                         "Initializing ray client", "Waiting for the nodes of the cluster", "cluster consists of 2"):
            self.assertTrue(any(expected in text for text in texts), (expected, texts))
        self.assertEqual({"debug"}, {message.level for message in recorder.messages
                                     if not message.text.startswith(("Starting ray...", "Waiting for the nodes"))})


class TestReportTable(RecorderCase):
    def test_no_table_after_a_failed_row(self):
        with mock.patch.object(enb.tables, "has_failed_rows", return_value=True), \
                mock.patch.object(boxes, "log_box") as log_box:
            enb.report_table("Summary", [dict(a=1)])
        log_box.assert_not_called()

    def report(self, title, rows):
        recorder = self.recorder(log_level=None)
        output = io.StringIO()
        with mock.patch.object(enb._console.progress.ConsoleReporter, "console", None), \
                mock.patch.object(enb.logger, "selected_log_level", enb.logger.level_verbose), \
                contextlib.redirect_stdout(output):
            enb.report_table(title, rows)
        return recorder.messages, output.getvalue()

    def test_it_is_printed_and_reported_as_data(self):
        rows = [dict(codec="JPEG-LS [b]", ratio=np.float64(2.5), ok=True), dict(codec="CCSDS", n=np.int32(3))]
        messages, output = self.report("Summary [x]", rows)
        self.assertEqual(1, len(messages))
        self.assertEqual("verbose", messages[0].level)  # that of print
        self.assertEqual(dict(kind="table", title="Summary [x]",
                              rows=[dict(codec="JPEG-LS [b]", ratio=2.5, ok=True), dict(codec="CCSDS", n=3)]),
                         json.loads(json.dumps(messages[0].data)))
        self.assertIs(float, type(messages[0].data["rows"][0]["ratio"]))
        lines = output.rstrip("\n").split("\n")
        self.assertEqual(5, len(lines), output)
        self.assertIn("╭─ Summary [x] ", lines[0])
        self.assertEqual(["│", "codec", "ratio", "ok", "n", "│"], lines[1].split())
        self.assertEqual(["│", "JPEG-LS", "[b]", "2.5", "True", "│"], lines[2].split())
        self.assertEqual(["│", "CCSDS", "3", "│"], lines[3].split())

    def test_long_cells_wrap_and_many_columns_become_lines(self):
        data = dict(kind="table", title="t", rows=[dict(note="word " * 40, n=1)])
        text = boxes.box_text(data, width=60)
        self.assertEqual(40, text.count("word"))
        self.assertEqual({60}, {len(line) for line in text.split("\n")})
        data["rows"] = [{f"column_{i:02d}": 100 + i for i in range(14)}]
        text = boxes.box_text(data)
        self.assertEqual(16, len(text.split("\n")), text)
        self.assertRegex(text, r"column_13 +113")

    def test_empty_and_wrong_rows(self):
        self.assertIn("(no rows)", self.report("Nothing", [])[1])
        with self.assertRaises(TypeError):
            enb.report_table("t", [[1, 2]])


SCRIPT = """
import enb

class Squares(enb.Table):
    def column_square(self, index, row):
        return index * index

for _ in range(2):
    Squares(index="i", persist=False).get_df(target_indices=[1, 2, 3])
enb.report_table("Squares", [dict(i=2, square=4)])
"""


class TestScripts(unittest.TestCase):
    def run_script(self, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "s1_squares.py")
            with open(path, "w", encoding="utf-8") as file:
                file.write(guard(SCRIPT))
            environment = dict(os.environ, PYTHONPATH=ENB_ROOT, COLUMNS="80")
            result = subprocess.run([sys.executable, path, *args], cwd=folder, env=environment, capture_output=True,
                                    text=True, encoding="utf-8", timeout=120)
        self.assertEqual(0, result.returncode, result.stdout[-800:] + result.stderr[-800:])
        return result.stdout

    def test_the_box_comes_once_before_the_progress_with_v(self):
        for flags in (["-v"], ["-vv"]):
            output = self.run_script(*flags)
            self.assertEqual(1, output.count("╭─ enb @ "), output)
            self.assertLess(output.index("╭─ enb @ "), output.index("╭─ Squares"), output)
            box = output[output.index("╭─ enb @ "):]
            box = box[:box.index("╯")]
            self.assertNotIn("\x1b", box)  # not a terminal: no colors
            self.assertIn("╭─ enb @ ", box)

    def test_report_table_starts_its_own_line(self):
        for flags in (["-v"], ["-vv"]):
            output = self.run_script(*flags)
            start = output.rindex("╭─ Squares")
            self.assertTrue(start == 0 or output[start - 1] == "\n", repr(output[max(0, start - 100):start + 20]))

    def test_no_boxes_without_v(self):
        output = self.run_script()
        self.assertNotIn("╭─ enb @ ", output)
        self.assertNotIn("╭─ Squares ─", output)



class TestFinalSummary(unittest.TestCase):
    NODES = [dict(name="head", head=True, cpus=8, state="joined",
                  final=dict(workers=7.46, cpu=0.634, rows=1230, speed=2.4)),
             dict(name="node-b", head=False, cpus=4, state="joined",
                  final=dict(workers=3.9, cpu=None, rows=412, speed=None))]

    def box(self, **changes):
        stages = [dict(label="0", state="done", name="a", description="A.", seconds=4.0, fraction=1.0),
                  dict(label="1", state="done", name="b", description="B.", seconds=9.0, fraction=1.0)]
        steps = [dict(label="Squares", state="done", seconds=3.0, detail=None, fraction=1.0, kind="table")]
        data = dict(kind="startup", settings=settings_data(), nodes=self.NODES, stages=stages, steps=steps,
                    expanded=True, steps_title="Tables")
        return boxes.box_text(dict(data, **changes), width=100)

    def test_each_machine_has_its_averages_rows_and_speed(self):
        text = self.box(steps=[])
        self.assertRegex(text, r"Node +Workers +CPU +Rows +Rows/s")
        self.assertRegex(text, r"■ head +7\.5 +63% +1,230 +2\.40 rows/s")
        self.assertRegex(text, r"● node-b +3\.9 +- +412 +-")

    def test_the_steps_are_below_the_stages_with_their_own_title_and_the_current_stage_is_dropped(self):
        text = self.box()
        self.assertNotIn("Current stage", text)
        self.assertLess(text.index("Stages"), text.index("Tables"))
        self.assertIn("Squares", text[text.index("Tables"):])
        self.assertNotIn("Tables", self.box(steps=[]))


class TestStageSummary(unittest.TestCase):
    def test_the_averages_are_weighted_by_the_time_of_each_table_and_the_rows_add_up(self):
        from enb._console import settings  # pylint: disable=import-outside-toplevel
        with mock.patch.object(settings, "last_summary", {}), \
                mock.patch.object(settings, "last_nodes", [dict(name="h", head=True, cpus=4)]):
            settings.add_summary([dict(name="h", head=True, rows=10, cpu=0.5, jobs=2.0)], 10.0)
            settings.add_summary([dict(name="h", head=True, rows=30, cpu=1.0, jobs=4.0)], 30.0)
            final = settings.final_nodes()[0]["final"]
        self.assertEqual(40, final["rows"])
        self.assertAlmostEqual(0.875, final["cpu"])
        self.assertAlmostEqual(3.5, final["workers"])
        self.assertAlmostEqual(1.0, final["speed"])


class TestDatasetOfTheTable(unittest.TestCase):
    """The dataset, its cohorts, samples and size are in the box of the table that uses it, not in the box above."""

    def make(self, cohorts=None):
        import enb.datasets.dataset as datasets  # pylint: disable=import-outside-toplevel
        folder = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        for name, size in (("a/1.raw", 1000), ("a/2.raw", 2000), ("b/3.raw", 500)):
            os.makedirs(os.path.join(folder, os.path.dirname(name)), exist_ok=True)
            with open(os.path.join(folder, name), "wb") as raw:
                raw.write(b"x" * size)
        return datasets.Dataset(folder, cohorts=cohorts)

    def test_a_dataset_with_cohorts_and_one_cohort_of_it(self):
        boxes._DATASET_TEXTS.clear()
        dataset = self.make({"scenes": "a/*.raw", "masks": "b/*.raw"})
        table = types.SimpleNamespace(dataset=dataset)
        self.assertEqual("scenes,masks · 3 samples · 4 kB", boxes.table_dataset_text(table))
        table = types.SimpleNamespace(dataset=dataset["scenes"])
        self.assertEqual("scenes · 2 samples · 3 kB", boxes.table_dataset_text(table))

    def test_a_dataset_without_cohorts_is_all_and_a_table_without_dataset_has_no_row(self):
        boxes._DATASET_TEXTS.clear()
        self.assertEqual("all · 3 samples · 4 kB", boxes.table_dataset_text(types.SimpleNamespace(dataset=self.make())))
        self.assertIsNone(boxes.table_dataset_text(types.SimpleNamespace(dataset=None)))
        self.assertIsNone(boxes.table_dataset_text(types.SimpleNamespace()))


class TestTitleStyle(unittest.TestCase):
    def test_the_word_is_not_colored_and_the_folder_is_bold(self):
        import rich.console  # pylint: disable=import-outside-toplevel
        from enb._console import settings  # pylint: disable=import-outside-toplevel
        console = rich.console.Console(width=100, force_terminal=True, file=io.StringIO(), color_system="truecolor")
        console.print(boxes.box(dict(kind="startup", settings=settings.current_dict(), nodes=[],
                                     project_path="/data/exp")))
        first = console.file.getvalue().splitlines()[0]
        self.assertIn("\x1b[0menb @ ", first)  # after the border style ends, with no style of its own
        self.assertIn("\x1b[1m/data/exp\x1b[0m", first)


class TestMemoryText(unittest.TestCase):
    def test_no_limit_is_unlimited(self):
        for value in ("0", 0, "off", "0%", "OFF"):
            self.assertEqual("unlimited", boxes.memory_text(value), value)
        for value in ("90%", "1.2", "24GB", "wrong"):
            self.assertEqual(value, boxes.memory_text(value))


class TestStagesAtFullWidth(unittest.TestCase):
    def test_the_stages_have_the_whole_width_and_the_current_stage_is_apart_under_them(self):
        stages = [dict(label=str(number), state="scheduled", seconds=None, fraction=None, count=None, name="perf",
                       description="A long description that needs a lot of room to be read until the end") for number in range(3)]
        steps = [dict(label="Table", state="running", seconds=1.0)]
        text = boxes.box_text(dict(kind="startup", settings=settings_data(), nodes=[], stages=stages, steps=steps,
                                   expanded=True), width=110)
        lines = text.splitlines()
        self.assertEqual(3, sum("until the end" in line for line in lines), text)
        self.assertNotIn("…", text)
        self.assertNotIn("current stage", text)
        header = next(position for position, line in enumerate(lines) if "Table" in line)
        self.assertGreater(header, max(position for position, line in enumerate(lines) if "until the end" in line))


class TestRunTime(unittest.TestCase):
    def test_the_time_of_the_whole_run_is_at_the_right_end_of_the_top_border(self):
        data = dict(kind="startup", settings=settings_data(), nodes=[], run_seconds=95.0, project_path="/p")
        first = boxes.box_text(data, width=60).splitlines()[0]
        self.assertTrue(first.startswith("╭─ enb @ /p "), first)
        self.assertTrue(first.endswith(" ⏱ 1m35s ─╮"), first)
        self.assertEqual(60, len(first))
        narrow = boxes.box_text(data, width=16).splitlines()[0]
        self.assertNotIn("⏱", narrow)  # it does not fit next to the title


class TestFinishedTables(unittest.TestCase):
    def test_the_description_of_a_finished_table_is_in_the_darker_green_and_the_one_that_is_planned_is_not(self):
        import rich.console  # pylint: disable=import-outside-toplevel
        steps = [dict(state="done", label="Rows", seconds=40.0, detail="Slow rows of the stage", fraction=1.0),
                 dict(state="planned", label="Totals", seconds=None, detail="Add up the rows", fraction=None)]
        console = rich.console.Console(width=100, force_terminal=True, file=io.StringIO(), color_system="truecolor")
        console.print(boxes.step_rows(steps, True))
        done, planned = console.file.getvalue().splitlines()[:2]
        green = "38;2;46;139;67"  # #2e8b43
        self.assertIn(f"{green}mSlow rows of the stage", done)
        self.assertNotIn(green, planned)

    def test_the_failed_rows_field_is_in_all_the_tables_once_some_row_failed(self):
        import rich.console  # pylint: disable=import-outside-toplevel
        steps = [dict(state="done", label="Rows", seconds=40.0, detail="Slow rows", fraction=1.0, failed_rows=3),
                 dict(state="done", label="Totals", seconds=1.0, detail="Add up the rows", fraction=1.0, failed_rows=0)]
        console = rich.console.Console(width=110, force_terminal=False, file=io.StringIO())
        console.print(boxes.step_rows(steps, True))
        first, second = console.file.getvalue().splitlines()[:2]
        self.assertIn("Failed rows: 3", first)
        self.assertIn("Failed rows: 0", second)
        console = rich.console.Console(width=110, force_terminal=False, file=io.StringIO())
        console.print(boxes.step_rows([{key: value for key, value in step.items() if key != "failed_rows"} for step in steps], True))
        self.assertNotIn("Failed rows", console.file.getvalue())


if __name__ == "__main__":
    unittest.main()


class TestMachineStateCentered(unittest.TestCase):
    def test_the_state_of_a_machine_that_is_not_in_yet_is_centered_in_what_its_line_has_left(self):
        import io  # pylint: disable=import-outside-toplevel
        import rich.console  # pylint: disable=import-outside-toplevel
        nodes = [dict(name="alpha", head=True, state="joined"), dict(name="beta", cpus=8, state="joining"),
                 dict(name="gamma", state="building")]
        console = rich.console.Console(width=60, file=io.StringIO(), color_system=None)
        console.print(boxes._machines(nodes))
        lines = console.file.getvalue().splitlines()
        room_start = 2 + len("alpha") + 2 + len("8 CPUs")  # the dot, the name, and the CPUs
        for line, state in ((lines[1], "joining"), (lines[2], "building")):
            label = len(line.rstrip()) - line.index(state)
            before = line.index(state) - room_start
            after = (60 - 1 - room_start) - before - label
            self.assertLessEqual(abs(before - after), 1, line)
