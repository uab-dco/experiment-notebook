#!/usr/bin/env python3
"""Example showing the definition of a basic experiment with `enb`: check which ports are open in some IP addresses.

The page experiments.rst of the documentation shows this file.
"""
__author__ = "Miguel Hernández-Cabronero"
__since__ = "2021/11/11"

import socket
import enb

# 1. Dataset: the input files
# Each file under ./data/ips has one IP address in plain text, in a single line.
data = enb.Dataset("data/ips")


# 2. Tasks: what is applied to each file
class CheckPort(enb.experiments.ExperimentTask):
    """Experiment task that can perform a check based on the selected port.
    """

    def __init__(self, port) -> None:
        assert 0 <= port <= 65353
        super().__init__(param_dict=dict(port=port))

    def check_one_port(self, url_file_path):
        """Check whether a given port for a given url in url_file_path is open.
        Return True if and only if a socket could be open to that url:port.
        """
        with open(url_file_path, "r", encoding="utf-8") as url_file:
            url = url_file.readline().strip()
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as a_socket:
            a_socket.settimeout(2)
            return a_socket.connect_ex((url, self.param_dict["port"])) == 0


tasks = [CheckPort(port=p) for p in [53, 22, 80, 443, 8080]]


# 3. Experiment: every task on every file, plus (optionally) columns of our own
class PortExperiment(enb.Experiment):
    """Example experiment that checks whether certain ports are open.
    """

    def column_port_open(self, sample, row):
        return sample.task.check_one_port(sample.file_path)


experiment = PortExperiment(tasks=tasks, dataset=data)

# 4. Plots: declared, and drawn when the stage ends
# The share of the IP addresses that have each port open, and the table of which ones.
analysis = enb.Analysis(experiment)
analysis.plot(enb.analysis.MeanBars("port_open", group_by="task_label"))
analysis.plot(enb.analysis.JointTable("file_path", "task_label", "port_open"))
