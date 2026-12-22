#!/usr/bin/env python3
"""Record a command in a terminal and render the recording as a GIF, for the front page of the documentation.

Used by `frontpage_gallery.py` (needs `pyte` and `pillow`):

    enb_gif.py record --size 92x34 --out run.cast --cwd folder -- python3 script.py
    enb_gif.py render run.cast --out run.gif --title "enb run" --speed 1 --max-gap 3600 --fps 6 --font-size 16

`record` (with `--step`s, instead of a command: it types them in a shell, as a person would) runs the command in a tmux session of the given size (columns x rows), a real terminal that answers what the
program asks of it, and writes a snapshot of its screen (with colors) every 0.1 seconds to a JSON file. `render` replays it in a terminal emulator and draws a window with the screen at `--fps` frames per
second (the real time divided by `--speed`; silences longer than `--max-gap` seconds are shortened to it), cropped to
the lines that were used, holding the last frame `--hold` seconds. Frames that do not change are merged; if the GIF is
larger than `--max-kb`, the frame rate is lowered until it is not.
"""
import argparse
import json
import os
import select
import struct
import sys
import time

THEME = dict(background="#1b1f27", titlebar="#252a34", title="#9aa1b0", foreground="#cdd2dc", border="#3a404c")
#: pyte color names (and the bright variants) -> color
PALETTE = {
    "black": "#1b1f27", "red": "#e5605c", "green": "#6cc24a", "brown": "#e8b230", "blue": "#5b9bd5",
    "magenta": "#a779e0", "cyan": "#38b6a8", "white": "#cdd2dc",
    "brightblack": "#6b7280", "brightred": "#ff7b72", "brightgreen": "#8be56b", "brightbrown": "#ffd25a",
    "brightblue": "#79b8ff", "brightmagenta": "#c297ff", "brightcyan": "#56d4c4", "brightwhite": "#ffffff",
}
FONTS = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf", "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/noto/NotoSansSymbols2-Regular.ttf",
         "/usr/share/fonts/truetype/noto/NotoSansSymbols-Regular.ttf"]
BOLD_FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def record(arguments):
    """Record the command, or, with `--step`, a shell in which those steps are typed (see the documentation above)."""
    import re
    import shlex
    import subprocess
    columns, rows = (int(v) for v in arguments.size.split("x"))
    command = arguments.command[1:] if arguments.command[:1] == ["--"] else arguments.command
    socket = f"enbgif{os.getpid()}"
    if arguments.step:
        command = ["env", "PS1=$ ", "bash", "--norc", "--noprofile", "-i"]

    def tmux(*args):
        return subprocess.run(["tmux", "-L", socket, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                              check=False).stdout

    subprocess.run(["tmux", "-L", socket, "new-session", "-d", "-x", str(columns), "-y", str(rows), "-c",
                    os.path.abspath(arguments.cwd), shlex.join(command) + ("" if arguments.step else "; sleep 1")], check=True)
    snapshots, start = [], time.time()
    steps = ([r"wait:^\$ *$"] if arguments.step else []) + list(arguments.step)  # the shell is ready first
    waiting, wait_deadline = None, 0.0

    def plain(text):
        return re.sub(r"\x1b\[[0-9;?]*[a-zA-Z]", "", text)

    try:
        while True:
            screen = tmux("capture-pane", "-e", "-p")  # what is visible, also if the program uses the alternate screen
            if not screen:
                break  # the session ended
            if not snapshots or snapshots[-1][1] != screen:
                snapshots.append([round(time.time() - start, 3), screen])
            if waiting is not None:
                if re.search(waiting, plain(screen), re.MULTILINE):
                    waiting = None
                elif time.time() > wait_deadline:
                    raise TimeoutError(f"waited for {waiting!r}:\n{plain(screen)}")
            while waiting is None and steps:
                kind, _, value = steps.pop(0).partition(":")
                if kind == "type":
                    tmux("send-keys", "-l", value)
                    tmux("send-keys", "Enter")
                    time.sleep(0.5)  # the command is on the screen before anything is waited for
                elif kind == "mark":
                    snapshots.clear()  # what was recorded so far (a warm-up) is not part of the capture
                    start = time.time()
                elif kind == "key":
                    tmux("send-keys", value)
                elif kind == "sleep":
                    time.sleep(float(value))
                elif kind == "wait":
                    waiting, wait_deadline = value, time.time() + 600
                else:
                    raise ValueError(f"unknown step {kind!r}")
            if arguments.step and not steps and waiting is None:
                time.sleep(arguments.hold_end)
                tmux("capture-pane", "-p")
                final = tmux("capture-pane", "-e", "-p")
                if final and final != snapshots[-1][1]:
                    snapshots.append([round(time.time() - start, 3), final])
                break
            time.sleep(0.1)
    finally:
        tmux("kill-server")
    with open(arguments.out, "w", encoding="utf-8") as file:
        json.dump(dict(columns=columns, rows=rows, events=snapshots), file)


def _color(name, default):
    if name == "default":
        return default
    if name in PALETTE:
        return PALETTE[name]
    if len(name) == 6:
        try:
            int(name, 16)
            return "#" + name
        except ValueError:
            pass
    return default


class _Glyphs:
    """Fonts with a fallback for the characters that the main font does not have (found in their character maps)."""

    def __init__(self, size):
        from fontTools.ttLib import TTFont
        from PIL import ImageFont
        paths = [p for p in FONTS if os.path.isfile(p)]
        self.fonts = [ImageFont.truetype(p, size) for p in paths]
        self.maps = [set(TTFont(p, fontNumber=0).getBestCmap()) for p in paths]
        self.bold = ImageFont.truetype(BOLD_FONT, size) if os.path.isfile(BOLD_FONT) else self.fonts[0]
        self.bold_map = set(TTFont(BOLD_FONT).getBestCmap()) if os.path.isfile(BOLD_FONT) else set()
        self.cache = {}

    def font(self, char, bold):
        key = (char, bold)
        if key not in self.cache:
            code = ord(char)
            if bold and code in self.bold_map:
                self.cache[key] = self.bold
            else:
                self.cache[key] = next((f for f, m in zip(self.fonts, self.maps) if code in m), self.fonts[0])
        return self.cache[key]


#: The box-drawing characters that the borders of the boxes use: (left, right, up, down, heavy). They are drawn by
#: render() to the edges of their cell, because the line height of the font would leave a gap between the rows
BOX_LINES = {"─": (1, 1, 0, 0, 0), "━": (1, 1, 0, 0, 1), "│": (0, 0, 1, 1, 0), "┃": (0, 0, 1, 1, 1),
             "╭": (0, 1, 0, 1, 0), "┌": (0, 1, 0, 1, 0), "╮": (1, 0, 0, 1, 0), "┐": (1, 0, 0, 1, 0),
             "╰": (0, 1, 1, 0, 0), "└": (0, 1, 1, 0, 0), "╯": (1, 0, 1, 0, 0), "┘": (1, 0, 1, 0, 0),
             "├": (0, 1, 1, 1, 0), "┤": (1, 0, 1, 1, 0), "┬": (1, 1, 0, 1, 0), "┴": (1, 1, 1, 0, 0),
             "┼": (1, 1, 1, 1, 0), "╴": (1, 0, 0, 0, 0), "╶": (0, 1, 0, 0, 0)}


def render(arguments):
    import pyte
    from PIL import Image, ImageDraw
    with open(arguments.cast, encoding="utf-8") as file:
        cast = json.load(file)
    columns, rows = cast["columns"], cast["rows"]
    glyphs = _Glyphs(arguments.font_size)
    cell_w = round(arguments.font_size * 0.6)
    cell_h = round(arguments.font_size * 1.5)
    pad, bar = 12, 36

    # 1. the screens at each time of change, with the time scaled
    states, clock, last = [], 0.0, 0.0
    for stamp, text in cast["events"]:
        clock += min(max(stamp - last, 0.0), arguments.max_gap) / arguments.speed
        last = stamp
        screen = pyte.Screen(columns, rows)
        pyte.Stream(screen).feed("\r\n".join(text.split("\n")[:rows]))
        states.append((clock, [[(c.data, c.fg, c.bg, c.bold, c.reverse) for c in (screen.buffer[y][x] for x in range(columns))]
                               for y in range(rows)]))
    # an empty terminal (the shell clearing the screen) is not worth a frame
    nonblank = [state for state in states if any(c[0].strip() for cells in state[1] for c in cells)]
    states = nonblank or states
    used = 1
    for _, lines in states:
        for y, cells in enumerate(lines):
            if any(c[0].strip() for c in cells):
                used = max(used, y + 1)
    width, height = columns * cell_w + 2 * pad, used * cell_h + bar + pad

    def draw(lines):
        image = Image.new("RGB", (width, height), THEME["background"])
        pen = ImageDraw.Draw(image)
        pen.rectangle([0, 0, width, bar - 1], fill=THEME["titlebar"])
        for index, color in enumerate(("#ff5f57", "#febc2e", "#28c840")):
            pen.ellipse([16 + 24 * index, 11, 30 + 24 * index, 25], fill=color)
        pen.text((width / 2, bar / 2), arguments.title, fill=THEME["title"], font=glyphs.fonts[0], anchor="mm")
        for y in range(used):
            for x, (char, fg, bg, bold, reverse) in enumerate(lines[y]):
                foreground, background = _color(fg, THEME["foreground"]), _color(bg, None)
                if reverse:
                    foreground, background = background or THEME["background"], foreground
                left, top = pad + x * cell_w, bar + y * cell_h
                if background:
                    pen.rectangle([left, top, left + cell_w - 1, top + cell_h - 1], fill=background)
                if char in BOX_LINES:
                    # lines of the borders are drawn to the edges of the cell, so that the rows have no gap between them
                    left_arm, right_arm, up_arm, down_arm, heavy = BOX_LINES[char]
                    centre_x, centre_y = left + cell_w // 2, top + cell_h // 2
                    half = 1 if heavy else 0
                    if left_arm or right_arm:
                        pen.rectangle([left if left_arm else centre_x - half, centre_y - half,
                                       left + cell_w - 1 if right_arm else centre_x + half, centre_y + half], fill=foreground)
                    if up_arm or down_arm:
                        pen.rectangle([centre_x - half, top if up_arm else centre_y - half,
                                       centre_x + half, top + cell_h - 1 if down_arm else centre_y + half], fill=foreground)
                elif char.strip():
                    pen.text((left, top + cell_h / 2), char, fill=foreground, font=glyphs.font(char, bold), anchor="lm")
        return image

    # 2. frames at the rate, merging those that do not change
    def frames(fps):
        step, out, index, signature = 1.0 / fps, [], 0, None
        end = states[-1][0] if states else 0.0
        t = 0.0
        while t <= end + step / 2:
            while index + 1 < len(states) and states[index + 1][0] <= t:
                index += 1
            lines = states[index][1] if states and states[index][0] <= t else [[(" ", "default", "default", False, False)] * columns] * rows
            key = repr(lines)
            if key == signature and out:
                out[-1][1] += step
            else:
                out.append([draw(lines), step])
                signature = key
            t += step
        if signature != repr(states[-1][1]):
            out.append([draw(states[-1][1]), step])
        out[-1][1] += arguments.hold
        return out

    fps = arguments.fps
    while True:
        result = frames(fps)
        if arguments.last_png:
            result[-1][0].save(arguments.last_png)
        images = [im.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE) for im, _ in result]
        images[0].save(arguments.out, save_all=True, append_images=images[1:], duration=[int(d * 1000) for _, d in result],
                       loop=0, optimize=True, disposal=1)
        if os.path.getsize(arguments.out) <= arguments.max_kb * 1024 or fps <= 2:
            break
        fps = max(2, fps * 0.7)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    rec = sub.add_parser("record")
    rec.add_argument("--size", default="92x34")
    rec.add_argument("--out", required=True)
    rec.add_argument("--cwd", default=".")
    rec.add_argument("--step", action="append", default=[], help="type a command in a shell and wait: `type:TEXT` types TEXT "
                     "and Enter, `wait:REGEX` waits for the screen to match, `key:C-c` sends a key, `sleep:SECONDS`, "
                     "`mark:` forgets what was recorded so far")
    rec.add_argument("--hold-end", type=float, default=1.0, help="with --step, seconds recorded after the last step")
    rec.add_argument("command", nargs=argparse.REMAINDER)
    ren = sub.add_parser("render")
    ren.add_argument("cast")
    ren.add_argument("--out", required=True)
    ren.add_argument("--title", default="")
    ren.add_argument("--speed", type=float, default=1.0)
    ren.add_argument("--max-gap", type=float, default=3600.0)
    ren.add_argument("--fps", type=float, default=6.0)
    ren.add_argument("--font-size", type=int, default=16)
    ren.add_argument("--max-kb", type=int, default=2000)
    ren.add_argument("--hold", type=float, default=2.0)
    ren.add_argument("--last-png", default="", help="also save the last frame as a PNG (to look at it)")
    arguments = parser.parse_args()
    (record if arguments.action == "record" else render)(arguments)


if __name__ == "__main__":
    sys.exit(main())
