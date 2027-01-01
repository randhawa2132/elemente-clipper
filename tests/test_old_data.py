"""Settings, clips, accounts and packs written before the split layout still load."""
from __future__ import annotations

import json
import time

import pytest

from clipper import accounts, ai, niches, posting
from clipper import config as C
from clipper.store import Store

OLD_SETTINGS = {
    "watermark": {"enabled": True, "youtube_text": "mychannel", "opacity": 0.5, "size": "small"},
    "clip": {"layouts": {"stack": 30, "headline": 50, "meme": 50}, "premise": True, "watermark": "",
             "min_seconds": 8, "max_seconds": 90, "render_parallel": 2},
    "captions": {"mode": "transcript"},
    "audio": {"enabled": True, "loudnorm": False, "experiment_share": 0.3, "music_db": -16}}


def test_old_settings_load_and_the_next_save_works(cfg, api):
    C.write_json_atomic(C.settings_path(), OLD_SETTINGS)
    c = C.load(cfg.path)
    assert c.captions.font_size == 64 and c.audio.loudnorm is False and c.watermark.youtube_text == "mychannel"
    code, body = api.get("/api/settings")
    s = json.loads(body)["settings"]
    assert code == 200 and "layouts" not in s["clip"] and s["captions"] == {"enabled": True, "hindi": "hinglish", "font_size": 64, "minutes_a_month": 0}
    code, body = api.post("/api/settings", {"clip": {"min_seconds": 9, "max_seconds": 60},
                                            "captions": {"enabled": True, "font_size": 60}, "audio": {"loudnorm": True}})
    assert code == 200, body
    c = C.load(cfg.path)
    assert (c.clip.min_seconds, c.captions.font_size, c.audio.loudnorm) == (9, 60, True)
    code, body = api.post("/api/settings", {"clip": {"premise": True}})      # a page opened before the update
    assert code == 400 and "clip.premise" in body


def test_old_clip_rows_are_listed(cfg, api):
    old = {"premise": "He *WON*", "hook": "HE WON", "headline": ["a"], "reactions": [{"t": 1, "text": "AIM"}],
           "layout": "stack", "edit": {"treatment": "sfx_hits"}, "mood": "funny", "source": "ai"}
    Store(cfg.db_path).add_clip("old-1", "twitch-x", "", "", "Old clip", "text", {}, ai_json=json.dumps(old), score=7)
    code, body = api.get("/api/clips?status=pending")
    clip = next(c for c in json.loads(body)["clips"] if c["id"] == "old-1")
    assert code == 200 and clip["title"] == "Old clip" and "premise" not in clip


def test_account_with_old_looks_still_posts_a_split_clip(cfg):
    acct = {"id": "yt-a", "platform": "youtube", "enabled": True, **accounts._defaults(cfg, "youtube")}
    acct["criteria"]["layouts"] = ["stack"]
    video = cfg.clips_dir / "c1" / "clip.mp4"
    video.parent.mkdir()
    video.write_bytes(b"x")
    clip = {"id": "c1", "status": "pending", "path": str(video), "score": 9, "channel": "twitch-x", "created_wall": time.time(),
            "title": "t", "ai_json": json.dumps({"layout": "split", "source": "ai"})}
    ok, why = posting.eligible(cfg, acct, clip, Store(cfg.db_path), time.time())
    assert ok, why
    assert "layouts" not in accounts._clean_criteria(acct["criteria"], {"layouts": ["meme"], "min_score": 5})


def test_user_pack_with_removed_keys_loads(cfg):
    d = cfg.data_dir / "niches" / "mine"
    d.mkdir(parents=True)
    (d / "pack.toml").write_text('[pack]\nname = "Mine"\nextends = "gaming"\n[layout]\ndefault = "speaker"\n[captions]\n'
                                 'keep_together = ["GTA 6"]\n[ai]\npremise_examples = "x"\nheadline_examples = [1]\n', encoding="utf-8")
    assert niches.get(cfg, "mine").name == "Mine"


def _ctx():
    return {"key": "k", "platform": "twitch", "display_name": "Speed", "handle": "speed", "game": "", "stream_title": "",
            "url": "https://twitch.tv/speed", "spike": {"source": "chat"}, "spike_rel": 20.0, "window_len": 60.0,
            "words": [("hello", 10.0, 10.5), ("world.", 30.0, 30.5)], "timeline": [], "lang": "hi", "niche": "gaming"}


def test_prompt_and_answer_have_no_burned_in_text(cfg):
    C.write_text_atomic(niches.playbooks_dir(cfg) / "gaming.md", "- keep it short")
    p = ai.build_prompt(_ctx(), cfg)
    for gone in ("PREMISE", "HEADLINE:", "REACTIONS", "MOOD", "meme_caption", "zoom", "~2 seconds"):
        assert gone not in p
    assert "There is no other text on screen" in p and "PAYOFF:" in p
    d = ai.validate({"post": True, "score": 7, "start": 10, "end": 30, "title": "Speed wins", "premise": "x", "mood": "hype",
                     "reactions": [{"t": 12, "text": "AIM"}], "headline": ["y"]}, _ctx(), cfg)
    assert not {"premise", "hook", "headline", "reactions", "mood", "meme_caption"} & set(d)
    assert d["payoff"] == pytest.approx(d["start"] + 0.3 * (d["end"] - d["start"]), abs=0.02)


def test_the_page_names_the_longest_clip_of_the_niche_only_when_it_counts(api, cfg):
    """A shortest clip over the limit of the niche switches that limit off (niches.clip_limits)."""
    pack = niches.get(cfg)
    top = int(pack.get("clip", "max_seconds"))
    assert json.loads(api.get("/api/settings")[1])["longest"] == {"niche": pack.name, "seconds": top}
    longer = {"clip": {"min_seconds": top, "max_seconds": 180}}
    assert api.post("/api/settings", longer)[0] == 200
    assert json.loads(api.get("/api/settings")[1])["longest"] is None

