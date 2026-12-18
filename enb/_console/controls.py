#!/usr/bin/env python3
"""What the user changes while the run is going, with the keys of the screen (see :mod:`enb._console.screen`): the time
that each character of the plots of the speed stands for (F7). The state is in the attribute of a class, not of the module,
so that it is not part of what a table sends to its workers."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

#: The time that the whole width of the plots of the speed stands for (seconds), to choose from: round times, so that the
#: scale written after the plot is easy to read. The plot has the same scale all the experiment (each character is that time
#: over its width), begins with one character and grows to the left up to the width that it has, then shows the last part
SPEED_SPANS = (60.0, 300.0, 600.0, 900.0, 1800.0, 3600.0, 3 * 3600.0, 6 * 3600.0, 12 * 3600.0, 86400.0)
DEFAULT_SPEED_SPAN = 600.0


class Controls:
    """The values that the keys change."""
    speed_span = DEFAULT_SPEED_SPAN


def speed_span() -> float:
    """Seconds that the whole plots of the speed stand for."""
    return Controls.speed_span


def next_speed_span() -> float:
    """Change the time of the plots to the next of `SPEED_SPANS` (the first one after the last) and return it."""
    position = next((index for index, value in enumerate(SPEED_SPANS) if value > Controls.speed_span), 0)
    Controls.speed_span = SPEED_SPANS[position]
    return Controls.speed_span


def span_text(seconds: float) -> str:
    """A round time as the scale of the plots writes it: `1m`, `10m`, `1h`, `12h`, `1d`."""
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size and seconds % size == 0:
            return f"{int(seconds // size)}{unit}"
    return f"{seconds:g}s"


#: The keys of the controls, from F5 on: the CPU limit, the memory limit and the time that each character of the plots of the
#: speed stands for (the screen writes them in its bottom border)
CPU_KEY, MEMORY_KEY, SPEED_SCALE_KEY = "f5", "f6", "f7"


def shortcuts() -> list[tuple[str, str]]:
    """The keys that change something while the run goes on, as (key, what it does), in the order that they are written."""
    return [("F5", "CPU limit"), ("F6", "mem limit"), ("F7", "plot time scale")]


class Editor:
    """The limits editor, while it is open (`kind` is "cpu" or "memory"): `targets` are all the machines and then each machine,
    dicts with `name`, `node` (None for all of them), `maximum`, `current` (what applies now) and `value` (what is being
    chosen); `selected` is the position of the one that the keys change."""
    kind: str | None = None
    targets: list[dict] = []
    selected = 0


def editing() -> bool:
    """True while the editor of a limit is open: it takes the keys."""
    return Editor.kind is not None


def _memory_default() -> float:
    """The memory limit of the options, as a fraction of the RAM."""
    try:
        import enb.tables._ram_budget  # pylint: disable=import-outside-toplevel
        return float(enb.tables._ram_budget.default_memory_limit())
    except Exception:  # pylint: disable=broad-except
        return 0.9


def open_editor(kind: str, machines: list[dict] | None = None) -> None:
    """Open the editor of the `kind` ("cpu" or "memory") limit. `machines` are the dicts of the machines of the box (`name`,
    `cpus`, `total_cpus`); by default, those that the box last drew."""
    import enb.parallel._limits as limits  # pylint: disable=import-outside-toplevel
    if machines is None:
        from enb._console import settings  # pylint: disable=import-outside-toplevel
        machines = list(settings.last_nodes)
    if not machines:
        import socket  # pylint: disable=import-outside-toplevel
        import os  # pylint: disable=import-outside-toplevel
        machines = [dict(name=socket.gethostname(), cpus=os.cpu_count(), total_cpus=os.cpu_count())]
    biggest = max([int(m.get("usable_cpus") or m.get("total_cpus") or m.get("cpus") or 1) for m in machines])
    targets = []
    if kind == "cpu":
        everywhere = limits.get("cpu")
        targets.append(dict(name=limits.EVERYWHERE, node=None, maximum=biggest,
                            current=biggest if everywhere is None else everywhere))
        for machine in machines:
            own = limits.get("cpu", machine["name"])
            maximum = int(machine.get("usable_cpus") or machine.get("total_cpus") or machine.get("cpus") or 1)
            allowed = machine.get("cpus") or maximum
            targets.append(dict(name=machine["name"], node=machine["name"], maximum=maximum,
                                current=own if own is not None else min(allowed, everywhere or allowed)))
    else:
        everywhere = limits.get("memory")
        default = _memory_default()
        # the most that a machine can use is all its RAM and its swap, so it depends on the swap that it has
        maximums = [limits.max_memory((m.get("usage") or {}).get("ram_total"), (m.get("usage") or {}).get("swap_total"))
                    for m in machines]
        targets.append(dict(name=limits.EVERYWHERE, node=None, maximum=max(maximums),
                            current=default if everywhere is None else everywhere))
        for machine, maximum in zip(machines, maximums):
            own = limits.get("memory", machine["name"])
            current = own if own is not None else (default if everywhere is None else everywhere)
            targets.append(dict(name=machine["name"], node=machine["name"], maximum=maximum,
                                current=min(current, maximum)))
    for target in targets:
        target["value"] = target["current"]
    Editor.kind, Editor.targets, Editor.selected = kind, targets, 0


def close_editor(confirm: bool) -> None:
    """Close the editor. With `confirm`, the limits that were changed apply to the stage that is running."""
    import threading  # pylint: disable=import-outside-toplevel
    import enb.parallel._limits as limits  # pylint: disable=import-outside-toplevel
    kind, targets = Editor.kind, Editor.targets
    Editor.kind, Editor.targets, Editor.selected = None, [], 0
    if not confirm or kind is None:
        return
    changed = False
    for target in targets:
        if target["value"] == target["current"]:
            continue
        changed = True
        if target["node"] is None:  # all the machines: the limits of each one are replaced
            for node in list(limits.Limits.nodes):
                limits.set_limit(kind, None, node)
            limits.set_limit(kind, target["value"])
        else:
            limits.set_limit(kind, target["value"], target["node"])
    if changed:
        try:
            import enb.tables._ram_gate  # pylint: disable=import-outside-toplevel
            run = enb.tables._ram_gate.run_token()
            threading.Thread(target=limits.publish, args=(run,), daemon=True, name="enb-limits").start()
        except Exception:  # pylint: disable=broad-except
            pass


def _step(target: dict, direction: int) -> None:
    """Change the value of a target of the editor by one step up (1) or down (-1)."""
    import enb.parallel._limits as limits  # pylint: disable=import-outside-toplevel
    if Editor.kind == "cpu":
        target["value"] = int(min(target["maximum"], max(1, target["value"] + direction)))
    else:
        value = round((target["value"] + direction * limits.MEMORY_STEP) / limits.MEMORY_STEP) * limits.MEMORY_STEP
        target["value"] = round(min(target["maximum"], max(limits.MIN_MEMORY, value)), 4)


def value_text(kind: str | None, value: float | int) -> str:
    """The value of a limit as the editor writes it: a number of CPUs or a percentage of the RAM."""
    return f"{int(value)} CPUs" if kind == "cpu" else f"{value:.0%}"


def editor_lines(width: int, rows: int):
    """The `rows` rows (the first is the title) that the screen shows instead of the log while the editor is open:
    one per machine, the selected one marked, with the value that is being chosen and what applies now."""
    import rich.text  # pylint: disable=import-outside-toplevel
    kind, targets = Editor.kind, Editor.targets
    what = "CPU limit" if kind == "cpu" else "Memory limit (RAM, then swap over 100%)"
    title = rich.text.Text(no_wrap=True)
    title.append(what, style="bold")
    hint = "↑↓ machine  ←→ change  Enter apply  Esc cancel"
    title.append(" " * max(2, width - title.cell_len - len(hint)) + hint, style="#8a8a8a")
    visible = max(0, rows - 1)
    first = min(max(0, Editor.selected - visible + 1), max(0, len(targets) - visible))
    out = [title]
    name_width = max([len(t["name"]) for t in targets] + [1])
    for position in range(first, min(len(targets), first + visible)):
        target = targets[position]
        selected = position == Editor.selected
        row = rich.text.Text(no_wrap=True, overflow="ellipsis")
        row.append("▶ " if selected else "  ", style="bold")
        row.append(f"{target['name']:<{name_width}}", style="bold" if selected else "")
        row.append(f"  {value_text(kind, target['value']):>9}", style="bold #28c9ff" if selected else "")
        if target["value"] != target["current"]:
            row.append(f"  (now {value_text(kind, target['current'])})", style="#8a8a8a")
        if kind == "memory":  # RAM and swap of the machine
            row.append(f"  at most {value_text(kind, target['maximum'])}", style="#8a8a8a")
        out.append(row)
    out += [rich.text.Text("")] * (rows - len(out))
    return out


def handle_key(name: str) -> bool:
    """The key handler of the screen: True if it used the key."""
    if name in (CPU_KEY, MEMORY_KEY):
        kind = "cpu" if name == CPU_KEY else "memory"
        if Editor.kind == kind:
            close_editor(False)
        else:
            open_editor(kind)
        return True
    if editing():
        if name == "up":
            Editor.selected = max(0, Editor.selected - 1)
        elif name == "down":
            Editor.selected = min(len(Editor.targets) - 1, Editor.selected + 1)
        elif name in ("left", "right"):
            _step(Editor.targets[Editor.selected], 1 if name == "right" else -1)
        elif name in ("\r", "\n"):
            close_editor(True)
        elif name == "\x1b":
            close_editor(False)
        return True  # while it is open, the editor takes all the keys
    if name == SPEED_SCALE_KEY:
        next_speed_span()
        return True
    return False
