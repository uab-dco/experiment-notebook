#!/usr/bin/env python3
"""Unit tests for experiment.py
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2023/02/17"

import unittest
import enb


class TestExperimentTask(unittest.TestCase):
    def test_task_equality(self):
        assert enb.experiments.ExperimentTask() \
               == enb.experiments.ExperimentTask()
        assert enb.experiments.ExperimentTask() \
               == enb.experiments.ExperimentTask(dict())
        assert enb.experiments.ExperimentTask(dict()) \
               == enb.experiments.ExperimentTask()

        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               == enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2, c=3))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               != enb.experiments.ExperimentTask(dict(a=1))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=100))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               != enb.experiments.ExperimentTask(dict(a=1))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) \
               != enb.experiments.ExperimentTask(dict())

        assert enb.experiments.ExperimentTask(dict(a=1, b=2)) == \
               enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict(a=1, b=2, c=3)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict(a=1)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict(a=1, b=100)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict(a=1)) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2))
        assert enb.experiments.ExperimentTask(dict()) \
               != enb.experiments.ExperimentTask(dict(a=1, b=2))

        class OtherTask(enb.experiments.ExperimentTask):
            pass

        assert enb.experiments.ExperimentTask() != OtherTask()


if __name__ == '__main__':
    unittest.main()
