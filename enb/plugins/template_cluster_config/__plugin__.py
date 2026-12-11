import enb


class ClusterConfigTemplate(enb.plugins.Template):
    """Template for lossless and lossy data compression experiments.
    """
    name = "cluster-config"
    author = ["Miguel Hernández-Cabronero"]
    label = "Template of a CSV configuration file for enb clusters"
    tags = {"project"}
    tested_on = {"linux"}
    extra_requirements_message = ("Run your stages with `enb run <stage> --ssh_csv enb_cluster.csv`, or set "
                                  "ssh_cluster_csv_path in an .ini file such as enb.ini. Clusters work only through "
                                  "`enb run`.\n"
                                  "See the 'enb.ini' plugin and the user manual for more info.")
