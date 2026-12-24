"""Cuts the avatar's poses out of the three picture sheets.

    .venv\\Scripts\\python.exe tools\\make_avatar.py

Reads data/avatar-art/1.jpg, 2.jpg and 3.jpg (16 poses each on a dark grid) and writes data/avatar/<mood>_<n>.png,
which the Windows app shows. Both folders stay on this computer: the art isn't ours to publish.
To use other art, put your own see-through PNGs with the same names in data/avatar.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

DATA = Path(__file__).resolve().parent.parent / "data"
START, CELL, LINE = 12, 250, 25  # where the grid begins, the size of one pose, and between two lines
CANVAS_W, CANVAS_H, HEAD_X, FLOOR = 300, 260, 150, 252
TEXT = (430, 496, 594, 528)  # the name written in the middle of each sheet

# mood: the poses it goes through, as (sheet, row, column)
MOODS = {
    "idle": [(2, 0, 0)],
    "hello": [(2, 0, 1)],
    "listening": [(1, 1, 3)],
    "understanding": [(1, 2, 2)],
    "speaking": [(1, 0, 0), (1, 0, 3), (1, 2, 0), (1, 0, 2), (1, 2, 1), (1, 2, 3), (1, 3, 1), (1, 3, 3), (1, 3, 0)],
    "working": [(3, 0, 3), (3, 3, 1)],
    "done": [(3, 1, 0), (3, 1, 2), (3, 3, 3)],
    "asking": [(2, 1, 2)],
    "offline": [(3, 1, 3)],
    "resting": [(2, 1, 3)],
    # Small things it does by itself while it has nothing to do. Any "idle-..." is picked now and then.
    "idle-stroll": [(3, 0, 1), (3, 0, 0), (3, 0, 2), (3, 0, 0)],
    "idle-run": [(3, 0, 3), (3, 3, 1)],
    "idle-practice": [(3, 1, 0), (3, 1, 1), (2, 2, 2), (3, 1, 2), (2, 3, 0), (3, 3, 3)],
    "idle-sit": [(2, 1, 3)],
    "idle-crouch": [(3, 1, 3)],
    "idle-stretch": [(2, 1, 2), (2, 0, 0)],
    "idle-bow": [(2, 0, 2)],
    "idle-hop": [(2, 1, 1), (2, 0, 0)],
    "idle-read": [(2, 0, 2), (3, 0, 2)],
    "idle-dance": [(2, 1, 1), (3, 0, 1), (2, 1, 2), (3, 0, 2)],
    "idle-pod": [(2, 0, 1), (2, 1, 2)],
    "greeting": [(1, 1, 0), (1, 0, 1)],
    "thanks": [(2, 0, 2), (2, 0, 0)],
    "fighting": [(3, 1, 1), (3, 2, 2), (2, 2, 2), (2, 3, 3), (2, 3, 0), (3, 1, 2), (3, 3, 3)],
    # What it does for you. The pod carries the thing from PROPS with the same name.
    "searching": [(3, 0, 1), (3, 0, 2)],
    "reading": [(2, 0, 2)],
    "mail": [(2, 1, 0), (3, 3, 1)],
    "calendar": [(3, 0, 2), (2, 0, 2)],
    "reminder": [(2, 0, 1), (2, 1, 2)],
    "memory": [(2, 0, 2), (3, 0, 2)],
    "opening": [(2, 1, 1), (3, 0, 3)],
    "files": [(3, 0, 3), (2, 1, 0)],
    "deleting": [(3, 1, 0), (2, 2, 2), (3, 1, 2), (3, 3, 3)],
    "volume": [(2, 1, 2), (2, 0, 1)],
    "music": [(2, 1, 1), (3, 0, 1), (2, 1, 2), (3, 0, 2)],
    "camera": [(3, 1, 3)],
    "looking": [(3, 0, 2), (2, 0, 2)],
    "power": [(2, 1, 3)],
}
SWORD = {"done", "fighting", "deleting", "idle-practice"}  # wide poses, kept whole instead of centred on the head

# Things the pod carries, two pictures each. # outline, w white, g grey, d dark grey, a gold.
INK = {"#": (24, 25, 29), "w": (236, 236, 232), "g": (150, 151, 150), "d": (82, 84, 88), "a": (217, 199, 160)}
PROPS = {
    "searching": ("""
....#####.......
..##wwwww##.....
.#wwagwwwww#....
.#waagwwaaw#....
#wwaaawaaaaw#...
#wwwaawwaaaw#...
#wwwwawwwaww#...
#wwwwwwwwwww#...
.#wwaawwwww#....
.#wwaaawwww#....
..##wwwww###....
....#####.#g#...
...........#gg#.
............#gg#
.............##.
""", """
....#####.......
..##wwwww##.....
.#wwwwwagww#....
.#aawwaagww#....
#aaaawwaaaww#...
#waaawwwaaww#...
#wwawwwwwaww#...
#wwwwwwwwwww#...
.#wwwwaawww#....
.#wwwwaaaww#....
..##wwwww###....
....#####.#g#...
...........#gg#.
............#gg#
.............##.
"""),
    "reading": ("""
................
.######.######..
#wwwwww#wwwwww#.
#wggggw#wggggw#.
#wwwwww#wwwwww#.
#wggggw#wggggw#.
#wwwwww#wwwwww#.
#wgggww#wggggw#.
#wwwwww#wwwwww#.
#wggggw#wgggww#.
#wwwwww#wwwwww#.
#a#####a#####a#.
.##...###...##..
""", """
.......###......
.######www#.....
#wwwwww#wgw##...
#wggggw#wwgww#..
#wwwwww#wgwgw#..
#wggggw#wwgww#..
#wwwwww#wgwgw#..
#wgggww#wwgww#..
#wwwwww#wgwgw#..
#wggggw#wwwww#..
#wwwwww#wwww##..
#a#####a#####a#.
.##...###...##..
"""),
    "mail": ("""
................
################
#gwwwwwwwwwwwwg#
#wgwwwwwwwwwwgw#
#wwgwwwwwwwwgww#
#wwwgwwwwwwgwww#
#wwwwgwaawgwwww#
#wwwgwgaagwgwww#
#wwgwwwaawwwgww#
#wgwwwwwwwwwwgw#
#gwwwwwwwwwwwwg#
################
""", """
.......##.......
.....##ww##.....
...##wwwwww##...
.##wwggggggww##.
#dwwwwwwwwwwwwd#
#wdwwggggggwwdw#
#wwdwwwwwwwwdww#
#wwwdwwaawwdwww#
#wwdwddaaddwdww#
#wdwwwwaawwwwdw#
#dwwwwwwwwwwwwd#
################
"""),
    "calendar": ("""
...#.......#....
.############...
.#aaaaaaaaaa#...
.#aaaaaaaaaa#...
.############...
.#wwwwwwwwww#...
.#wgwgwgwgww#...
.#wwwwwwwwww#...
.#wgwgwgwgww#...
.#wwwwwwwwww#...
.#wgwgwwwwww#...
.#wwwwwwwwww#...
.############...
""", """
...#.......#....
.############...
.#aaaaaaaaaa#...
.#aaaaaaaaaa#...
.############...
.#wwwwwwwwww#...
.#wgwgwgwgww#...
.#wwwwwaaaww#...
.#wgwgwagaww#...
.#wwwwwaaaww#...
.#wgwgwwwwww#...
.#wwwwwwwwww#...
.############...
"""),
    "reminder": ("""
..###.....###...
.#aaa#####aaa#..
#aa##wwwww##aa#.
###wwww#wwww###.
.#wwwww#wwwww#..
.#wwwww#wwwww#..
#wwwwww#wwwwww#.
#wwwwww####www#.
#wwwwwwwwwwwww#.
.#wwwwwwwwwww#..
.#wwwwwwwwwww#..
..##wwwwwww##...
..#g#######g#...
..##.......##...
""", """
.###.....###....
#aaa#####aaa#..g
aa##wwwww##aa#g.
##wwww#wwww###..
.#wwwww#wwwww#.g
.#wwwww#wwwww#..
#wwwwww#wwwwww#.
#wwwwww####www#.
#wwwwwwwwwwwww#.
.#wwwwwwwwwww#..
.#wwwwwwwwwww#..
..##wwwwwww##...
...#g#######g#..
...##.......##..
"""),
    "memory": ("""
...##########...
..#dddddddddd#..
.a#dwwwwwwwwd#..
..#dwggggggwd#..
.a#dwwwwwwwwd#..
..#dwggggwwwd#..
.a#dwwwwwwwwd#..
..#dwwwwwwwwd#..
.a#dwwwwwwwwd#..
..#dwwwwwwwwd#..
..#dddddddddd#..
...##########...
""", """
...##########...
..#dddddddddd#..
.a#dwwwwwwwwd#..
..#dwggggggwd#..
.a#dwwwwwwwwd#..
..#dwggggwwwd#..
.a#dwwwwwwwaa#..
..#dwgggwwaa#a#.
.a#dwwwwwaa#aa#.
..#dwwwwwd#aa#..
..#ddddddd##d#..
...##########...
"""),
    "opening": ("""
................
..############..
.#dddddddddwad#.
.##############.
.#gggggggggggg#.
.#gggggggggggg#.
.#gggggggggggg#.
.#gggggggggggg#.
.#gggggggggggg#.
.#gggggggggggg#.
..############..
""", """
################
#dddddddddddwad#
################
#wwwwwwwwwwwwww#
#waaawgggggggww#
#waaawwwwwwwwww#
#waaawgggggwwww#
#wwwwwwwwwwwwww#
#wggggggggggwww#
#wwwwwwwwwwwwww#
################
"""),
    "files": ("""
.######.........
#aaaaaa#######..
#aaaaaaaaaaaaa#.
#aaaaaaaaaaaaa#.
#a############..
#awwwwwwwwwwww#.
#awwwwwwwwwwww#.
#awwwwwwwwwwww#.
#awwwwwwwwwwww#.
#wwwwwwwwwwwww#.
#wwwwwwwwwwwww#.
.#############..
""", """
...########.....
.###wwwwww##....
#aa#wggggw###...
#aa#wwwwww#aa#..
#a#############.
#a#wwwwwwwwwwww#
#a#wwwwwwwwwwww#
##wwwwwwwwwwww#.
##wwwwwwwwwwww#.
#wwwwwwwwwwww#..
#wwwwwwwwwwww#..
.############...
"""),
    "deleting": ("""
.....####.......
.############...
#gggggggggggg#..
.############...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wwwwwwwww#...
...#########....
""", """
..........####..
.....#####ggg#..
.####gggggg###..
#gggg######.....
.####.#aa#......
..#######a###...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wgwwgwwgw#...
..#wwwwwwwww#...
...#########....
"""),
    "volume": ("""
.......##.......
......#w#.......
.....#ww#...a...
.#####ww#....a..
.#gggwww#....a..
.#gggwww#....a..
.#gggwww#....a..
.#####ww#....a..
.....#ww#...a...
......#w#.......
.......##.......
""", """
.......##....a..
......#w#.....a.
.....#ww#..a...a
.#####ww#...a..a
.#gggwww#...a..a
.#gggwww#...a..a
.#gggwww#...a..a
.#####ww#...a..a
.....#ww#..a...a
......#w#.....a.
.......##....a..
"""),
    "music": ("""
......########..
......#aaaaaa#..
......#aaaaaa#..
......#a####a#..
......#a#..#a#..
......#a#..#a#..
......#a#..#a#..
...####a#..#a#..
..#aaaaa####a#..
..#aaaa#aaaaa#..
...####.#aaaa#..
.........####...
""", """
.....########...
.....#aaaaaa#...
.....#aaaaaa#...
.....#a####a#...
.....#a#..#a#...
.....#a#..#a#...
.....#a####a#...
..####a#aaaa#...
.#aaaaa#aaaa#...
.#aaaa#.####....
..####..........
"""),
    "camera": ("""
................
.....#####......
..####ggg#####..
.#ddddddddddwd#.
.#ddd#####dddd#.
.#dd#ggggg#ddd#.
.#d#ggwgggg#dd#.
.#d#gwggggg#dd#.
.#d#ggggggg#dd#.
.#dd#ggggg#ddd#.
.#ddd#####dddd#.
..############..
""", """
a......a......a.
.a...#####...a..
..####www#####..
a#ddddddddddwd#a
.#ddd#####dddd#.
.#dd#wwwww#ddd#.
a#d#wwwwwww#dd#a
.#d#wwwwwww#dd#.
.#d#wwwwwww#dd#.
.#dd#wwwww#ddd#.
.#ddd#####dddd#.
..############..
"""),
    "looking": ("""
################
#dddddddddddddd#
#daaaaaaaaaaaad#
#dwwwwddddddddd#
#dddddddddddddd#
#dgggggggdddddd#
#dggggddddddddd#
#dgggggggggdddd#
#dddddddddddddd#
################
......#gg#......
....########....
""", """
################
#dddddddddddddd#
#dddddddddddddd#
#dwwwwddddddddd#
#dddddddddddddd#
#dgggggggdddddd#
#dggggddddddddd#
#daaaaaaaaaaaad#
#dddddddddddddd#
################
......#gg#......
....########....
"""),
    "power": ("""
.....#####......
...##aaa##......
..#aaaa#........
.#aaaa#.........
.#aaa#..........
#aaaa#..........
#aaaa#..........
#aaaaa#.......#.
.#aaaa##....##a#
.#aaaaaa####aa#.
..#aaaaaaaaaa#..
...##aaaaaa##...
.....######.....
""", """
.....#####......
...##aaa##..www.
..#aaaa#......w.
.#aaaa#......w..
.#aaa#......www.
#aaaa#..ww......
#aaaa#...w......
#aaaaa#.ww....#.
.#aaaa##....##a#
.#aaaaaa####aa#.
..#aaaaaaaaaa#..
...##aaaaaa##...
.....######.....
"""),
}

PROPS["idle-read"], PROPS["idle-dance"] = PROPS["reading"], PROPS["music"]


def prop(drawing: str) -> Image.Image:
    """A thing hanging under the pod, drawn above as text."""
    rows = drawing.strip("\n").split("\n")
    small = Image.new("RGBA", (16, len(rows)))
    for y, row in enumerate(rows):
        for x, letter in enumerate(row):
            if letter != ".":
                small.putpixel((x, y), (*INK[letter], 255))
    canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H))
    canvas.paste(small.resize((48, len(rows) * 3), Image.Resampling.NEAREST), (221, 125))
    return canvas


def parts(mask: np.ndarray) -> list[np.ndarray]:
    """The connected pieces of a mask, largest first."""
    seen = np.zeros_like(mask)
    height, width = mask.shape
    out = []
    for y, x in zip(*np.nonzero(mask)):
        if seen[y, x]:
            continue
        piece = np.zeros_like(mask)
        seen[y, x] = piece[y, x] = True
        todo = deque([(y, x)])
        while todo:
            cy, cx = todo.popleft()
            for ny in range(max(cy - 1, 0), min(cy + 2, height)):
                for nx in range(max(cx - 1, 0), min(cx + 2, width)):
                    if mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = piece[ny, nx] = True
                        todo.append((ny, nx))
        out.append(piece)
    return sorted(out, key=lambda p: -p.sum())


def grow(mask: np.ndarray, size: int) -> np.ndarray:
    half = size // 2  # the filter leaves the outermost pixels as they are, so give it a border
    wide = Image.fromarray(np.pad(mask, half, mode="edge")).convert("L").filter(ImageFilter.MaxFilter(size))
    return np.asarray(wide)[half:-half, half:-half] > 0


def shrink(mask: np.ndarray, size: int) -> np.ndarray:
    return ~grow(~mask, size)


def tidy_hair(body: np.ndarray, light: np.ndarray, bust: bool) -> np.ndarray:
    """Removes dark leftovers of the grid that stick out around the white hair."""
    bright = body & (light > 150)
    lumps = parts(grow(shrink(bright, 9), 9) & bright)
    if not lumps:
        return body
    hair = min(lumps[:3], key=lambda p: np.nonzero(p)[0].min() if p.sum() > 250 else 999)
    ys = np.nonzero(hair)[0]
    top, bottom = ys.min(), ys.max()
    near = grow(hair, 31 if bust else 17)
    out = body.copy()
    out[:top - 1] &= ~near[:top - 1]
    for y in range(top - 1, top + round((bottom - top) * 0.6)):  # below this the ribbon begins
        xs = np.nonzero(hair[max(y, top)])[0]
        keep = np.zeros(body.shape[1], bool)
        keep[max(xs.min() - 1, 0):xs.max() + 2] = True
        out[y] &= keep | ~near[y] | (light[y] > 150)
    # Lower down, only what is as thin as a line.
    thin = out & ~grow(shrink(out, 5), 5) & (light < 130) & near
    return out & ~thin


def cell_side(shape: tuple[int, int]) -> np.ndarray:
    """The right part of a square, where the pod floats higher than the head."""
    return np.arange(shape[1])[None, :] > 150


def cut(sheet: np.ndarray, row: int, column: int, bust: bool, centred: bool) -> tuple[Image.Image, Image.Image | None]:
    """One pose on a see-through canvas, and what floats beside it (the pod)."""
    top, left = START + row * CELL, START + column * CELL
    cell = sheet[top + 2:top + CELL - 2, left + 2:left + CELL - 2].astype(int)
    light = cell.max(2)
    # A line of the grid every 25 pixels, as bright along its whole length. A point on one belongs to the figure if
    # both sides do, or if one side does and it doesn't have the brightness of the line.
    whole = sheet.max(2)
    mask = light > 26
    for view, seen, usual, begin in ((mask, light, np.percentile(whole, 35, axis=0), left + 2),
                                     (mask.T, light.T, np.percentile(whole, 35, axis=1), top + 2)):
        clean = view.copy()
        for line in range(LINE - 2, view.shape[1] - 2, LINE):
            strong = usual[begin + line - 1:begin + line + 2].max() > 60  # these get brighter near the crosses
            before, after = clean[:, line - 3], clean[:, line + 3]
            for x in range(line - 2, line + 3):
                differs = np.abs(seen[:, x] - usual[begin + x]) > (45 if strong else 14)
                view[:, x] &= (before & after) | ((before | after) & differs)
    x0, y0, x1, y1 = TEXT
    ys, xs = np.mgrid[top + 2:top + CELL - 2, left + 2:left + CELL - 2]
    mask &= ~((ys >= y0) & (ys < y1) & (xs >= x0) & (xs < x1))
    mask = shrink(grow(mask, 5), 5)
    solid = grow(shrink(mask, 15), 15)[:, :150]
    if not centred:  # nothing is above the head, except stubs of the lines
        mask[:np.nonzero(solid)[0].min()] &= cell_side(mask.shape)
    if bust:  # and thin stubs beside the figure
        thick = grow(shrink(mask, 7), 7)
        for line in range(LINE - 2, mask.shape[0], LINE):
            mask[line - 3:line + 4] &= thick[line - 3:line + 4]
            mask[:, line - 3:line + 4] &= thick[:, line - 3:line + 4]
    mask = grow(shrink(mask, 3), 3) | (mask & (light > 120))  # drops leftovers of the lines, keeps thin blades
    for _ in range(4):  # peel off the dark glow around bright parts
        edge = mask & grow(~mask, 3)
        mask = mask & ~(edge & (light < 40))
    pieces = [p for p in parts(mask) if p.sum() > 150]
    body = pieces[0]
    pod = next((p for p in pieces[1:] if p.sum() > 700 and np.nonzero(p)[0].mean() < 110), None)
    for p in pieces[1:]:
        if p is not pod and (grow(body, 9) & p).any():
            body = body | p

    def picture(piece: np.ndarray) -> np.ndarray:
        # Dark lines inside the figure belong to it; real gaps, such as between arm and body, don't.
        for hole in parts(~piece):
            edge = hole[0].any() or hole[-1].any() or hole[:, 0].any() or hole[:, -1].any()
            if not edge and (hole.sum() < 90 or light[hole].mean() > 26):
                piece = piece | hole
        alpha = np.asarray(Image.fromarray((piece * 255).astype("uint8")).filter(ImageFilter.GaussianBlur(0.6)))
        rgb = np.clip(cell * 1.12 + 6, 0, 255).astype("uint8")  # a little lighter, to stand out on dark wallpapers
        return np.dstack([rgb, alpha])

    body = tidy_hair(body, light, bust)
    body = parts(body)[0] if not centred else body
    figure = picture(body)
    hair = body & (light > 190)
    ys, xs = np.nonzero(hair)
    head = xs[ys < ys.min() + 35].mean()
    floor = np.nonzero(body)[0].max()
    if bust:  # the sheet cuts the figure off here, so let it fade out
        floor = min(floor, CELL - 20)
        fade = np.clip((floor - np.arange(figure.shape[0])) / 26, 0, 1)
        figure[..., 3] = (figure[..., 3] * fade[:, None]).astype("uint8")
    if centred:  # wide poses: keep the whole square in view
        head = CELL / 2
    at = (round(HEAD_X - head), FLOOR - floor)

    def place(pixels: np.ndarray) -> Image.Image:
        canvas = Image.new("RGBA", (CANVAS_W, CANVAS_H))
        canvas.paste(Image.fromarray(pixels, "RGBA"), at)
        return canvas

    return place(figure), place(picture(pod)) if pod is not None else None


def main() -> None:
    sheets = {n: np.asarray(Image.open(DATA / "avatar-art" / f"{n}.jpg").convert("RGB")) for n in (1, 2, 3)}
    out = DATA / "avatar"
    out.mkdir(exist_ok=True)
    jobs = [(mood, i, *pose) for mood, poses in MOODS.items() for i, pose in enumerate(poses)]
    with ProcessPoolExecutor(4) as workers:
        waiting = [workers.submit(cut, sheets[sheet], row, column, sheet == 1, mood in SWORD)
                   for mood, _, sheet, row, column in jobs]
        for (mood, i, *_), job in zip(jobs, waiting):
            figure, pod = job.result()
            figure.save(out / f"{mood}_{i}.png")
            if pod and mood == "idle":
                pod.save(out / "pod_0.png")
    for mood, drawings in PROPS.items():
        for i, drawing in enumerate(drawings):
            prop(drawing).save(out / f"prop_{mood}_{i}.png")
    print(f"{len(jobs)} poses written to {out}")


if __name__ == "__main__":
    main()
