#!/usr/bin/env python3
"""Configuration (.ini files, command line, enb.config.options) and the settings report.

Every test runs a small script in a temporary project, in a new process: enb reads its configuration while it is
imported.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

ENB_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HEADER = "[enb.config.options]\n"

#: Writes the options asked for (names in the NAMES environment variable) to the result file
DUMP_SCRIPT = '''
import json, os, sys
import enb
o = enb.config.options
result = {name: getattr(o, name) for name in os.environ["NAMES"].split()}
result["cwd"] = os.getcwd()
result["log_level"] = enb.logger.selected_log_level.name
result["settings"] = enb.settings().as_dict()
with open(os.environ["RESULT"], "w") as f:
    json.dump(result, f, default=str)
'''


class Project:
    """A temporary project folder with a script, an optional enb.ini and any other files."""

    def __init__(self, test, ini=None, files=None, dirs=(), script=DUMP_SCRIPT, subdir=None):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        # Everything is created under a real path (the temporary folder may be a symbolic link)
        base = os.path.realpath(self.tmp.name)
        self.home = os.path.join(base, "home")
        self.dir = os.path.join(self.home, "proj")
        os.makedirs(self.dir)
        os.makedirs(os.path.join(base, "config"))
        for name in dirs:
            os.makedirs(os.path.join(self.dir, name), exist_ok=True)
        with open(os.path.join(self.dir, "t.py"), "w") as f:
            f.write(script)
        if ini is not None:
            with open(os.path.join(self.dir, "enb.ini"), "w") as f:
                f.write(ini)
        for name, text in (files or {}).items():
            with open(os.path.join(self.dir, name), "w") as f:
                f.write(text)
        self.base = base
        self.result_path = os.path.join(base, "result.json")

    def run(self, *args, names="", env=None):
        environment = dict(os.environ, PYTHONPATH=ENB_ROOT, NAMES=names, RESULT=self.result_path, HOME=self.home, USERPROFILE=self.home,
                           XDG_CONFIG_HOME=os.path.join(self.base, "config"), NO_COLOR="1", COLUMNS="200")
        environment.update(env or {})
        process = subprocess.run([sys.executable, "t.py", *args], cwd=self.dir, env=environment,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False)
        self.stdout, self.stderr = process.stdout, process.stderr
        self.output = re.sub(r"\x1b\[[0-9;]*m", "", process.stdout + process.stderr)
        result = None
        if os.path.exists(self.result_path):
            with open(self.result_path) as f:
                result = json.load(f)
            os.remove(self.result_path)
        return process.returncode, result


class TestStageIni(unittest.TestCase):
    """The `.ini` file named as a script is the configuration of that script only, applied after the others."""

    HEADER = "[enb.config.options]\n"

    def test_the_ini_of_a_script_is_read_by_that_script_after_the_others_and_by_no_other(self):
        project = Project(self, ini=self.HEADER + "quick = 3\n",
                          files={"other.py": "", "other.ini": self.HEADER + "quick = 5\n"})
        code, r = project.run(names="quick")
        self.assertEqual(0, code, project.output)
        self.assertEqual(3, r["quick"], project.output)  # other.ini is the configuration of other.py
        with open(os.path.join(project.dir, "t.ini"), "w") as f:
            f.write(self.HEADER + "quick = 7\n")
        code, r = project.run(names="quick")
        self.assertEqual((code, r["quick"]), (0, 7), project.output)  # t.ini changes what enb.ini sets


class TestIniPrecedence(unittest.TestCase):
    """A1: command line > ini files > the default computed from the script's location."""

    NAMES = "plot_dir analysis_dir base_tmp_dir external_bin_base_dir persistence_dir extra_ini_paths quick"

    def test_defaults_are_unchanged_without_ini(self):
        project = Project(self, ini=None, dirs=["bin"])
        code, r = project.run(names=self.NAMES + " project_root")
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["plot_dir"], os.path.join("output", "t"))
        self.assertEqual(r["analysis_dir"], os.path.join("output", "t"))
        self.assertEqual(r["persistence_dir"], os.path.join("output", "persistence"))
        self.assertEqual(r["external_bin_base_dir"], os.path.join(project.dir, "bin"))
        self.assertEqual(r["project_root"], project.dir)
        self.assertEqual(r["extra_ini_paths"], [])

    def test_no_bin_dir_means_no_external_bin_base_dir(self):
        project = Project(self, ini=None)
        code, r = project.run(names=self.NAMES)
        self.assertEqual(code, 0, project.output)
        self.assertIsNone(r["external_bin_base_dir"])

    def test_ini_values_take_effect(self):
        tmp_dir = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, tmp_dir)
        ini = (HEADER + f"plot_dir = myplots\nanalysis_dir = myanalysis\nbase_tmp_dir = {tmp_dir}\n"
                        "external_bin_base_dir = tools\npersistence_dir = mypersistence\n"
                        "extra_ini_paths = ['more.cfg']\n")
        # bin/ exists, but the ini wins over the computed default
        project = Project(self, ini=ini, dirs=["bin", "tools"], files={"more.cfg": HEADER + "quick = 4\n"})
        code, r = project.run(names=self.NAMES)
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["plot_dir"], "myplots")
        self.assertEqual(r["analysis_dir"], "myanalysis")
        self.assertEqual(r["base_tmp_dir"], tmp_dir)
        self.assertEqual(r["external_bin_base_dir"], "tools")
        self.assertEqual(r["persistence_dir"], "mypersistence")
        self.assertEqual(r["extra_ini_paths"], ["more.cfg"])
        # The file listed in extra_ini_paths has been read
        self.assertEqual(r["quick"], 4)

    def test_command_line_wins_over_ini(self):
        tmp_dir = tempfile.mkdtemp()
        self.addCleanup(os.rmdir, tmp_dir)
        ini = HEADER + f"plot_dir = myplots\nbase_tmp_dir = {tmp_dir}\nanalysis_dir = myanalysis\n"
        project = Project(self, ini=ini)
        code, r = project.run("--plot_dir", "fromcli", "--base_tmp_dir", project.dir, names=self.NAMES)
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["plot_dir"], "fromcli")
        self.assertEqual(r["base_tmp_dir"], project.dir)
        self.assertEqual(r["analysis_dir"], "myanalysis")

    def test_none_in_ini_means_the_computed_default(self):
        ini = HEADER + "plot_dir = None\nbase_tmp_dir = None\nproject_root = None\n"
        project = Project(self, ini=ini)
        code, r = project.run(names=self.NAMES + " project_root")
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["plot_dir"], os.path.join("output", "t"))
        self.assertTrue(os.path.isabs(r["base_tmp_dir"]))
        self.assertEqual(r["project_root"], project.dir)

    def test_project_root_from_ini_is_the_working_dir(self):
        project = Project(self, ini=HEADER + "project_root = sub\nplot_dir = myplots\n", dirs=["sub"])
        code, r = project.run(names="project_root plot_dir")
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["project_root"], os.path.join(project.dir, "sub"))
        self.assertEqual(r["cwd"], os.path.join(project.dir, "sub"))
        # Relative paths are relative to the project root, and the settings report shows them like that
        self.assertEqual(r["settings"]["outputs"]["plots"], "myplots")

    def test_count_options_do_not_add_across_layers(self):
        project = Project(self, ini=HEADER + "quick = 2\n")
        code, r = project.run(names="quick")
        self.assertEqual((code, r["quick"]), (0, 2), project.output)
        code, r = project.run("-q", names="quick")
        self.assertEqual((code, r["quick"]), (0, 1), project.output)
        code, r = project.run("-qq", names="quick")
        self.assertEqual((code, r["quick"]), (0, 2), project.output)


class TestBooleans(unittest.TestCase):
    """A2: true/false/yes/no/on/off/1/0, in any case, from the ini files and the command line."""

    def test_ini_booleans(self):
        names = "no_new_results disable_progress_bar report_wall_time log_level_prefix keep_removed_columns " \
                "reuse_row_context force_sanity_checks"
        ini = HEADER + ("no_new_results = no\ndisable_progress_bar = OFF\nreport_wall_time = Yes\n"
                        "log_level_prefix = 0\nkeep_removed_columns = On\nreuse_row_context = FALSE\n"
                        "force_sanity_checks = 1\n")
        project = Project(self, ini=ini)
        code, r = project.run(names=names)
        self.assertEqual(code, 0, project.output)
        self.assertEqual({k: r[k] for k in names.split()},
                         dict(no_new_results=False, disable_progress_bar=False, report_wall_time=True,
                              log_level_prefix=False, keep_removed_columns=True, reuse_row_context=False,
                              force_sanity_checks=True))

    def test_command_line_booleans(self):
        project = Project(self, ini=HEADER + "log_level_prefix = True\n")
        code, r = project.run("--log_level_prefix", "False", names="log_level_prefix")
        self.assertEqual((code, r["log_level_prefix"]), (0, False), project.output)
        code, r = project.run("--log_level_prefix", "no", names="log_level_prefix")
        self.assertEqual((code, r["log_level_prefix"]), (0, False), project.output)
        code, r = project.run("--log_level_prefix", "YES", names="log_level_prefix")
        self.assertEqual((code, r["log_level_prefix"]), (0, True), project.output)
        code, r = project.run("--no_new_results", names="no_new_results")
        self.assertEqual((code, r["no_new_results"]), (0, True), project.output)

    def test_invalid_boolean_on_the_command_line_is_explained(self):
        project = Project(self)
        code, _ = project.run("--log_level_prefix", "maybe")
        self.assertEqual(code, 2)
        self.assertIn("invalid boolean value 'maybe'", project.output)

    def test_invalid_ini_values_name_file_key_and_value(self):
        for key, value in (("no_new_results", "maybe"), ("quick", "yes"), ("ram_fraction", "abc"),
                           ("selected_log_level", "loud"), ("reuse_row_context", "perhaps")):
            project = Project(self, ini=HEADER + f"{key} = {value}\n")
            code, _ = project.run()
            self.assertEqual(code, 2, (key, project.output))
            ini_path = os.path.join(project.dir, "enb.ini")
            self.assertIn(ini_path, project.output, key)
            self.assertIn(repr(key), project.output)
            self.assertIn(repr(value), project.output)
            self.assertNotIn("Traceback", project.output)
            self.assertNotIn("usage:", project.output)

    def test_percent_sign_in_ini_does_not_crash(self):
        project = Project(self, ini=HEADER + "cohort = 100%%\n")
        code, r = project.run(names="cohort")
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["cohort"], ["100%"])
        project = Project(self, ini=HEADER + "cohort = 100%\nquick = 3\n")
        code, r = project.run(names="quick")
        self.assertEqual((code, r["quick"]), (0, 0), project.output)
        self.assertNotIn("Traceback", project.output)
        self.assertIn("enb.ini", project.output)


class TestAbbreviationsAndTypos(unittest.TestCase):
    """A3: no abbreviations; misspelled keys and options are reported with a suggestion."""

    OWN_ARGS_SCRIPT = ('import argparse\nimport enb\n'
                       'parser = argparse.ArgumentParser()\n'
                       'parser.add_argument("--plot", action="store_true")\n'
                       'parser.add_argument("--analysis", default="a")\n'
                       'args = parser.parse_args()\n'
                       'import json, os\n'
                       'json.dump(dict(plot=args.plot, analysis=args.analysis, plot_dir=enb.config.options.plot_dir,'
                       ' analysis_dir=enb.config.options.analysis_dir), open(os.environ["RESULT"], "w"))\n')

    def test_scripts_can_use_arguments_that_are_prefixes_of_enb_options(self):
        project = Project(self, script=self.OWN_ARGS_SCRIPT)
        code, r = project.run("--plot", "--analysis", "b")
        self.assertEqual(code, 0, project.output)
        self.assertEqual((r["plot"], r["analysis"]), (True, "b"))
        self.assertEqual(r["plot_dir"], os.path.join("output", "t"))
        self.assertEqual(r["analysis_dir"], os.path.join("output", "t"))

    def test_enb_options_are_not_abbreviated(self):
        project = Project(self)
        code, r = project.run("--persistence_di", "elsewhere", "--qui", names="persistence_dir quick")
        self.assertEqual(code, 0, project.output)
        self.assertEqual((r["persistence_dir"], r["quick"]), (os.path.join("output", "persistence"), 0))
        # Aliases and full names still work
        code, r = project.run("--persistence_dir", "elsewhere", "-q", names="persistence_dir quick")
        self.assertEqual((code, r["persistence_dir"], r["quick"]), (0, "elsewhere", 1), project.output)

    def test_typo_in_command_line_option_suggests_the_option(self):
        project = Project(self)
        code, _ = project.run("--persistence_dr", "x", "--quik", "--myown", "3", "-q")
        self.assertEqual(code, 0, project.output)
        self.assertIn("'--persistence_dr'", project.output)
        self.assertIn("Did you mean '--persistence_dir'?", project.output)
        self.assertIn("Did you mean '--quick'?", project.output)
        self.assertNotIn("--myown", project.output)

    def test_unknown_ini_keys_are_reported_with_the_file(self):
        project = Project(self, ini=HEADER + "persistance_dir = x\nquik = 2\nzzzzzz = 1\nquick = 1\n")
        code, r = project.run(names="quick")
        self.assertEqual((code, r["quick"]), (0, 1), project.output)
        ini_path = os.path.join(project.dir, "enb.ini")
        lines = [line for line in project.output.splitlines() if "unknown option" in line]
        self.assertEqual(len(lines), 3, project.output)
        self.assertTrue(all(ini_path in line for line in lines), lines)
        self.assertIn("'persistance_dir'", lines[0])
        self.assertIn("Did you mean 'persistence_dir'?", lines[0])
        self.assertIn("Did you mean 'quick'?", lines[1])
        self.assertNotIn("Did you mean", lines[2])

    def test_valid_ini_keys_are_not_reported(self):
        project = Project(self, ini=HEADER + "quick = 1\nssh_cluster_csv_path = None\nverbose = 0\n")
        code, _ = project.run()
        self.assertEqual(code, 0, project.output)
        self.assertNotIn("unknown option", project.output)

    def test_new_attributes_similar_to_options_are_reported(self):
        script = "import enb\nenb.config.options.quik = 1\nenb.config.options.my_own_thing = 2\n"
        project = Project(self, script=script)
        code, _ = project.run()
        self.assertEqual(code, 0, project.output)
        self.assertIn("Did you mean 'quick'?", project.output)
        self.assertNotIn("my_own_thing", project.output)


class TestSelectedLogLevel(unittest.TestCase):
    """A6: selected_log_level is not ignored."""

    def test_default_level_and_verbose(self):
        project = Project(self)
        self.assertEqual(project.run()[1]["log_level"], "message")
        self.assertEqual(project.run("-v")[1]["log_level"], "verbose")
        self.assertEqual(project.run("-vv")[1]["log_level"], "info")

    def test_selected_log_level_from_ini_and_command_line(self):
        project = Project(self, ini=HEADER + "selected_log_level = debug\n")
        code, r = project.run()
        self.assertEqual((code, r["log_level"]), (0, "debug"), project.output)
        project = Project(self, ini=HEADER + "selected_log_level = warning\n")
        self.assertEqual(project.run()[1]["log_level"], "warn")
        self.assertEqual(project.run("--selected_log_level", "error")[1]["log_level"], "error")
        self.assertEqual(project.run("--selected_log_level", "informative")[1]["log_level"], "info")

    def test_selected_log_level_can_be_changed_by_the_script(self):
        script = ("import enb\nenb.config.options.selected_log_level = 'error'\n"
                  "import os\nopen(os.environ['RESULT'], 'w').write('{\"log_level\": \"%s\"}' "
                  "% enb.logger.selected_log_level.name)\n")
        project = Project(self, script=script)
        self.assertEqual(project.run()[1]["log_level"], "error")


class TestSettingsPaths(unittest.TestCase):
    """S1 and S2: the settings report shows the paths as they are used, never revealing the user name."""

    def test_paths_inside_the_project_are_relative_to_the_root(self):
        project = Project(self, ini=HEADER + "plot_dir = somewhere/figs\n")
        code, r = project.run()
        self.assertEqual(code, 0, project.output)
        out = r["settings"]["outputs"]
        self.assertEqual(out["plots"], os.path.join("somewhere", "figs"))
        self.assertEqual(out["analysis"], os.path.join("output", "t"))
        self.assertEqual(r["settings"]["persistence"]["folder"], os.path.join("output", "persistence"))

    def test_absolute_path_inside_the_project(self):
        project = Project(self)
        with open(os.path.join(project.dir, "enb.ini"), "w") as f:
            f.write(HEADER + f"plot_dir = {os.path.join(project.dir, 'abs', 'plots')}\n")
        code, r = project.run()
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["settings"]["outputs"]["plots"], os.path.join("abs", "plots"))

    def test_outside_the_project_the_home_is_shown_as_tilde(self):
        project = Project(self, ini=None, dirs=["sub"])
        data = os.path.join(project.home, "data", "pers")
        with open(os.path.join(project.dir, "enb.ini"), "w") as f:
            f.write(HEADER + f"project_root = sub\npersistence_dir = {data}\nplot_dir = ../outside_plots\n")
        code, r = project.run()
        self.assertEqual(code, 0, project.output)
        shown = r["settings"]
        self.assertEqual(shown["persistence"]["folder"], os.path.join("~", "data", "pers"))
        self.assertEqual(shown["outputs"]["plots"], os.path.join("~", "proj", "outside_plots"))
        # The default dirs of the script are outside of the project root (the root is sub/) but in the home
        self.assertEqual(shown["datasets"], {os.path.join("~", "proj", "datasets"): {"not found": 0}})
        for text in json.dumps(shown), project.output:
            self.assertNotIn(project.home, text)

    @unittest.skipIf(os.name == "nt", "the paths of the test are POSIX ones (/var/tmp), with no drive")
    def test_other_places_are_absolute_and_other_users_are_hidden(self):
        project = Project(self, ini=None)
        with open(os.path.join(project.dir, "enb.ini"), "w") as f:
            f.write(HEADER + "analysis_dir = /var/tmp/enb_analysis_outside\n")
        code, r = project.run()
        self.assertEqual(code, 0, project.output)
        self.assertEqual(r["settings"]["outputs"]["analysis"], "/var/tmp/enb_analysis_outside")

    @unittest.skipIf(os.name == "nt", "the paths of the test are POSIX ones (/home), with no drive")
    def test_display_hides_the_homes_of_other_users(self):
        import enb
        display = enb._console.settings._display
        self.assertEqual(display("/home/someoneelse/plots"), "/home/<user>/plots")
        self.assertEqual(display("/srv/data"), "/srv/data")


if __name__ == "__main__":
    unittest.main()
