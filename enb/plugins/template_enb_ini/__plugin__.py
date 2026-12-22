import os
import datetime

import enb
from enb.config import options


class EnbIniTemplate(enb.plugins.Template):
    """Copy a short enb.ini, with the most common options, in the destination project folder.
    """
    name = "enb.ini"
    author = ["Miguel Hernández-Cabronero"]
    label = "Copy a short enb.ini with the most common options (all commented out) in the project folder. " \
            "For every option, install enb.full.ini."
    tags = {"project"}
    tested_on = {"linux", "windows"}

    @classmethod
    def build(cls, installation_dir: str) -> None:
        output_path = os.path.join(installation_dir, "enb.ini")
        if os.path.exists(output_path) and not options.force:
            raise ValueError(f"Output file {output_path} exists. Refusing to overwrite.")
        short_path = os.path.join(enb.enb_installation_dir, "config", "enb_ini_short.template")
        with open(short_path, "r", encoding="utf-8") as input_file, \
                open(output_path, "w", encoding="utf-8") as output_file:
            output_file.write(f"# Project created {datetime.datetime.now()}.\n"
                              f"# NOTE: CLI options overwrite the ones defined in this file.\n\n")
            output_file.write(input_file.read())
