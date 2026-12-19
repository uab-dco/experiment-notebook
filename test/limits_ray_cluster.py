#!/usr/bin/env python3
"""A ray cluster of two nodes in this machine, for test_limits_ray.py: the head (the address of this machine) and a node
at NODE_IP, each with its own gate folder (see enb.tables._ram_gate.GATE_FOLDER_VARIABLE). Rows that sleep ROW_SECONDS
are computed while the limits of `PHASES` are set and published to the nodes as the editor of the screen does
(enb.parallel._limits.publish). It writes, in the JSON file given as the first argument, the rows (node, start, end),
the times when each phase began (after the limits were sent) and ended (before the next ones were set).

It stops every process that it started (never with `ray stop`, which would stop other ray processes of this machine).
Usage: limits_ray_cluster.py <result.json> <work folder>
"""
import atexit
import json
import os
import signal
import subprocess
import sys
import threading
import time

ROW_SECONDS = 0.5
CPUS = 3
NODE_IP = "127.0.0.2"
#: (seconds that the phase lasts, the limits that are set at its start: (kind, value, node or None for all))
PHASES = [
    (3.0, []),
    (3.5, [("cpu", 1, "nodeb")]),
    (3.5, [("cpu", None, "nodeb"), ("cpu", 2, None)]),
    (3.5, [("cpu", None, None), ("memory", 0.05, "nodeb")]),
    (3.0, [("memory", None, "nodeb")]),
]
#: Ports of the workers, away from those that enb run uses for its clusters (11000-11999)
WORKER_PORTS = ((23000, 23499), (23500, 23999))

RESULT, WORK = sys.argv[1], sys.argv[2]
LOG = os.path.join(WORK, "rows.log")

import ray  # pylint: disable=wrong-import-position
from ray.cluster_utils import Cluster  # pylint: disable=wrong-import-position

HEAD_IP = ray.util.get_node_ip_address()
os.environ["ENB_CLUSTER_HEAD_IP"] = HEAD_IP
CSV = os.path.join(WORK, "cluster.csv")
with open(CSV, "w") as csv_file:
    csv_file.write(f"address,node_ip\nheadhost,{HEAD_IP}\nnodeb,{NODE_IP}\n")
GATES = {HEAD_IP: os.path.join(WORK, "gate_head"), NODE_IP: os.path.join(WORK, "gate_nodeb")}
cluster = None


def cleanup():
    """Stop the processes of the cluster that this script started."""
    session = None
    try:
        session = os.path.basename(cluster.head_node.get_session_dir_path()) if cluster else None
    except Exception:  # pylint: disable=broad-except
        pass
    for stop in (ray.shutdown, getattr(cluster, "shutdown", None)):
        try:
            if stop is not None:
                stop()
        except Exception:  # pylint: disable=broad-except
            pass
    if session:
        subprocess.call(["pkill", "-9", "-f", session])


atexit.register(cleanup)
signal.signal(signal.SIGTERM, lambda *_: (cleanup(), os._exit(1)))

import enb  # pylint: disable=wrong-import-position
import enb.parallel._limits as limits  # pylint: disable=wrong-import-position
import enb.tables._ram_gate  # pylint: disable=wrong-import-position


class SleepRows(enb.Table):
    """Rows that sleep and write their node and when they started and ended."""

    def column_value(self, index, row):
        start = time.time()
        time.sleep(ROW_SECONDS)
        with open(LOG, "a") as log:
            log.write(json.dumps(dict(ip=ray.util.get_node_ip_address(), start=start, end=time.time())) + "\n")
        return index


def main():
    global cluster  # pylint: disable=global-statement
    os.environ["RAY_memory_monitor_refresh_ms"] = "0"
    os.environ[enb.tables._ram_gate.GATE_FOLDER_VARIABLE] = GATES[HEAD_IP]
    cluster = Cluster(initialize_head=True, head_node_args=dict(
        num_cpus=CPUS, include_dashboard=False, min_worker_port=WORKER_PORTS[0][0], max_worker_port=WORKER_PORTS[0][1]))
    os.environ[enb.tables._ram_gate.GATE_FOLDER_VARIABLE] = GATES[NODE_IP]
    cluster.add_node(num_cpus=CPUS, node_ip_address=NODE_IP, min_worker_port=WORKER_PORTS[1][0],
                     max_worker_port=WORKER_PORTS[1][1])
    del os.environ[enb.tables._ram_gate.GATE_FOLDER_VARIABLE]
    cluster.wait_for_nodes()
    enb.config.options.ssh_cluster_csv_path = CSV
    enb.tables._ram_budget.tuning.ram_gate = True
    enb.tables._ram_budget.tuning.swap_stop = False  # the machine of the test may be swapping for other reasons
    enb.config.options.persistence_dir = os.path.join(WORK, "persistence")
    ray.init(address=cluster.address, _node_ip_address=HEAD_IP, logging_level="ERROR",
             runtime_env=dict(env_vars=dict(ENB_CLUSTER_HEAD_IP=HEAD_IP, _needed_modules="[]",
                                            PYTHONPATH=os.environ.get("PYTHONPATH", ""))))
    assert enb.parallel._ray.is_ray_enabled()
    run = enb.tables._ram_gate.run_token()
    phases = []

    def change():
        for seconds, changes in PHASES:
            set_at = time.time()
            for kind, value, node in changes:
                limits.set_limit(kind, value, node)
            if changes:
                limits.publish(run)
            phases.append(dict(set=set_at, began=time.time(), changes=changes))
            time.sleep(seconds)

    thread = threading.Thread(target=change, daemon=True)
    thread.start()
    started = time.time()
    SleepRows(index="i").get_df(target_indices=list(range(int(sum(s for s, _ in PHASES) * 2 * CPUS / ROW_SECONDS))))
    thread.join()
    rows = [json.loads(line) for line in open(LOG)]
    with open(RESULT, "w") as result:
        json.dump(dict(head=HEAD_IP, node=NODE_IP, rows=rows, phases=phases, started=started, ended=time.time()),
                  result)


if __name__ == "__main__":
    main()
