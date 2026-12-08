import enb.plugin


class MontsecPlugin(enb.plugin.plugin.PluginJava):
    name = "montsec"
    label = "Wrapper for the montsec codec"
    tags = {"data compression", "image", "codec"}
    authors = ["Pau Quintas Torra", "Xavier Fernandez Mellado"]
    contrib_authors = ["Group on Interactive Coding of Images (GICI)"]
    tested_on = {"linux", "macos"}
