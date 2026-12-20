import enb


class CustomKitsTemplate(enb.plugins.Template):
    """Copy three example kits of your own (a LaTeX report, Beamer slides and a Markdown report, with a logo and a colour in
    their `style/` folder) into the destination folder. Then `enb report kits add <folder>` makes them available to
    `enb report new` in every project, next to those of enb. Edit them (logo, colours, class) to make them those of your
    institution or group.
    """
    name = "custom-kits"
    label = "Copy example kits (report, slides, Markdown report with a logo) to adapt as your own for `enb report kits add`."
    tags = {"documentation", "template", "reports"}
    tested_on = {"linux"}
    required_pip_modules = []
