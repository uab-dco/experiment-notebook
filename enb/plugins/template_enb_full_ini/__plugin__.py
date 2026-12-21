import os
import datetime

import enb
from enb.config import options


class EnbFullIniTemplate(enb.plugins.Template):
    """Copy the complete enb.ini (every option, commented out) in the destination project folder.
    """
    name = "enb.full.ini"
    author = ["Miguel Hernández-Cabronero"]
    label = "Copy the complete enb.ini, with every option of enb (all commented out), as enb.ini in the " \
            "project folder. See enb.ini for a short version with the most common options."
    tags = {"project"}
    tested_on = {"linux", "windows"}

    @classmethod
    def build(cls, installation_dir: str) -> None:
        full_ini_path = os.path.join(enb.enb_installation_dir, "config", "enb.ini")
        output_path = os.path.join(installation_dir, "enb.ini")
        if os.path.exists(output_path) and not options.force:
            raise ValueError(f"Output file {output_path} exists. Refusing to overwrite.")
        with open(full_ini_path, "r", encoding="utf-8") as input_file, \
                open(output_path, "w", encoding="utf-8") as output_file:
            output_file.write(
                f"# Project created {datetime.datetime.now()}.\n"
                f"# Complete enb.ini. Default option values can be changed by uncommenting them below.\n"
                f"# NOTE: CLI options overwrite the ones defined in this file.\n"
                "\n")
            output_file.write("".join(f"# {line}" for line in input_file.readlines()))
