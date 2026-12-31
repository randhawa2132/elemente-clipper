"""The display of a game (clipper/display.py), with a drawn game: textured walls that rush by, panels that stay."""
from __future__ import annotations

import subprocess

import numpy as np
import pytest

from clipper import cutter, display, gameplay

cv2 = pytest.importorskip("cv2")
W, H = 960, 540


def panel(img, x, y, w, h, text, left=False):
    cv2.rectangle(img, (x, y), (x + w, y + h), (30, 40, 60), -1)
    cv2.rectangle(img, (x, y), (x + w, y + h), (245, 245, 245), 2)
    cv2.putText(img, text, (x + 8, y + h - 9), cv2.FONT_HERSHEY_DUPLEX, 0.6, (255, 255, 255), 2)


def houses(rng):
    """A street that rushes by: soft colours with edges, like a real game."""
    return cv2.GaussianBlur(cv2.resize(rng.integers(60, 190, (36, 90, 3), np.uint8), (W * 4, H * 3), interpolation=cv2.INTER_NEAREST), (0, 0), 2)


def game(coins=lambda i: str(i), bar=lambda i: 40 <= i < 90, n=120, extra=False):
    rng = np.random.default_rng(1)
    wall = houses(rng)
    out = []
    for i in range(n):
        x = i * 37 % (3 * W)
        y = i * 23 % (2 * H)
        f = wall[y:y + H, x:x + W].copy()
        panel(f, 800, 14, 140, 34, f"{i * 1997 + 1204567:07d}")
        panel(f, 860, 60, 80, 34, coins(i))
        panel(f, 14, 14, 44, 44, "II")                      # the pause button
        if bar(i):
            panel(f, 14, 470, 150, 34, "|" * (12 - i // 12))
        if extra:
            panel(f, 420, 480, 120, 34, "x2")                # in the middle: is shown anyway
        out.append(f)
    return np.stack(out)


def boxes(ps):
    return [tuple(round(v * s) for v, s in zip(p["box"], (W, H, W, H))) for p in ps]


def test_finds_the_panels_and_not_the_button():
    found = boxes(display.find(game()))
    assert len(found) == 3
    for (x, y, w, h), (a, b, c, d) in zip(found, ((800, 14, 140, 34), (860, 60, 80, 34), (14, 470, 150, 34))):
        assert max(abs(x - a), abs(y - b), abs(w - c), abs(h - d)) <= 5


def test_nothing_is_found_without_a_display():
    rng = np.random.default_rng(2)
    wall = houses(rng)
    assert display.find(np.stack([wall[i * 23 % (2 * H):, i * 37 % (3 * W):][:H, :W] for i in range(80)])) == []
    assert display.find(game()[:10]) == []


def test_a_bar_is_shown_only_while_it_is_there():
    g = game()
    score, coins, bar = display.find(g)
    assert display.there(g, score) == [[0.0, 9999.0]]
    (a, b), = display.there(g, bar)
    assert 10.0 <= a <= 10.25 and 22.0 <= b <= 22.25        # never past its last picture
    assert display.there(game(bar=lambda i: False), bar) == []


@pytest.mark.parametrize("coins,no", [(lambda i: "0", True), (lambda i: "7", True), (lambda i: str(i), False)])
def test_no_coins_is_proven_by_the_counter(coins, no):
    g = game(coins)
    assert display.no_coins(g, display.find(g)) is no


def test_placed_inside_clear_of_the_middle_and_of_the_caption(tmp_path):
    ps = display.find(game(extra=True))
    kept = ((1920 - 1012) // 2, 0, 1012, 1080)
    laid = display.place(ps, (1920, 1080), kept, (1080, 1152), tmp_path)
    assert len(laid) == 3                                   # x2 is inside already
    for p in laid:
        (x, y), (w, h) = p["at"], p["size"]
        assert y >= 96 + 40 and y + h < 0.45 * 1152 and (x + w < 0.36 * 1080 or x > 0.64 * 1080) and 0 <= x and x + w <= 1080
        assert cv2.imread(p["mask"], 0).shape == (h, w)
    many = [{**ps[0], "box": [0.8, 0.02 + 0.1 * i, 0.15, 0.06]} for i in range(5)]
    assert display.place(many, (1920, 1080), kept, (1080, 1152), tmp_path) == []      # would hide the game


def test_window_of_a_portrait_video():
    bar = {"box": [0.1, 0.9, 0.5, 0.06]}
    assert display.window([0.45, 0.85], [bar], (1080, 1920), 0.6) >= 0.36           # player and bars
    t = display.window([0.1, 0.6], [bar], (1080, 1920), 0.6)
    assert t <= 0.1                                         # the player goes before the bars
    assert abs(display.window(None, [], (1080, 1920), 0.6) - 0.2) < 0.03


@pytest.mark.parametrize("sound", [True, False])
def test_a_real_piece_carries_the_panels(cfg, tmp_path, monkeypatch, sound):
    """Through ffmpeg: the score is in the piece, the wall around it has no trace of the box, and the bar goes when it ends."""
    from types import SimpleNamespace
    from test_gameplay import ff
    monkeypatch.setattr(cutter, "PIECE_SECONDS", 6)
    g = game(bar=lambda i: i < 12, n=60)
    raw = tmp_path / "g.raw"
    raw.write_bytes(g.tobytes())
    ff("-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", 4, "-i", raw, *(["-f", "lavfi", "-i", "sine=300:d=15"] if sound else []), "-vf", "scale=1920:1080,fps=30", "-pix_fmt", "yuv420p", "-preset", "ultrafast", tmp_path / "s.mp4")
    ps = gameplay._panels(tmp_path / "s.mp4", (1920, 1080), range(2), tmp_path)
    assert len(ps) >= 2
    kept = ((1920 - 1012) // 2, 0, 1012, 1080)
    pics = display.frames(cutter.FFMPEG(), tmp_path / "s.mp4", 0, 6, (1920, 1080))
    laid = [{**p, "when": w} for p in display.place(ps, (1920, 1080), kept, (1080, 1152), tmp_path) if (w := display.there(pics, p["panel"]))]
    out = tmp_path / "p.mp4"
    assert gameplay._cut(cfg, SimpleNamespace(check=lambda: None), tmp_path / "s.mp4", 0, 1152, sound, out, laid)
    assert gameplay._cut(cfg, SimpleNamespace(check=lambda: None), tmp_path / "s.mp4", 0, 1152, sound, tmp_path / "bare.mp4")

    def picture(f, t):
        px = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(f), "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        return np.frombuffer(px, np.uint8).reshape(1152, 1080).astype(int)
    differ = np.abs(picture(out, 1.5) - picture(tmp_path / "bare.mp4", 1.5)) > 40
    free = np.ones_like(differ)
    for p in laid:
        (x, y), (w, h) = p["at"], p["size"]
        assert differ[y:y + h, x:x + w].mean() > 0.2
        free[max(0, y - 3):y + h + 3, max(0, x - 3):x + w + 3] = False
    assert differ[free].mean() < 0.01                       # nothing around the panels changed
