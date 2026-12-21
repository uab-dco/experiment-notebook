#!/usr/bin/env python3
"""Help screens of the main ``enb`` command: boxes with colors, like the progress box.

One renderer draws everything the user sees about how to use ``enb``: the bare command and ``enb -h`` (the same
screen: the commands grouped in categories), ``enb <command> -h`` (the syntax of the command, its arguments and
options, and some examples) and the message of a usage mistake (the error followed by the card of that command).
The text comes from the :mod:`argparse` parsers of :mod:`enb.__main__`, which only parse; a parser can carry
more structure in these attributes (all optional):

- ``enb_category``: on a subcommand parser, the title of the category it is listed under in the main screen.
- ``enb_sections``: a list of ``(title, [(label, description), ...])`` shown instead of what is derived from the
  arguments of the parser (e.g., for ``enb run``, whose options are not argparse arguments).
- ``enb_examples``: a list of ``(command, description)`` shown in an "Examples" box. An example whose command is long has its
  description on a line of its own under it, so that the description is not squeezed into a narrow column.
- ``enb_notes``: a list of ``(title, items)`` sections added after the arguments (or after the commands, for a command with
  subcommands), e.g. the grammar of what an argument means. An item is a text (a wrapped paragraph) or a
  ``(example, description)`` pair (the examples are aligned in a grid).
"""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/08"

from typing import TYPE_CHECKING
import argparse
import re
import sys

import rich.box
import rich.console
import rich.markup
import rich.padding
import rich.panel
import rich.table
import rich.text
from enb._console import terminal

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence
    from typing import IO, NoReturn

#: Maximum width of the boxes, so that they are readable in very wide terminals
MAX_WIDTH = 110
#: Styles, like those of the progress box (see :class:`enb._console.progress.ConsoleReporter`)
STYLE_BORDER = "#adadad"
STYLE_ACCENT = "#f3ac05 bold"
STYLE_CATEGORY = "#9b5ccb bold"
STYLE_COMMAND = "#45e193 bold"
STYLE_LABEL = "#787878"
STYLE_OPTION = "#1990ff"
STYLE_TEXT = "#bcbcbc"
STYLE_ERROR = "#ff3333 bold"
#: Styles of the placeholders of a syntax line, in order of appearance; each has the style of its row
STYLES_ARGUMENT = ("#9b5ccb bold", "#45e193 bold", "#1990ff bold", "#f3ac05 bold")
#: Category of the commands that declare none, and the order of the categories in the main screen
DEFAULT_CATEGORY = "Other"


def first_sentence(text: str | None) -> str:
    """Return the first sentence of `text` capitalized, without the final dot (e.g. `e.g.` does not end it)."""
    text = " ".join((text or "").split())
    match = re.search(r"(?<!\be\.g)(?<!\bi\.e)(?<!\betc)\.(?=\s|$)", text)
    text = text[:match.start()] if match else text
    return text[:1].upper() + text[1:]


def make_console(file: IO[str] | None = None, width: int | None = None) -> rich.console.Console:
    """Return the rich console used by the help screens. Colors are used only if the output is a terminal (and
    NO_COLOR is not set); the boxes are always drawn."""
    return terminal.console(file=file or sys.stdout, width=width, highlight=False, soft_wrap=False)


def box_width(console: rich.console.Console) -> int:
    return max(40, min(console.width, MAX_WIDTH))


def rows_table(rows: Iterable[Sequence[str] | str | None], label_style: str = STYLE_COMMAND, separator: str = ":",
               justify: rich.console.JustifyMethod = "right", label_width: int = 0) -> rich.table.Table:
    """Return a rich grid with the label right-aligned, the separator and the (wrapped) description of each row.
    A row that is None is a blank line; a row that is a plain string is a heading of the group of the next ones.
    The label column is at least `label_width` wide, so that several grids can share their columns."""
    table = rich.table.Table.grid(padding=(0, 1))
    table.add_column(justify=justify, no_wrap=True, min_width=label_width)
    table.add_column(no_wrap=True)
    table.add_column(ratio=1)
    for row in rows:
        if row is None:
            table.add_row("", "", "")
        elif isinstance(row, str):
            table.add_row(rich.text.Text(row, style=STYLE_CATEGORY, justify="left"), "", "")
        else:
            label, description, *style = row
            style = style[0] if style else label_style
            table.add_row(rich.text.Text(label, style=style),
                          rich.text.Text(separator, style=STYLE_LABEL),
                          rich.text.Text(description, style=STYLE_TEXT))
    return table


#: An example with a command longer than this has its description on a line of its own
LONG_EXAMPLE = 34


def examples_renderable(examples: Sequence[Sequence[str]]) -> rich.console.RenderableType:
    """The rows of an "Examples" box: ``command  # description``, aligned in a grid; the examples with a long command are
    shown as the command and, under it and indented, its description (wrapped), so the description keeps all the width."""
    parts, short = [], []
    width = max((len(command) for command, _ in examples if len(command) <= LONG_EXAMPLE), default=0)
    for command, description in examples:
        if len(command) <= LONG_EXAMPLE:
            short.append((command, description, STYLE_COMMAND))
            continue
        if short:
            parts.append(rows_table(short, separator="#", justify="left", label_width=width))
            short = []
        parts.append(rich.text.Text(command, style=STYLE_COMMAND))
        parts.append(rich.padding.Padding(rich.text.Text("# " + description, style=STYLE_TEXT), (0, 0, 0, 4)))
    if short:
        parts.append(rows_table(short, separator="#", justify="left", label_width=width))
    return rich.console.Group(*parts)


def note_renderable(title: str, items: Iterable[str | Sequence[str]]) -> rich.console.RenderableType:
    """A section of ``enb_notes``: the title, its paragraphs and, aligned, its ``(example, description)`` pairs."""
    parts, pairs = [rich.text.Text(title, style=STYLE_CATEGORY)], []
    for item in items:
        if isinstance(item, str):
            if pairs:
                parts.append(rows_table(pairs, separator="#", justify="left"))
                pairs = []
            parts.append(rich.text.Text(item, style=STYLE_TEXT))
        else:
            pairs.append((item[0], item[1], STYLE_COMMAND))
    if pairs:
        parts.append(rows_table(pairs, separator="#", justify="left"))
    return rich.console.Group(*parts)


def print_box(console: rich.console.Console, title: str, renderable: rich.console.RenderableType) -> None:
    """Draw `renderable` in a rounded box with the title (rich markup) on the top left."""
    console.print(rich.panel.Panel(renderable, title=title, title_align="left", box=rich.box.ROUNDED,
                                   border_style=STYLE_BORDER, width=box_width(console), padding=(0, 1)))


def subcommands(parser: argparse.ArgumentParser) -> list[tuple[str, argparse.ArgumentParser, str]]:
    """Return the list of (name, subparser, help) of the subcommands of the argparse parser."""
    found = []
    for action in parser._actions:  # pylint: disable=protected-access
        if isinstance(action, argparse._SubParsersAction):  # pylint: disable=protected-access
            helps = {choice.dest: choice.help for choice in action._choices_actions}  # pylint: disable=protected-access
            found += [(name, sub, helps.get(name) or sub.description or "") for name, sub in action.choices.items()
                      if helps.get(name) != argparse.SUPPRESS]
    return found


def syntax_title(prog: str, parser: argparse.ArgumentParser) -> tuple[str, list[str]]:
    """Return (rich markup of the syntax line, [placeholders]) of a command, with the placeholders colored."""
    markup = f"[{STYLE_ACCENT}]Syntax:[/] {rich.markup.escape(prog)}"
    placeholders = []
    if getattr(parser, "enb_syntax", None):
        return markup + f" [{STYLE_LABEL}]{rich.markup.escape(parser.enb_syntax)}[/]", placeholders
    for action in parser._actions:  # pylint: disable=protected-access
        if isinstance(action, argparse._SubParsersAction):  # pylint: disable=protected-access
            placeholders.append("<command>")
        elif not action.option_strings and action.dest and action.dest != argparse.SUPPRESS:
            name = (action.metavar if isinstance(action.metavar, str) else action.dest)
            placeholders.append(f"[{name}]" if action.nargs in ("?", "*") else f"<{name}>")
    for number, placeholder in enumerate(placeholders):
        markup += f" [{STYLES_ARGUMENT[number % len(STYLES_ARGUMENT)]}]{rich.markup.escape(placeholder)}[/]"
    if any(action.option_strings and action.help != argparse.SUPPRESS and "-h" not in action.option_strings
           for action in parser._actions):  # pylint: disable=protected-access
        markup += f" [{STYLE_LABEL}][options][/]"
    return markup.rstrip(), placeholders


def action_label(action: argparse.Action) -> str:
    """The text shown in the label column for an argparse action."""
    if action.option_strings:
        metavar = f" {action.metavar if isinstance(action.metavar, str) else action.dest.upper()}" \
            if action.nargs != 0 and not isinstance(action, (argparse._StoreTrueAction,  # pylint: disable=protected-access
                                                              argparse._StoreFalseAction,  # pylint: disable=protected-access
                                                              argparse._CountAction)) else ""  # pylint: disable=protected-access
        return ", ".join(action.option_strings) + metavar
    return action.metavar if isinstance(action.metavar, str) else action.dest


def derived_sections(parser: argparse.ArgumentParser) -> list[tuple[str | None, list[tuple[str, str, str]]]]:
    """Return the (title, rows) of the arguments and options of the parser, from its argparse groups."""
    sections = []
    for group in parser._action_groups:  # pylint: disable=protected-access
        rows = []
        for action in group._group_actions:  # pylint: disable=protected-access
            if isinstance(action, argparse._SubParsersAction) or action.help == argparse.SUPPRESS \
                    or not action.dest and not action.option_strings:
                continue
            description = first_sentence(action.help) if action.help else ""
            if action.help and "%(default)" in action.help:
                description = description % dict(default=action.default)
            if action.option_strings and "-h" in action.option_strings:
                continue
            rows.append((action_label(action), description,
                         STYLE_OPTION if action.option_strings else STYLES_ARGUMENT[len(sections) % 4]))
        if rows:
            title = {"positional arguments": "Arguments", "options": "Options",
                     "optional arguments": "Options"}.get(group.title, group.title)
            sections.append((title, rows))
    return sections


def main_screen(parser: argparse.ArgumentParser, console: rich.console.Console) -> None:
    """Draw the screen of the bare command and ``-h``: the commands grouped in categories."""
    found = {}
    for name, sub, summary in subcommands(parser):
        found.setdefault(getattr(sub, "enb_category", DEFAULT_CATEGORY), []).append((name, first_sentence(summary)))
    order = list(getattr(parser, "enb_category_order", ())) + [c for c in found if c not in
                                                              getattr(parser, "enb_category_order", ())]
    command_order = list(getattr(parser, "enb_command_order", ()))
    categories = {c: sorted(found[c], key=lambda entry: command_order.index(entry[0]) if entry[0] in command_order
                            else len(command_order)) for c in order if c in found}
    rows = []
    for number, (category, commands) in enumerate(categories.items()):
        rows += ([None] if number else []) + [category] + commands
    console.print()
    tagline = getattr(parser, "enb_tagline", None)
    if tagline:
        console.print(rich.text.Text.from_markup(f"[{STYLE_ACCENT}]{parser.prog}[/][{STYLE_TEXT}]: {tagline}[/]"))
    print_box(console, f"[{STYLE_ACCENT}]Syntax:[/] {parser.prog} [{STYLES_ARGUMENT[0]}]<command>[/] "
                       f"[{STYLE_LABEL}][options][/]", rows_table(rows))
    if parser.description and not tagline:
        console.print(rich.text.Text(first_sentence(parser.description) + ".", style=STYLE_TEXT), width=box_width(console))
    console.print(rich.text.Text(f"Use `{parser.prog} <command> -h` for the details of a command.",
                                 style=STYLE_LABEL))
    examples = getattr(parser, "enb_examples", None)
    if examples:
        print_box(console, f"[{STYLE_ACCENT}]Examples[/]", examples_renderable(examples))


def command_screen(parser: argparse.ArgumentParser, console: rich.console.Console) -> None:
    """Draw the card of a command: its syntax, what it does, its arguments and options, and some examples."""
    if any(isinstance(action, argparse._SubParsersAction) for action in parser._actions):  # pylint: disable=protected-access
        subs = [(name, first_sentence(summary)) for name, _, summary in subcommands(parser)]
        title, _ = syntax_title(parser.prog, parser)
        console.print()
        body = []
        if parser.description:
            body += [rich.text.Text(parser.description.strip(), style=STYLE_TEXT), rich.text.Text("")]
        body.append(rows_table(["Commands"] + subs))
        for note_title, note_rows in getattr(parser, "enb_notes", None) or ():
            body += [rich.text.Text(""), note_renderable(note_title, note_rows)]
        print_box(console, title, rich.console.Group(*body))
        console.print(rich.text.Text(f"Use `{parser.prog} <command> -h` for the details of a command.",
                                     style=STYLE_LABEL))
        examples = getattr(parser, "enb_examples", None)
        if examples:
            print_box(console, f"[{STYLE_ACCENT}]Examples[/]", examples_renderable(examples))
        return
    title, _ = syntax_title(parser.prog, parser)
    sections = list(getattr(parser, "enb_sections", None) or derived_sections(parser))
    body = []
    if parser.description:
        body.append(rich.text.Text(parser.description.strip(), style=STYLE_TEXT))
        body.append(rich.text.Text(""))
    for number, (section_title, section_rows) in enumerate(sections):
        if number:
            body.append(rich.text.Text(""))
        body.append(rows_table([section_title] + list(section_rows)))
    for note_title, note_items in getattr(parser, "enb_notes", None) or ():
        body += [rich.text.Text(""), note_renderable(note_title, note_items)]
    console.print()
    print_box(console, title, rich.console.Group(*body))
    examples = getattr(parser, "enb_examples", None)
    if examples:
        print_box(console, f"[{STYLE_ACCENT}]Examples[/]", examples_renderable(examples))


def show_help(parser: argparse.ArgumentParser, file: IO[str] | None = None) -> None:
    """Draw the help of the parser: the main screen if it is the main one, else the card of the command."""
    console = make_console(file)
    if getattr(parser, "enb_is_main", False):
        main_screen(parser, console)
    else:
        command_screen(parser, console)


def show_error(parser: argparse.ArgumentParser, message: str, file: IO[str] | None = None) -> None:
    """Draw the message of a usage mistake in a box, followed by the help of the command that was used."""
    file = file or sys.stderr
    console = make_console(file)
    print_box(console, f"[{STYLE_ERROR}]Error[/] {rich.markup.escape(parser.prog)}",
              rich.text.Text(message, style=STYLE_TEXT))
    show_help(parser, file)


class HelpArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that shows its help and its errors with the screens of this module. Its subparsers (made by
    `add_subparsers`) are of the same class."""

    enb_is_main = False

    def format_help(self) -> str:
        import io
        buffer = io.StringIO()
        show_help(self, buffer)
        return buffer.getvalue()

    def print_help(self, file=None) -> None:
        show_help(self, file or sys.stdout)

    def error(self, message: str) -> NoReturn:
        show_error(self, message)
        sys.exit(2)
