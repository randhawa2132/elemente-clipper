"""The display of a game (score, coins, timer, power bars) in a gameplay video. A clip shows only a part of the picture; what the
display says is lost with the rest, so its panels are laid into the part that is shown.

find() needs no AI: a panel stays where it is while the game moves, so its edges are at the same place in many pictures. Only panels
with a closed outline are used, cut out along that outline, and each one only while it is really there."""
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from . import platform_utils as pu

log = logging.getLogger("clipper.display")

EDGE = 60               # strength of an edge (Sobel) that counts
SIZE = 960              # longer side of the pictures that are looked at
RATE = 4                # pictures a second
OFTEN = 0.10            # a panel is there in at least this share of the pictures. A power bar comes and goes
SIDE = 0.30             # of the width of the clip: a panel on the left and one on the right leave the middle to the player
TOP = 150               # px from the upper edge of a piece: below the caption on the border, also when clips are 50/50
STILL = 0.005           # changes() below this: a counter that stood still
GAP = 20                # px to the side of the clip


def frames(ffmpeg: str, src: Path, start: float, dur: float, size: tuple):
    """RATE small colour pictures a second as one array."""
    import numpy as np
    w, h = (round(x * SIZE / max(size) / 2) * 2 for x in size)
    r = pu.run_ffmpeg(pu.low_priority_cmd([ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src), "-an",
                                           "-vf", f"fps={RATE},scale={w}:{h}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]),
                      "gameplay display", stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=300, **pu.popen_kwargs())
    return np.frombuffer(r.stdout[:len(r.stdout) // (w * h * 3) * (w * h * 3)], np.uint8).reshape(-1, h, w, 3)


def _edges(frame):
    """Per pixel the direction of its edge, 1 to 8, or 0."""
    import cv2
    import numpy as np
    g = cv2.cvtColor(frame, cv2.COLOR_RGB2GRAY)
    x, y = cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)
    return np.where(np.hypot(x, y) > EDGE, ((np.arctan2(y, x) + np.pi) / (2 * np.pi) * 8).astype(np.int8) % 8 + 1, 0).astype(np.uint8)


def find(pictures) -> list[dict]:
    """The panels in pictures spread over a video: {"box": [x, y, w, h] in parts of the picture, "mask", "ways", "usual"}, from top to bottom."""
    import cv2
    import numpy as np
    if len(pictures) < 20:
        return []
    h, w = pictures.shape[1:3]
    count = np.zeros((9, h, w), np.uint16)
    rows, cols = np.indices((h, w))
    for f in pictures:
        e = _edges(f)
        count[e, rows, cols] += 1
    count = count[1:] + np.roll(count[1:], 1, 0)            # an edge between two directions falls into both
    share, way = count.max(0) / len(pictures), count.argmax(0)
    # the game itself also leaves traces, stronger in a short video or in a slow one
    line = (share > max(OFTEN, 3 * float(np.median(share)))).astype(np.uint8)
    line[:, :5] = line[:, -5:] = line[:5] = line[-5:] = 0       # some videos have a thin border
    n, label, stats, _ = cv2.connectedComponentsWithStats(line)
    found = []
    for i in range(1, n):
        x, y, bw, bh, _ = map(int, stats[i])
        if not (0.02 * w < bw < 0.5 * w and 0.02 * h < bh < 0.3 * h):
            continue
        shape = np.pad((label[y:y + bh, x:x + bw] == i).astype(np.uint8), 2)
        # a panel that goes on outside the video is closed by the edge of the video
        ys, xs = np.nonzero(shape)
        for off, at in ((x <= 6, 2), (x + bw >= w - 6, bw + 1)):
            if off:
                shape[ys.min():ys.max() + 1, at] = 1
        shape = cv2.morphologyEx(shape, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
        outside = cv2.floodFill((shape > 0).astype(np.uint8), None, (0, 0), 2)[1] == 2
        full = cv2.morphologyEx((~outside).astype(np.uint8), cv2.MORPH_OPEN, np.ones((max(5, bh // 3),) * 2, np.uint8))[2:-2, 2:-2]
        ys, xs = np.nonzero(full)
        if not len(ys) or full.mean() < 0.75:               # not closed, or no panel: a trace of the game
            continue
        a, b, c, d = xs.min(), ys.min(), xs.max() + 1, ys.max() + 1
        found.append({"px": (int(x + a), int(y + b), int(c - a), int(d - b)), "mask": full[b:d, a:c]})
    inside = lambda p, q: p is not q and q[0] <= p[0] and q[1] <= p[1] and p[0] + p[2] <= q[0] + q[2] and p[1] + p[3] <= q[1] + q[3]      # noqa: E731
    found = [p for p in found if not any(inside(p["px"], q["px"]) for q in found)]       # the digits of a panel are closed shapes too
    found.sort(key=lambda p: (p["px"][1], p["px"][0]))
    # as high as wide: a button or a badge. What sits right beside a button belongs to it
    buttons = [p["px"] for p in found if p["px"][2] < 1.2 * p["px"][3]]
    beside = lambda p, q: abs(p[1] + p[3] / 2 - q[1] - q[3] / 2) < q[3] / 2 and -4 < max(p[0] - q[0] - q[2], q[0] - p[0] - p[2]) < 0.02 * w      # noqa: E731
    out = []
    for p in found:
        x, y, bw, bh = p["px"]
        if p["px"] in buttons or any(beside(p["px"], q) for q in buttons):
            continue
        s, d = share[y:y + bh, x:x + bw], way[y:y + bh, x:x + bw]
        s = np.where(cv2.erode(cv2.copyMakeBorder(p["mask"], 1, 1, 1, 1, cv2.BORDER_CONSTANT), np.ones((7, 7), np.uint8))[1:-1, 1:-1], 0, s)      # the outline only: what the panel says changes
        panel = {"box": [x / w, y / h, bw / w, bh / h], "mask": p["mask"], "ways": np.where(s > 0.7 * np.percentile(s[s > OFTEN], 80), d + 1, 0)}
        panel["usual"] = max(0.2, float(np.percentile(_alike(pictures, panel), 90)))
        if x + bw / 2 < w / 2 and y < h / 2 and changes(pictures, panel) < STILL:
            continue                                        # the pause button with a list of tasks beside it
        out.append(panel)
    return out


def _alike(pictures, panel: dict) -> list[float]:
    """Per picture: how much of the panel's outline is seen in its place."""
    h, w = pictures.shape[1:3]
    x, y = round(panel["box"][0] * w), round(panel["box"][1] * h)
    ways = panel["ways"]
    bh, bw = ways.shape
    out = []
    for f in pictures:
        e = _edges(f[y:y + bh, x:x + bw]).astype(int)
        turn = (ways - e) % 4                               # a panel is darker or lighter than what is behind it
        out.append(float(((e > 0) & (turn < 2))[ways > 0].mean()))
    return out


def there(pictures, panel: dict) -> list[list[float]]:
    """From when to when the panel is in these pictures of one piece, in seconds."""
    spans: list[list[int]] = []
    for i, share in enumerate(_alike(pictures, panel)):
        if share < 0.5 * panel["usual"]:
            continue
        if spans and i - spans[-1][1] <= RATE:              # hidden by a flash for less than a second
            spans[-1][1] = i
        else:
            spans.append([i, i])
    last = len(pictures) - 1
    return [[a / RATE, 9999.0 if b == last else b / RATE] for a, b in spans if b - a >= RATE - 1]


def changes(pictures, panel: dict) -> float:
    """How much of what the panel says is different at the end of these pictures: about 0 when a counter stood still."""
    import numpy as np
    h, w = pictures.shape[1:3]
    x, y, bw, bh = (round(v * s) for v, s in zip(panel["box"], (w, h, w, h)))
    seen = [f[y:y + bh, x:x + bw] for f, a in zip(pictures, _alike(pictures, panel)) if a >= 0.5 * panel["usual"]]
    if len(seen) < 3 * RATE:
        return 1.0                                          # too short to say so
    n = max(RATE, len(seen) // 5)                           # flashes come and go, a new number stays
    a, b = (np.median(np.stack([f.min(2) for f in part]), 0) for part in (seen[:n], seen[-n:]))       # numbers are white: high in all three colours
    return float((np.abs(a - b) > 60).mean())


def no_coins(pictures, panels: list[dict]) -> bool:
    """The counter below the score stands still while the score goes up: whoever plays collects nothing."""
    upper = [(p["box"], changes(pictures, p)) for p in panels if p["box"][1] < 0.5]
    return any(c > 4 * STILL and d < STILL and q[1] > b[1] + b[3] / 2 for b, c in upper for q, d in upper)


def place(panels: list[dict], size: tuple, kept: tuple, out: tuple, folder: Path, top: float = TOP) -> list[dict]:
    """Where the panels outside the shown part go: score and the like to the upper corner on their own side, bars from below to the
    upper left, because the title of a Short covers the lower part. kept = x, y, w, h of the shown part, out = its size in the piece.
    A panel that the edge of the shown part cuts through is shown whole there. A side with too many of them is left out."""
    import cv2
    W, H = size
    zoom = out[0] / kept[2]
    side: dict[str, list] = {"left": [], "right": []}
    for p in panels:
        x, y, w, h = (v * s for v, s in zip(p["box"], (W, H, W, H)))
        over = lambda a, b, c, d: max(0.0, min(a + b, c + d) - max(a, c)) / b      # noqa: E731
        shown = over(x, w, kept[0], kept[2]) * over(y, h, kept[1], kept[3])
        if shown > 0.98:
            continue                                        # is there already
        side["left" if y > H / 2 or x + w / 2 < W / 2 else "right"].append((p, x, y, w, h))
    made = []
    for name, ps in side.items():
        if not ps:
            continue
        x0, y0 = min(p[1] for p in ps), min(p[2] for p in ps)
        x1, y1 = max(p[1] + p[3] for p in ps), max(p[2] + p[4] for p in ps)
        if name == "left" and (upper := [p for p in ps if p[2] < H / 2]) and len(upper) < len(ps):
            ps = [p for p in ps if p[2] >= H / 2]           # bars are more interesting than what stands above them
            x0, y0, x1, y1 = min(p[1] for p in ps), min(p[2] for p in ps), max(p[1] + p[3] for p in ps), max(p[2] + p[4] for p in ps)
        z = min(zoom, SIDE * out[0] / (x1 - x0))
        if len(ps) > 4 or (y1 - y0) * z > 0.3 * out[1] or z < 0.5 * zoom:
            log.info("the display on the %s is left out: %d panels, %.0f x %.0f", name, len(ps), x1 - x0, y1 - y0)
            continue
        for p, x, y, w, h in ps:
            w2, h2 = round(w * z / 2) * 2, round(h * z / 2) * 2
            f = folder / f"panel{len(made)}.png"
            mask = cv2.resize(p["mask"] * 255, (w2, h2), interpolation=cv2.INTER_LINEAR)
            mask = cv2.GaussianBlur(cv2.erode(cv2.copyMakeBorder(mask, 1, 1, 1, 1, cv2.BORDER_CONSTANT), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))), (3, 3), 0)[1:-1, 1:-1]
            cv2.imwrite(str(f), mask)
            made.append({"panel": p, "crop": [round(x), round(y), round(w), round(h)], "size": [w2, h2], "mask": str(f),
                         "at": [round(GAP + (x - x0) * z if name == "left" else out[0] - GAP - (x1 - x) * z), round(top + (y - y0) * z)]})
    return made


def graph(base: str, laid: list[dict], fps: int, first: int = 1) -> str:
    """The filter for one piece: `base` shapes the picture, `laid` are place()'s panels with "when", their masks are the inputs from `first` on."""
    parts = [f"[0:v]fps={fps}:start_time=0,split={len(laid) + 1}[b]" + "".join(f"[s{i}]" for i in range(len(laid))), f"[b]{base}[p0]"]
    for i, p in enumerate(laid):
        x, y, w, h = p["crop"]
        when = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in p["when"])
        parts += [f"[s{i}]crop={w}:{h}:{x}:{y}:exact=1,scale={p['size'][0]}:{p['size'][1]},format=yuv420p[c{i}]", f"[{first + i}:v]format=gray[m{i}]", f"[c{i}][m{i}]alphamerge[a{i}]",
                  f"[p{i}][a{i}]overlay={p['at'][0]}:{p['at'][1]}:enable='{when}'[p{i + 1}]"]
    return ";".join(parts) + f";[p{len(laid)}]null[v]"


def window(player, panels: list[dict], size: tuple, part: float) -> float:
    """The upper edge, 0 to 1 - part, of the piece of a portrait video that shows the player and as much of the display as possible.
    player = [top, bottom] in parts of the height; None = in the middle."""
    a, b = player or (0.35, 0.65)
    inside = lambda t, x, y: max(0.0, min(t + part, y) - max(t, x)) / max(y - x, 0.01)      # noqa: E731
    return min((i / 50 for i in range(int((1 - part) * 50) + 1)),
               key=lambda t: (-round(inside(t, a, b), 2), -sum(inside(t, p["box"][1], p["box"][1] + p["box"][3]) > 0.99 for p in panels), abs(t + part / 2 - (a + b) / 2)))
