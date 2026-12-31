"""Findings of the last review before the launch, one test each."""
from __future__ import annotations

import json
import shutil
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from clipper import accounts, ai, audience, clean, growth, janitor, message, notify, posting, series, setups, storage
from clipper.store import Store
from test_imports import imported
from test_pace import World
from test_storage import DATA, T0, add, run, stick, store        # noqa: F401  (fixtures)


def test_the_winner_of_a_comparison_outlives_its_numbers(cfg, store, monkeypatch):
    sides = {"full": {"n": 15, "views": 900, "big": 9, "likes": 3, "watched": None}, "split": {"n": 15, "views": 100, "big": 0, "likes": 3, "watched": None}}
    few = {k: {**v, "n": 3} for k, v in sides.items()}
    assert growth.settled(store, "layout", few) == "" and growth.settled(store, "layout", sides) == "full" and growth.settled(store, "layout", few) == "full"
    assert growth.layouts(store)["winner"] == "full", "no numbers are left in this store"
    even = {k: {**v, "views": 500, "big": 5} for k, v in sides.items()}
    assert growth.settled(store, "layout", even) == "" and growth.layouts(store)["winner"] == "", "with enough new numbers it can change"
    growth.settled(store, "card", {"without": sides["full"], "with": sides["split"]})
    assert message.results(store)["winner"] == "without"


def test_a_drive_that_deletes_late_leaves_no_lost_clip(cfg, store, stick, monkeypatch):      # noqa: F811
    add(cfg, store)
    run(cfg, store, 0, 700, 9000)
    saved = stick.saved / "c1.mp4"
    assert saved.is_file() and not storage.server_file(cfg, "c1")
    go, real = threading.Event(), storage.os.unlink
    monkeypatch.setattr(storage, "WAIT_S", 0.1)
    monkeypatch.setattr(storage.os, "unlink", lambda *a, **k: (go.wait(20), real(*a, **k))[1])
    assert janitor.delete_video(cfg, store, "c1") >= len(DATA) and store.get("c1")["path"] == ""
    go.set()
    for _ in range(100):
        if not saved.exists():
            break
        time.sleep(0.05)
    assert not saved.exists() and store.get("c1")["path"] == ""


def test_one_damaged_file_does_not_cost_the_copy_of_the_clip_list(cfg, store, monkeypatch):      # noqa: F811
    said = []
    monkeypatch.setattr(notify, "send", lambda c, ev, title, *a, **k: said.append(title))
    data = Path(cfg.data_dir)
    (data / "names.json").write_text('{"a": 1,}')
    (data / "settings.json").write_text("{}")
    janitor.Janitor(cfg, store, threading.Event()).backup()
    made = next((data / "backups").glob("????-??-??"))
    assert {"clips.sqlite", "settings.json", "names.json.damaged"} <= {f.name for f in made.iterdir()}
    assert len(said) == 1 and "names.json" in janitor.backup_trouble(cfg)["why"]


def test_without_a_drive_the_oldest_videos_make_room(cfg, store, monkeypatch):      # noqa: F811
    old, new = add(cfg, store, "old", created_wall=T0 - 9e5), add(cfg, store, "new", created_wall=T0 - 1e5)
    free = lambda: 20e9 if not old.exists() else janitor.ROOM - 1        # noqa: E731
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=free(), total=1e12, used=0))
    run(cfg, store, 0, 700)
    assert not old.exists() and new.is_file() and (store.get("old")["path"], store.get("old")["video_bytes"]) == ("", len(DATA))


def test_a_missing_drive_that_is_set_up_never_costs_a_video(cfg, store, stick, monkeypatch):      # noqa: F811
    stick.on, f = False, add(cfg, store)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: SimpleNamespace(free=1e9, total=1e12, used=0))
    run(cfg, store, 0, 700, 9000)
    assert f.is_file()


def test_channels_that_share_the_clips_by_language_go_on_doing_it(cfg):
    for i in ("yt-main", "yt-india"):
        accounts.add_youtube(cfg, name=i, account_id=i, credentials_json="{}")
    d = json.loads(accounts.path(cfg).read_text())              # a file of the version before has both at once
    d["accounts"][0]["criteria"]["exclude_langs"], d["accounts"][1]["criteria"]["langs"] = ["hi"], ["hi"]
    accounts.save(cfg, d)
    got = lambda: {a["id"]: (a["criteria"]["langs"], a["criteria"]["exclude_langs"]) for a in accounts.list(cfg)}      # noqa: E731
    assert got() == {"yt-main": ([], ["hi"]), "yt-india": (["hi"], [])}
    accounts.update(cfg, "yt-main", {"enabled": False})
    assert got() == {"yt-main": ([], ["hi"]), "yt-india": (["hi"], [])}, "a later save keeps them"
    accounts.update(cfg, "yt-main", {"audience": audience.DEFAULT})
    assert got()["yt-main"] == ([], []), "it has its viewers now"


def test_a_niche_without_viewers_is_told(cfg):
    cfg.niche.default = "podcast"
    n = setups.need(cfg)
    assert "Podcast" in n[0] and "India" in n[0] and n[2] == "#settings/viewers"
    for quiet in ("gaming", audience.DEFAULT, ""):
        cfg.niche.default = quiet
        assert "does not say who watches" not in str(setups.need(cfg))


def test_ticked_imports_are_not_held_by_the_limit_for_one_streamer(cfg, monkeypatch):
    w = World(cfg, monkeypatch, mode="manual", posts_per_day=12, ramp=[], per_streamer_daily=2)
    for _ in range(6):
        imported(w, "yt-a")
    w.run(0.95)
    assert len(w.sent) == 6


def test_the_next_part_follows_on_every_account_that_got_part_1(cfg, store):      # noqa: F811
    from test_series import parts
    one, two = parts(store, 2, now=time.time())
    for a in ("yt-a", "ig-b", "yt-a"):
        series.follow_by_hand(store, store.get(one), a)
    assert [posting.wanted(store.get(two), a) for a in ("yt-a", "ig-b", "yt-c", "yt")] == [True, True, False, False]


def test_strong_words_of_one_language_leave_another_alone():
    here = clean.near("hi", "en")
    assert ai.fix_title("Mythpat ne record foda", {"lang": "hi"}) == "Mythpat ne record foda" and clean.mask("Babi ne record foda", here) == "Babi ne record foda"
    assert clean.has_profanity("vai se foder", clean.near("pt")) and clean.has_profanity("vai se foder") and not clean.has_profanity("vai se foder", here)
    for t in ("chutiya", "what the fuck", "ਫੁੱਦੀ"):
        assert clean.has_profanity(t, here), t
    assert clean.has_profanity("chutiya", clean.near("pt")) and clean.near("", None) is None


def test_the_chat_of_a_test_cut_is_used(cfg, tmp_path, monkeypatch):
    from clipper import __main__ as m, cutter
    chat, got = tmp_path / "chat.jsonl", {}
    chat.write_text(json.dumps({"t": 595.0, "u": "a", "m": "Bhai ek baar haste raho", "sc": 1, "paid": "₹100"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(m, "_cfg", lambda a: cfg)
    monkeypatch.setattr(cutter, "probe", lambda p: {"format": {"duration": "900"}})
    monkeypatch.setattr(cutter, "analyse_and_render", lambda c, s, cid, ctx, *a, **k: got.update(ctx) or {"status": "skipped", "description": ""})
    monkeypatch.setattr(sys, "argv", ["clipper", "test-cut", str(tmp_path / "v.mp4"), "--at", "600", "--chat", str(chat)])
    assert not m.main() and len(got["chat"]) == 1


def test_the_key_of_the_page_never_lands_in_a_log(monkeypatch):
    from clipper import review
    url = "http://127.0.0.1:8765/?key=abcdef123456"
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: False))
    assert "abcdef" not in review.shown(url)
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(isatty=lambda: True))
    assert review.shown(url) == url


def test_a_picture_from_another_address_is_never_opened(tmp_path, monkeypatch):
    from clipper import stock
    asked = []
    monkeypatch.setattr(stock, "_open", lambda u, *a: asked.append(u))
    stock.sheet([{"id": "x", "thumb": "http://127.0.0.1:8765/"}], tmp_path)
    assert asked == []


def test_a_shorter_clip_keeps_the_proof_of_its_title():
    from clipper import second
    words = [(f"w{i}{'.' if i % 4 == 3 else ''}", 10 + i * 0.5, 10.45 + i * 0.5) for i in range(60)]
    go = lambda **k: second.shorter({"start": 10.0, "end": 30.0, "payoff": 20.0, "title": "A falls", **k}, {"stop": 12.3, "payoff": "inside", "rest": "unrelated"}, words, 60.0, 8.0)      # noqa: E731
    assert go(title_proof="") == go(title_proof="w2 w3 … w8 w9") == go(title_proof="[11.0] w2 w3.") == 21.98
    for late in ("w2 w3 … w30 w31", "[25.0] w30 w31", "[25.0 - 26.0] w30 w31...", "w30 w31", "w30 vv31"):
        assert go(title_proof=late) is None, late
    assert go(title_proof="w2 w3", title='He says "w30 w31"') is None


def test_words_from_the_part_that_was_cut_away_never_reach_the_picture():
    from clipper import thumbs
    left = [("He", 10.0, 10.2), ("lost", 10.3, 10.6), ("the", 10.6, 10.7), ("car.", 10.7, 11.0)]
    d = {"thumb_words": [["NOBODY *PAID*", False], ["WAIT, WHAT?!", False], ["LOST THE *CAR*", False]]}
    assert thumbs.unsaid(d, left) == {"1": "yes"}
    assert thumbs.chosen(d) == "NOBODY *PAID*" and thumbs.chosen({**d, "second": {"misled": {"1": "no", **thumbs.unsaid(d, left)}}}) == "WAIT, WHAT?!"


def test_no_chat_word_can_stop_the_program():
    """"ahahhhhhhh" with an emoji behind it took hours and held every thread."""
    import re
    from clipper import languages, spikes
    old = {"all": "a+h+a+(?:h+a*)+", "es": "a+j+a+(?:j+a*)+"}
    for k, (a, b) in {"all": "ah", "es": "aj"}.items():
        new = next(p for p in languages._REACT["laugh"][k].split("|") if p.startswith(f"{a}+{b}+"))
        for n in range(1, 13):
            for i in range(2 ** n):
                w = "".join((a, b)[i >> j & 1] for j in range(n))
                assert bool(re.fullmatch(new, w)) == bool(re.fullmatch(old[k], w)), w
    t0 = time.perf_counter()
    for w in ("ahah" + "h" * 3000 + "\U0001f62d", "AHAH" + "H" * 3000 + "z", "ajaj" + "j" * 3000 + "z", "haha" * 800 + "z", "lol" * 900 + "z", "kwkw" * 800 + "z", "ahah" * 800 + "z", "awokwok" * 400 + "z"):
        spikes._category(w)
    assert time.perf_counter() - t0 < 2
