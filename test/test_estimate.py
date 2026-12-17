#!/usr/bin/env python3
"""Tests of the estimate of how much of each stage and table is stored, shown in the live box of `enb run`."""

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import rich.console

from test_all import options  # pylint: disable=unused-import

import enb
import enb._console.boxes as boxes
import enb._console.estimate as estimate
import enb._console.plan as plan


def store(folder, rows):
    """A persistence folder with a manifest of `rows` rows (the estimate only reads the manifest)."""
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, estimate.MANIFEST_NAME), "w", encoding="utf-8") as file:
        json.dump({"blocks": [{"rows": rows // 2}, {"rows": rows - rows // 2}]}, file)


class TestRecords(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.script = os.path.join(self.folder.name, "s1_a.py")
        with open(self.script, "w", encoding="utf-8") as file:
            file.write("x = 1\n")
        self.records = estimate.Records(os.path.join(self.folder.name, "persistence", estimate.RECORDS_NAME))
        self.hash = estimate.script_hash(self.script)

    def test_the_stored_rows_are_read_from_the_manifest(self):
        store(os.path.join(self.folder.name, "T.parquet"), 11)
        self.assertEqual(11, estimate.stored_rows(os.path.join(self.folder.name, "T.parquet")))
        self.assertEqual(0, estimate.stored_rows(os.path.join(self.folder.name, "missing")))

    def test_the_fraction_is_the_stored_rows_over_those_that_the_tables_need(self):
        first, second = (os.path.join(self.folder.name, name) for name in ("A.parquet", "B.parquet"))
        store(first, 50)
        store(second, 300)  # more than needed: counts as complete
        self.assertIsNone(self.records.fraction(self.script, self.hash))
        self.records.record(self.script, self.hash, {"A": {"folder": first, "expected": 100},
                                                     "B": {"folder": second, "expected": 100}})
        self.assertAlmostEqual(0.75, self.records.fraction(self.script, self.hash))
        self.assertAlmostEqual(0.5, self.records.table_fraction(self.script, self.hash, "A"))
        self.assertIsNone(self.records.table_fraction(self.script, self.hash, "C"))

    def test_a_changed_script_forgets_what_was_recorded(self):
        folder = os.path.join(self.folder.name, "A.parquet")
        store(folder, 10)
        self.records.record(self.script, self.hash, {"A": {"folder": folder, "expected": 10}})
        self.assertFalse(self.records.needs_check(self.script, self.hash))
        with open(self.script, "a", encoding="utf-8") as file:
            file.write("y = 2\n")
        changed = estimate.script_hash(self.script)
        self.assertNotEqual(self.hash, changed)
        self.assertTrue(self.records.needs_check(self.script, changed))
        self.assertIsNone(self.records.fraction(self.script, changed))

    def test_the_records_are_kept_in_a_file_that_another_process_reads(self):
        folder = os.path.join(self.folder.name, "A.parquet")
        store(folder, 5)
        self.records.record(self.script, self.hash, {"A": {"folder": folder, "expected": 10}})
        other = estimate.Records(self.records.path)
        self.assertAlmostEqual(0.5, other.fraction(self.script, self.hash))

    def test_a_table_that_is_recorded_again_replaces_its_rows_and_keeps_the_others(self):
        folder = os.path.join(self.folder.name, "A.parquet")
        store(folder, 10)
        self.records.record(self.script, self.hash, {"A": {"folder": folder, "expected": 20},
                                                     "B": {"folder": folder, "expected": 10}})
        self.records.record(self.script, self.hash, {"A": {"folder": folder, "expected": 10}})
        self.assertEqual({"A", "B"}, set(self.records.entry(self.script, self.hash)["tables"]))
        self.assertEqual(10, self.records.entry(self.script, self.hash)["tables"]["A"]["expected"])


class TestInTheRun(unittest.TestCase):
    def test_the_option_turns_the_estimates_off(self):
        previous = enb.config.options.estimate_progress
        enb.config.options.estimate_progress = False
        try:
            self.assertEqual({}, estimate.stage_fractions({"s1_a.py": "/nonexistent/s1_a.py"}))
            with mock.patch.object(estimate, "records") as records:
                estimate.record_table("T", "/x", 10)
                records.assert_not_called()
        finally:
            enb.config.options.estimate_progress = previous

    def test_the_plan_has_the_fraction_of_each_stage(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("s0_a.py", "s1_b.py", "s2_c.py"):
                with open(os.path.join(folder, name), "w", encoding="utf-8") as file:
                    file.write(f"# {name}\n")
            with mock.patch.object(estimate, "stage_fractions", return_value={"s1_b.py": 0.4, "s2_c.py": 0.0}):
                stages = plan.stage_plan({"ENB_STAGES": "s0_a.py,s1_b.py,s2_c.py", "ENB_STAGE": "s1_b.py"},
                                         argv0=os.path.join(folder, "s1_b.py"))
        self.assertEqual([1.0, 0.4, 0.0], [stage["fraction"] for stage in stages])

    def test_the_bar_shows_the_fraction_and_nothing_if_it_is_not_known(self):
        self.assertEqual("", boxes._fraction_bar(None, "scheduled").plain)
        self.assertEqual("━━━───  50%", boxes._fraction_bar(0.5, "scheduled").plain)
        self.assertEqual("━━━━━━ 100%", boxes._fraction_bar(1.0, "done").plain)
        self.assertEqual("──────   0%", boxes._fraction_bar(0.0, "scheduled").plain)

    def test_the_rows_of_the_stages_and_steps_have_the_bar_in_a_column_of_its_own(self):
        console = rich.console.Console(width=80, force_terminal=False, file=io.StringIO())
        console.print(boxes.stage_tree([dict(label="0", state="done", seconds=3.0, name="a", fraction=1.0),
                                        dict(label="1", state="scheduled", seconds=None, name="b", fraction=0.5),
                                        dict(label="2", state="scheduled", seconds=None, name="c", fraction=None)]))
        lines = [line.rstrip() for line in console.file.getvalue().splitlines()]
        self.assertEqual(["☑ 0  ━━━━━━ 100%  ⏱ 3.0s  a", "☐ 1  ━━━───  50%          b", "☐ 2                       c"], lines)

    def test_the_final_box_has_the_current_stage_done_unless_it_failed(self):
        import enb._console.settings as settings  # pylint: disable=import-outside-toplevel
        stages = [dict(label="0", state="done", fraction=1.0), dict(label="1", state="current", fraction=0.3)]
        self.assertEqual(["done", "done"], [stage["state"] for stage in settings._finished(stages)])
        self.assertEqual(1.0, settings._finished(stages)[1]["fraction"])
        enb._stages._failed[0] = True
        try:
            self.assertEqual(["done", "current"], [stage["state"] for stage in settings._finished(stages)])
        finally:
            enb._stages._failed[0] = False

    def test_a_table_computed_twice_needs_the_most_rows_that_it_had(self):
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "s1_a.py")
            with open(script, "w", encoding="utf-8") as file:
                file.write("x = 1\n")
            records = estimate.Records(os.path.join(folder, "persistence", estimate.RECORDS_NAME))
            with mock.patch.object(estimate, "records", return_value=records), \
                    mock.patch.object(estimate, "current_script", return_value=script), \
                    mock.patch.dict(estimate._State.needed, {}, clear=True):
                estimate.record_table("T", os.path.join(folder, "T.parquet"), 8)
                estimate.record_table("T", os.path.join(folder, "T.parquet"), 2)
            found = records.entry(script, estimate.script_hash(script))
            self.assertEqual(8, found["tables"]["T"]["expected"])

    def test_a_check_of_a_script_without_tables_is_not_repeated(self):
        with tempfile.TemporaryDirectory() as folder:
            script = os.path.join(folder, "s1_a.py")
            with open(script, "w", encoding="utf-8") as file:
                file.write("import enb\nenb.logger.debug('hello')\n")
            records = estimate.Records(os.path.join(folder, "persistence", estimate.RECORDS_NAME))
            with mock.patch.object(estimate, "records", return_value=records):
                self.assertTrue(records.needs_check(script, estimate.script_hash(script)))
                estimate._Checker([script]).check(script)
                self.assertFalse(records.needs_check(script, estimate.script_hash(script)))


if __name__ == "__main__":
    unittest.main()
