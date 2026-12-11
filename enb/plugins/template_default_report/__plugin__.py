import enb


class DefaultReportTemplate(enb.plugins.Template):
    """Copy the editable `report/default_report` and `report/default_slides` folders (the LaTeX class of the report and
    the skeletons of both documents) into a project. `enb report` builds them from what the experiments produced.
    """
    name = "default-report"
    label = "Copy report/default_report and report/default_slides, the documents that `enb report` builds " \
            "from the figures and tables of an experiment."
    tags = {"documentation", "template"}
    tested_on = {"linux"}
    # Only LaTeX files are copied: jinja2 (needed by templates with .enbt files) is not required
    required_pip_modules = []
