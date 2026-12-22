#!/usr/bin/env python3
"""What the user changes while the run is going, with the keys of the screen (see :mod:`enb._console.screen`): the time
that each character of the plots of the speed stands for (F7). The state is in the attribute of a class, not of the module,
so that it is not part of what a table sends to its workers."""

from __future__ import annotations

__author__ = "Miguel Hernández-Cabronero"
__since__ = "2026/12/18"

import os

#: The time that the whole width of the plots of the speed stands for (seconds), to choose from: round times, so that the
#: scale written after the plot is easy to read. The plot has the same scale all the experiment (each character is that time
#: over its width), begins with one character and grows to the left up to the width that it has, then shows the last part.
#: 0 is `all`: the whole run, in the width of the plot (it is stretched as the run goes on, so it is always autoscaled)
ALL_SPAN = 0.0
SPEED_SPANS = (ALL_SPAN, 60.0, 300.0, 600.0, 900.0, 1800.0, 3600.0, 3 * 3600.0, 6 * 3600.0, 12 * 3600.0, 86400.0)
DEFAULT_SPEED_SPAN = ALL_SPAN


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
    """A round time as the scale of the plots writes it: `1m`, `10m`, `1h`, `12h`, `1d`, and `all` for the whole run."""
    if not seconds:
        return "all"
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60)):
        if seconds >= size and seconds % size == 0:
            return f"{int(seconds // size)}{unit}"
    return f"{seconds:g}s"


#: The keys of the controls, from F5 on: the CPU limit, the memory limit and the time that each character of the plots of the
#: speed stands for (the screen writes them in its bottom border)
CPU_KEY, MEMORY_KEY, SPEED_SCALE_KEY, AGGRESSIVENESS_KEY = "f5", "f6", "f7", "f8"
#: How much the aggressiveness of the RAM gate changes with each key
AGGRESSIVENESS_STEP = 0.1
#: What stands for the plots in the bottom line (three bars of growing height)
SCALE_ICON = "▁▃▅"


def shortcuts() -> list[tuple[str, str]]:
    """The keys that change something while the run goes on, as (key, what it does), in the order that they are written."""
    return [("F5", "CPU limit"), ("F6", "mem limit"), ("F7", f"{SCALE_ICON} {span_text(Controls.speed_span)}"),
            ("F8", "RAM packing")]


class Editor:
    """The limits editor, while it is open (`kind` is "cpu", "memory" or "aggressiveness"): `targets` are all the machines and then each machine,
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


def _aggressiveness_default() -> float:
    """The aggressiveness of the RAM gate that applies when the user did not change it."""
    try:
        import enb.tables._ram_budget  # pylint: disable=import-outside-toplevel
        return float(enb.tables._ram_budget.tuning.aggressiveness)
    except Exception:  # pylint: disable=broad-except
        return 0.0


def open_editor(kind: str, machines: list[dict] | None = None) -> None:
    """Open the editor of the `kind` ("cpu", "memory" or "aggressiveness") limit. `machines` are the dicts of the machines of the box (`name`,
    `cpus`, `total_cpus`, `max_cpus`, `usage`); by default, those that the box last drew.

    The most CPUs of a machine is what may run there whatever the limit (`max_cpus`: the processes of the local pool, or
    the CPUs that ray has in the node, e.g. its `cpu_limit` in the cluster CSV), and its value at first is what applies
    now. The most memory is its RAM and swap. With a `memory_limit` of 0 (unlimited), the memory limit starts as
    `unlimited` (0), and the first step from there goes to `limits.START_MEMORY`; going past the most brings `unlimited` back."""
    import enb.parallel._limits as limits  # pylint: disable=import-outside-toplevel
    if machines is None:
        from enb._console import settings  # pylint: disable=import-outside-toplevel
        machines = list(settings.last_nodes)
    if not machines:
        import socket  # pylint: disable=import-outside-toplevel
        from enb.config import options  # pylint: disable=import-outside-toplevel
        pool = options.cpu_limit if options.cpu_limit and options.cpu_limit > 0 else (os.cpu_count() or 1)
        machines = [dict(name=socket.gethostname(), cpus=pool, total_cpus=os.cpu_count(),
                         max_cpus=limits.local_ceiling(pool))]
    targets = []
    if kind == "cpu":
        everywhere = limits.get("cpu")
        # what may run in each machine whatever the limit
        maximums = [int(m.get("max_cpus") or m.get("cpus") or m.get("total_cpus") or 1) for m in machines]
        biggest = max(maximums)
        targets.append(dict(name=limits.EVERYWHERE, node=None, maximum=biggest,
                            current=biggest if everywhere is None else min(int(everywhere), biggest)))
        for machine, maximum in zip(machines, maximums):
            own = limits.get("cpu", machine["name"])
            chosen = own if own is not None else everywhere
            targets.append(dict(name=machine["name"], node=machine["name"], maximum=maximum,
                                current=maximum if chosen is None else max(1, min(int(chosen), maximum))))
    elif kind == "aggressiveness":
        # How many rows the RAM gate of each machine packs: 0 reserves the whole peak of every row, 1 what they use on average
        default = _aggressiveness_default()
        everywhere = limits.get("aggressiveness")
        targets.append(dict(name=limits.EVERYWHERE, node=None, maximum=1.0,
                            current=default if everywhere is None else everywhere))
        for machine in machines:
            own = limits.get("aggressiveness", machine["name"])
            chosen = own if own is not None else everywhere
            targets.append(dict(name=machine["name"], node=machine["name"], maximum=1.0,
                                current=default if chosen is None else chosen))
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
            # what the cluster CSV says of the machine (its memory_limit, kept as the fraction of RAM that stays free) is
            # the limit that applies to it until it is changed here
            from_csv = None if machine.get("ram_floor") is None else round(1.0 - float(machine["ram_floor"]), 4)
            current = own if own is not None else (
                from_csv if from_csv is not None else (default if everywhere is None else everywhere))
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
        # 0 is a memory limit of `unlimited`, that of the options (see open_editor)
        value = None if kind == "memory" and not target["value"] else target["value"]
        if target["node"] is None:  # all the machines: the limits of each one are replaced
            for node in list(limits.Limits.nodes):
                limits.set_limit(kind, None, node)
            limits.set_limit(kind, value)
        else:
            limits.set_limit(kind, value, target["node"])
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
    elif Editor.kind == "aggressiveness":
        target["value"] = round(min(1.0, max(0.0, round((target["value"] + direction * AGGRESSIVENESS_STEP) / AGGRESSIVENESS_STEP)
                                             * AGGRESSIVENESS_STEP)), 4)
    elif not target["value"]:  # unlimited (a memory_limit of 0): the first step, either way, is the central default
        target["value"] = round(min(target["maximum"], limits.START_MEMORY), 4)
    elif direction > 0 and target["value"] >= target["maximum"] and not _memory_default():
        target["value"] = 0  # past the most, unlimited again, as the options say
    else:
        value = round((target["value"] + direction * limits.MEMORY_STEP) / limits.MEMORY_STEP) * limits.MEMORY_STEP
        target["value"] = round(min(target["maximum"], max(limits.MIN_MEMORY, value)), 4)


def value_text(kind: str | None, value: float | int) -> str:
    """The value of a limit as the editor writes it: a number of CPUs, a percentage of the RAM, or the aggressiveness."""
    if kind == "cpu":
        return f"{int(value)} CPU" + ("s" if int(value) != 1 else "")
    if kind == "aggressiveness":
        return f"{value:.1f}"
    return f"{value:.0%}" if value else "unlimited"


def not_applied() -> str | None:
    """Why the limits would not apply to the stage that runs, or None: with ray, the nodes only hold the rows that wait in
    their gate, which the `ram_gate` option turns off."""
    try:
        import enb.tables._ram_budget  # pylint: disable=import-outside-toplevel
        import enb.parallel._ray  # pylint: disable=import-outside-toplevel
        if enb.parallel._ray.is_ray_enabled() and not enb.tables._ram_budget.tuning.ram_gate:
            return "not applied in the nodes: the RAM gate is off"
    except Exception:  # pylint: disable=broad-except
        pass
    return None


def _ray_enabled() -> bool:
    try:
        import enb.parallel._ray  # pylint: disable=import-outside-toplevel
        return bool(enb.parallel._ray.is_ray_enabled())
    except Exception:  # pylint: disable=broad-except
        return False


def editor_lines(width: int, rows: int):
    """The `rows` rows (the first is the title) that the screen shows instead of the log while the editor is open:
    one per machine, the selected one marked, with the value that is being chosen, what applies now and the most that it
    can be. If not all the machines fit, the rows follow the selected one and the title tells which it is (`2/9`). The
    keys are written at the right of the title if they fit in `width`."""
    import rich.text  # pylint: disable=import-outside-toplevel
    kind, targets = Editor.kind, Editor.targets
    rows = max(1, rows)
    what = {"cpu": "CPU limit", "aggressiveness": "RAM packing (0: reserve the peak of every row, 1: what they use on average)"
            }.get(kind, "Memory limit (RAM, then swap over 100%)")
    visible = rows - 1
    title = rich.text.Text(no_wrap=True, overflow="ellipsis")
    title.append(what, style="bold")
    if not_applied():
        title.append(f"  ({not_applied()})", style="#ff9f1c")
    elif kind == "aggressiveness" and not _ray_enabled():
        title.append("  (it applies with ray, in the RAM gate of the nodes)", style="#ff9f1c")
    if len(targets) > visible:
        title.append(f"  {Editor.selected + 1}/{len(targets)}", style="#8a8a8a")
    for hint in ("↑↓ machine  ←→ change  Enter apply  Esc cancel", "Enter apply  Esc cancel"):
        if title.cell_len + 2 + len(hint) <= width:
            title.append(" " * (width - title.cell_len - len(hint)) + hint, style="#8a8a8a")
            break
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
        # what the machine can run (the processes of the pool or the CPUs of ray), or its RAM and swap
        row.append(f"  at most {value_text(kind, target['maximum'])}", style="#8a8a8a")
        out.append(row)
    out += [rich.text.Text("")] * (rows - len(out))
    return out


def handle_key(name: str) -> bool:
    """The key handler of the screen: True if it used the key."""
    if name in (CPU_KEY, MEMORY_KEY, AGGRESSIVENESS_KEY):
        kind = {CPU_KEY: "cpu", MEMORY_KEY: "memory", AGGRESSIVENESS_KEY: "aggressiveness"}[name]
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
