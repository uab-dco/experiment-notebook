import enb


class AgentSkillTemplate(enb.plugins.Template):
    """Copy enb_skill.md, a skill file that tells an AI agent how to write, run and check enb experiments, into the
    destination folder. For Claude Code, place it as `.claude/skills/enb/SKILL.md`.
    """
    name = "agent-skill"
    label = "Copy enb_skill.md, instructions for AI agents that write and run enb experiments " \
            "(for Claude Code: .claude/skills/enb/SKILL.md)."
    tags = {"documentation", "template"}
    tested_on = {"linux"}
    # Only a markdown file is copied: jinja2 (needed by templates with .enbt files) is not required
    required_pip_modules = []
