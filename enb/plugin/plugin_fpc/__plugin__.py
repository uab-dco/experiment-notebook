import enb.plugin


class FPCPlugin(enb.plugin.PluginMake):
    name = "fpc"
    label = "FPC codec wrappers"
    tags = {"data compression", "codec"}
    contrib_authors = ["Martin Burtscher et al."]
    contrib_reference_urls = ["https://userweb.cs.txstate.edu/~burtscher/research/FPC/"]
    tested_on = {"linux"}
