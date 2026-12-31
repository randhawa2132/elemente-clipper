"""The Super Chat card: which message is read, what is never shown, where the card stands, and both kinds of clips by turns."""
from __future__ import annotations

import json
import subprocess
import time
import types

import numpy as np
import pytest
from PIL import Image

from clipper import ai, cutter, growth, message, thumbs, vodchat
from clipper import platform_utils as pu
from test_pace import World


def say(text, at=0.0, step=0.4):
    return [(w, at + i * step, at + i * step + 0.3) for i, w in enumerate(text.split())]


TALK = "okay chat so today we are going to try the new map and see how far we get before the storm comes in"
MORE = "haan bhai log aaj ka stream thoda late ho gaya kyunki raste mein traffic bahut zyada tha samjhe"


def sc(text, t=-60.0, paid="₹100.00", user="@viewer", sc=True):
    return {"t": t, "text": text, "user": user, "sc": sc, "paid": paid}


OTHERS = [sc("bhai pizza pe pineapple haan ya na"), sc("can you rate my new keyboard setup please"), sc("Bhai editor ko chutti do bechara roz kaam karta hai")]


@pytest.mark.parametrize("wrote,said", [
    ("What is the scariest thing that ever happened to you?", "what is the scariest thing that ever happened to you"),
    ("Bhai kal mera board exam hai motivation do please", "bhai kal mera board exam hai, motivation do please"),
    ("bhai GTA 6 kab khelega launch day pe stream karega kya", "भाई GTA 6 कब खेलेगा लॉन्च डे पे स्ट्रीम करेगा क्या"),
    ("भाई आपका सबसे पसंदीदा खाना कौन सा है", "Bhai aapka sabse pasandida khana kaun sa hai"),
    ("भाई एक बार अपने गांव का घर दिखा दो", "भाई एक बार अपने गांव का घर दिखा दो"),
    ("sahil bhai aapki wajah se job chhod di youtube channel start kiya", "Sahil bhai aapki vajah se uh job chod di YouTube start kiya")])      # a word more, a word less
def test_the_message_that_is_read_is_found(wrote, said):
    words = say(TALK) + say(said, 20) + say(MORE, 40)
    got = message.readings([*OTHERS, sc(wrote)], words)
    assert [(g["text"], g["start"], g["paid"]) for g in got] == [(wrote, 20, "₹100.00")]


def test_no_card_when_it_is_not_clear():
    ask = "bhai ek baar Mumbai mein cricket stadium ka vlog banao"
    words = say(TALK) + say(ask, 20) + say(MORE, 40)
    read = lambda *rows: [r["text"] for r in message.readings([*OTHERS, *rows], words)]      # noqa: E731
    assert read(sc(ask)) == [ask]
    assert read(sc(ask, t=25)) == [], "sent after it was said"
    assert read(sc(ask, t=-60, sc=False)) == [], "a normal message is never a card"
    assert read(sc(ask), sc(ask, sc=False)) == [], "somebody wrote the same without paying"
    assert read(sc("bhai ek baar Mumbai mein football stadium ka vlog banao"), sc(ask, sc=False)) == [], "a normal message is read that resembles a paid one"
    assert read(sc("bhai ek baar Mumbai mein football stadium ka vlog banao"), sc(ask)) == [ask], "the similar one loses"
    assert read(sc("bhai ek baar Delhi mein cricket stadium ka vlog banao"), sc("bhai ek baar Pune mein cricket stadium ka vlog banao")) == [], "two fit equally well"
    assert read() == [] and read(sc("the new storm comes before we try to see the map")) == [], "never read, though the words were said"
    assert read(sc("hello bhai")) == [] and read(sc("superchat")) == []


def test_the_same_text_twice_shows_no_amount():
    words = say("please play minecraft hardcore with your sister again", 5)
    two = lambda a, b: message.readings([sc("please play minecraft hardcore with your sister again", paid=a), sc("Please play Minecraft hardcore with your sister again!", paid=b)], words)      # noqa: E731
    assert [r["paid"] for r in two("₹40.00", "₹500.00")] == [""] and [r["paid"] for r in two("₹40.00", "₹40.00")] == ["₹40.00"]


ASK = "please play minecraft hardcore with your sister again"


def found(start, end, payoff=None, rows=(), lo=8, hi=45):
    words = say(TALK) + say(ASK, 20) + say(MORE, 26) + say("can you rate my new keyboard setup please", 40) + say(TALK, 50)
    return message.find([sc(ASK), *rows], words, start, end, lo, hi, payoff)


def test_the_clip_starts_at_the_reading_when_that_does_not_break_it():
    assert found(24, 40)["at"] == 19.85 and found(16, 40)["at"] == 19.85
    assert found(5, 40) is None, "the reading comes too late in the clip"
    assert found(38, 60) is None, "it was read long before"
    assert found(24, 66) is None and found(17, 27) is None, "too long, too short"
    assert found(16, 40, payoff=18) is None and found(16, 40, payoff=30)["at"] == 19.85, "the best moment is never cut off"
    assert found(16, 60, rows=OTHERS)["until"] == 40, "the card goes when the next one is read"
    assert message.find([sc(ASK, sc=False)], say(ASK, 2), 0, 20, 8, 45) is None and message.find(None, [], 0, 20, 8, 45) is None


@pytest.mark.parametrize("text", [
    "superchat", "SuperChat ", "😂😂", "call me 98765 43210", "9 8 7 6 5 4 3 2 1 0", "मुझे कॉल करो ९८७६५४३२१०", "call me at nine eight seven six five four three two one", "I live at 221 Baker Street come over bro", "rahulgaming.ru", "rahulgaming.pro", "mysite . com", "mysite. com", "freebets dot in", "bit ly slash abc", "t me slash freebets", "check bit.ly/xyz", "see example.dev/win", "join mysite.in now", "https://a.b",
    "mail me at a dot com", "write to a.b@mail.de", "pay rahul@okaxis", "my address is 12 park street", "house no 42 aa jao", "vivo en calle san juan 12", "12 rue de la paix", "Hauptstraße 5"])
def test_no_card_for_nothing_private_data_and_links(text):
    assert message.refused(text)


def test_everything_else_is_shown_as_it_is():
    """The user, 31 December 2026: what was allowed on the stream is allowed on the Short."""
    for t in ("Carry Bhai Aaj gift dedo Live pe m00thiya do 🙏", "bhai happy birthday tina baloria boldo 😭😘", "vote for qazi", "you are so ugly and fat", "f*ck you man", "मादरचोद", "young version aane Wala hai 💋",
              "I'm Anjali not Akash btw 😅", "mera naam Rahul hai", "bhai number 1 streamer ho aap", "new PS5 bech diya at 70K", "13 M subs, 100000 more", "room 12 me kaun hai", "phone kab loge", "ek do teen char bolo",
              "bhai bigboss ke upar video aani chahiye ..!!!!!!!!", "eres muy tonto", "क्या आप कभी भूत देखे हो सच बताना", "wait for 5 din yaar", "one two three go", "accha khelo. in game kya hota hai", "wait...me too", "slash attack karo", "kyaaa h@aal h@ai @Rahul_07"):
        assert message.refused(t) == "", t


def test_the_card_shows_the_text_as_written(tmp_path):
    seen = []
    real = message._parts
    message._parts = lambda w, s: seen.append((s, w)) or real(w, s)
    try:
        png, w, h = message.draw("Bhai  kal mera भाई exam hai!! ❤️🙏🏽", "₹100.00", tmp_path / "c.png")
    finally:
        message._parts = real
    assert [w for s, w in seen if s == 50] == ["Bhai", "kal", "mera", "भाई", "exam", "hai!!", "❤️🙏🏽"] and seen[-1][1] == "SUPER CHAT  ₹100.00"
    im = np.array(Image.open(png))
    assert im.shape == (h, w, 4) and ((im[70:, :, 0].astype(int) - im[70:, :, 2]) > 120).sum() > 300, "the heart is red"
    assert message.draw("word " * 60, "", tmp_path / "c.png") is None, "too long: never cut short"
    assert message.draw("ہیلو بھائی", "", tmp_path / "c.png") is None, "a sign we cannot draw"


def boxes(p, h, cap=200):
    card = (p["y"], p["y"] + h)
    caps = (p["cap_y"] - cap // 2, p["cap_y"] + cap // 2)
    assert card[1] <= caps[0] or caps[1] <= card[0], "captions and card do not touch"
    return card, caps


@pytest.mark.parametrize("top_h", [768, 960])
@pytest.mark.parametrize("h", [160, 222, 250])
def test_the_place_is_free_of_faces_and_display(top_h, h):
    from clipper import display, gameplay
    panel = top_h + display.TOP - (gameplay.PIECE_H - (1920 - top_h)) * 0.5
    small = message.place((940, h), top_h, [(400, 60, 600, 200)], [0.5])
    card, _caps = boxes(small, h)
    assert card[0] < top_h < card[1] < panel and small["cap_y"] < card[0], "on the border, captions above"
    big = message.place((940, h), top_h, [(300, 80, 780, top_h - h + 20)], [0.5])
    card, caps = boxes(big, h)
    assert caps[0] >= card[1] and big["cap_w"] <= 1080 - 2 * (display.SIDE * 1080 + display.GAP), "captions between the corners of the display"
    assert message.place((940, h), top_h, [(300, 80, 780, top_h - 20)], [0.5]) is None, "the chin is where the card would be"


def test_without_a_display_the_card_hangs_lower():
    chin = [(300, 80, 780, 690)]
    assert message.place((940, 222), 768, chin, [0.5]) is None
    low = message.place((940, 222), 768, chin, [0.5], display_=False)
    card, caps = boxes(low, 222)
    assert 690 <= card[0] < 768 and caps[0] >= card[1] and low["cap_w"] == 960


def test_the_place_in_the_full_screen():
    low = message.place((940, 250), 1920, [(300, 500, 780, 1000)])
    card, caps = boxes(low, 250)
    assert card[0] > 1000 and caps[1] < 1600
    high = message.place((940, 250), 1920, [(300, 700, 780, 1240)])
    assert high["y"] + 250 < 700 and high["cap_y"] == cutter.caption_y(1920)
    assert message.place((940, 250), 1920, [(200, 200, 900, 1500)]) is None


def test_by_turns_per_streamer_and_results(cfg, monkeypatch):
    w = World(cfg, monkeypatch)
    got = [message.turn(w.store, f"a{i}", "speed") for i in range(4)]
    assert got == ["with", "without", "with", "without"] and message.turn(w.store, "a0", "speed") == "with", "the same clip keeps its turn"
    message.turned(w.store, "a0", "with", False)                     # its card got lost: does not count
    for i in (1, 2, 3):
        message.turned(w.store, f"a{i}", got[i], got[i] == "with")
        w.store._run("INSERT INTO results(video_id, clip_id, account_id, age, views, likes, read_wall) VALUES(?,?,'x',48,?,10,1)", (f"v{i}", f"a{i}", 100 * i))
    r = message.results(w.store)
    assert (r["with"]["n"], r["with"]["views"], r["without"]["n"], r["without"]["views"]) == (1, 200, 2, 200) and r["need"] == growth.RULE_N

    from clipper import growth_page
    assert growth_page.get(cfg, w.store)["cards"] == r and "cards(D.cards)" in growth_page.JS


def test_live_and_finished_streams_give_the_same_messages(tmp_path):
    rows = [{"ts": 1000.0 + t, "user": "@a", "text": x, **k} for t, x, k in ((-3000, "old", {"sc": 1}), (-20, "bhai ek song", {"sc": 1, "paid": "₹20.00"}), (5, "hello", {}), (99, "later", {}))]
    (tmp_path / "chat.jsonl").write_text('{"half' + "\n" + "\n".join(map(json.dumps, rows)) + "\n{", encoding="utf-8")
    sess = types.SimpleNamespace(dir=tmp_path, wall_pos=lambda r: 900.0 + r, rec_pos=lambda w: w - 900.0)
    live = message.live(sess, 100.0, 160.0)
    assert [(round(r["t"], 3), r["text"], r["sc"], r["paid"]) for r in live] == [(-20, "bhai ek song", True, "₹20.00"), (5, "hello", False, "")]
    msgs = [(80.0, "@a", vodchat.SuperChat("bhai ek song", "₹20.00")), (105.0, "@a", "hello"), (199.0, "@a", "later")]
    assert [(r["t"], r["text"], r["sc"], r["paid"]) for r in message.replay(msgs, 100.0, 160.0)] == [(-20, "bhai ek song", True, "₹20.00"), (5, "hello", False, "")]
    assert message.replay(msgs[1:], 100.0, 160.0) == [] and message.live(types.SimpleNamespace(dir=tmp_path / "none", wall_pos=float, rec_pos=float), 0, 1) == []


@pytest.fixture(scope="module")
def films(tmp_path_factory):
    d = tmp_path_factory.mktemp("films")
    for name, size, colour in (("s.mp4", "1280x720", "0x305030"), ("g.mp4", "1080x1152", "0x203060")):
        subprocess.run([cutter.FFMPEG(), "-v", "error", "-y", "-f", "lavfi", "-i", f"color={colour}:s={size}:r=30:d=30,noise=alls=12:allf=t", "-f", "lavfi", "-i", "sine=d=30",
                        "-c:v", "libx264", "-preset", "ultrafast", "-colorspace", "bt709", "-color_range", "tv", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(d / name)], check=True)
    return d


def shot(path, at):
    raw = subprocess.run([cutter.FFMPEG(), "-v", "error", "-ss", str(at), "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3).astype(int)


def yellow(im):                 # the rows of the head of the card
    return np.flatnonzero(((im[:, 200:900, 0] > 200) & (im[:, 200:900, 2] < 140)).mean(axis=1) > 0.5)


@pytest.mark.slow
@pytest.mark.parametrize("again", [False, True])        # the graphics card where there is one, then the processor
@pytest.mark.parametrize("top", [0.4, 0.5, None])
def test_the_card_is_in_the_finished_video(cfg, films, tmp_path, monkeypatch, caplog, again, top):
    used, real = [], pu.card_args
    monkeypatch.setattr(pu, "card_args", lambda: used.append(1) or real())
    png, w, h = message.draw(ASK, "₹100.00", tmp_path / "m.png")
    high = cutter.height(top) if top else 1920
    note = {"png": png, "h": h, "until": 2.0, "top_h": high, **message.place((w, h), high, [], [0.5])}
    k = {"pieces": [films / "g.mp4"], "crops": [0.5], "top": top} if top else {}
    r = cutter.render(films / "s.mp4", 2.0, 3.0, tmp_path / "o.mp4", tmp_path / "t.jpg", tmp_path / "w", cfg, say("hello there", 0.1), note=note, again=again, **k)
    assert bool(used) == (not again and pu.hw_codec(cfg) == "h264_nvenc") and "taking the normal way" not in caplog.text
    assert r["card"] is note and r["cap_y"] == note["cap_y"]
    first, last = shot(tmp_path / "o.mp4", 0.0), shot(tmp_path / "o.mp4", 2.5)
    rows = yellow(first)
    assert abs(rows[0] - note["y"]) < 12 and 35 < len(rows) < 75 and not len(yellow(last)), "from the first picture until the next message"


@pytest.mark.slow
def test_in_a_long_clip_the_card_goes_when_the_answer_has_begun(cfg, tmp_path, monkeypatch):
    w = World(cfg, monkeypatch)
    monkeypatch.setattr(message, "_faces", lambda *a: [])
    monkeypatch.setattr(message, "turn", lambda *a: "with")
    until = lambda dur, end, nxt=None: message.plan(cfg, w.store, "x", {"key": "k"}, None, 0, dur, {"text": ASK, "paid": "", "at": 5.0, "end": end, "until": nxt}, None, 768, [], tmp_path)["until"]      # noqa: E731
    assert (until(14, 9), until(30, 9), until(30, 15), until(30, 9, 11)) == (14, 8.0, 11.5, 6)


def test_an_amount_that_is_too_long_is_left_out(tmp_path):
    a, b, c = (np.array(Image.open(message.draw("hello there bro", p, tmp_path / "c.png")[0])) for p in ("", "XYZ " + "1,000," * 12, "₹100.00"))
    assert (a == b).all() and (a != c).any()


def test_every_second_clip_has_the_card_and_both_start_at_the_reading(cfg, films, tmp_path, monkeypatch):
    from clipper import gameplay
    w = World(cfg, monkeypatch)
    piece = {"id": "g1", "source_id": "g", "category": "minecraft", "title": "", "channel": "", "url": "", "license": "", "position": "middle", "at": 0.5, "from": 0.0, "file": films / "g.mp4"}
    monkeypatch.setattr(gameplay, "take", lambda *a, **k: ([dict(piece)], ""))
    monkeypatch.setattr(gameplay, "give_back", lambda *a: None)
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: None)
    monkeypatch.setattr(message, "_faces", lambda *a: [])
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    monkeypatch.setattr(ai, "heuristic_range", lambda ctx, c: (5.0, 16.0))
    words = say(TALK[:20]) + say(ASK, 7.0) + say(MORE, 11)
    got = {}
    for cid, text in (("one", ASK), ("two", ASK), ("three", ASK + " call 9876543210")):
        spike = {"channel": "speed", "wall_ts": time.time(), "source": "sound"}
        ctx = cutter.make_ctx(cfg, "speed", "youtube", "Speed", "", "irl", "u", spike, "speed")
        ctx.update(given_words=(words, {"raw": words}), chat=[sc(text), sc("hi all", sc=False)])
        cutter.analyse_and_render(cfg, w.store, cid, ctx, films / "s.mp4", 0.0, 30.0, no_ai=True)
        got[cid] = json.loads(w.store.get(cid)["ai_json"])
        assert "hi all" not in (cfg.clips_dir / cid / "analysis.json").read_text(encoding="utf-8"), "the chat is not stored with the clip"
    assert [(d["message"]["side"], d["start"], d["check"]["why"]) for d in got.values()] == [("with", 6.85, ""), ("without", 6.85, ""), ("", 6.85, "")]
    assert got["three"]["message"]["why"] and [len(yellow(shot(cfg.clips_dir / c / "clip.mp4", 0.0))) > 30 for c in got] == [True, False, False]
    assert [r["state"] for r in w.store._run("SELECT state FROM message_turns", (), "all")] == ["done", "done"]


def test_the_judge_reads_the_message_as_it_was_typed(cfg, films, monkeypatch):
    """The transcript said "GTA Sa", the message "gta 6": the title, the tags and the description named the wrong game."""
    w, prompts = World(cfg, monkeypatch), []

    def down(_cfg, prompt, **_k):
        prompts.append(prompt)
        raise RuntimeError("down")
    monkeypatch.setattr(ai, "run_claude", down)
    monkeypatch.setattr(ai, "heuristic_range", lambda ctx, c: (5.0, 16.0))
    monkeypatch.setattr(cutter, "find_face", lambda *a, **k: None)
    monkeypatch.setattr(thumbs, "make", lambda *a: None)
    cfg.ai.enabled, cfg.ai.frames = True, False
    words = say(TALK[:20]) + say("bhai tumne GTA Sa me kitni baar mission kiya hai", 7.0) + say(MORE, 11)
    ctx = cutter.make_ctx(cfg, "speed", "youtube", "Speed", "", "irl", "u", {"channel": "speed", "wall_ts": time.time(), "source": "sound"}, "speed")
    ctx.update(given_words=(words, {"raw": words}), spike_rel=15.0, senses_budget=0, chat=[sc("Bhai tumne gta 6 me kitni baar mission kiya hai"), sc("hi all of you", sc=False)])
    cutter.analyse_and_render(cfg, w.store, "one", ctx, films / "s.mp4", 0.0, 30.0)
    assert "t=7: Bhai tumne gta 6 me kitni baar mission kiya hai" in prompts[0].split("READ OUT")[1] and "hi all of you" not in prompts[0]
