"""The look of the page: one name, one logo, nothing from other sites, readable colours, and a settings list without lost sections."""
import json
import re

from clipper import doctor, review

PAGE = review.PAGE


def _themes():
    css = PAGE[PAGE.index("<style>"):PAGE.index("</style>")]
    blocks = [dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{3,6})\b", b)) for b in re.findall(r"\{([^{}]*--bg:[^{}]*)\}", css)]
    return blocks


def _lum(h):
    h = h.lstrip("#")
    h = "".join(c * 2 for c in h) if len(h) == 3 else h
    v = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    r, g, b = [x / 12.92 if x <= .03928 else ((x + .055) / 1.055) ** 2.4 for x in v]
    return .2126 * r + .7152 * g + .0722 * b


def _ratio(a, b):
    a, b = sorted((_lum(a), _lum(b)), reverse=True)
    return (a + .05) / (b + .05)


def test_name_and_logo():
    assert "<title>Elemente Clipper</title>" in PAGE and "Operator" not in PAGE and "@@" not in PAGE
    assert PAGE.count('rel="icon"') == 1 and 'rel="icon" href="data:image/svg+xml' in PAGE.replace("'", '"')


def test_nothing_is_loaded_from_another_site():
    found = re.findall(r'(?:(?:src|srcset)\s*=\s*|<link[^>]+href=|url\()["\'`]?(https?:[^"\'`)]*)|(@import)', PAGE)
    assert found == [("https://i.ytimg.com/vi/", "")]           # only the three pictures in the country choice (setups_page.py)
    assert 'referrerPolicy="no-referrer";i.src="https://i.ytimg.com' in PAGE


def test_text_colours_are_readable():
    themes = _themes()
    assert len(themes) == 3 and themes[1] == themes[2]          # dark, light by the device, light by the button
    for t in themes:
        for text in ("--txt", "--dim", "--warn-ink", "--bad-ink", "--ok-ink"):
            for back in ("--bg", "--panel", "--sunk"):
                assert _ratio(t[text], t[back]) >= 4.5, (text, back, t[text], t[back])


def test_every_settings_section_can_be_reached():
    nav = set(re.findall(r'data-sec="(\w+)"', PAGE))
    assert {"accounts", "streams", "vod", "gameplay", "look", "watermark", "ai", "niches", "trends", "help"} <= nav
    assert all(f'id="s-{s}"' in PAGE for s in nav)


def test_page_has_no_developer_words():
    for word in ("python -m", "Keychain", "trend radar", "config.toml"):
        assert word not in PAGE, word


def test_expired_sign_in_does_not_bring_the_set_up_card_back(cfg, monkeypatch):
    cfg.streams = ["https://www.youtube.com/@x"]
    monkeypatch.setattr(doctor, "check_ai", lambda c: doctor.Check(doctor.OK, "ai", "/usr/bin/claude"))
    monkeypatch.setattr(doctor, "check_accounts", lambda c: [doctor.Check(doctor.FAIL, "account yt", "token expired", "python -m clipper auth")])
    steps = doctor.setup_status(cfg)
    steps = steps["steps"] if isinstance(steps, dict) else steps
    assert all(s["done"] for s in steps)
    assert not any("/" in s["detail"] or "python" in s["detail"] for s in steps)


def test_clips_answer_tells_the_overview_what_runs(api):
    code, body = api.get("/api/clips?status=pending")
    d = json.loads(body)
    assert code == 200 and d["running"] is False and d["live"] == [] and isinstance(d["accounts"], list)


def test_answers_to_buttons_are_read_aloud_and_never_off_screen():
    places = re.findall(r'<\w+ class="cmsg" id="[\w-]+"[^>]*>', PAGE)
    assert places and all('role="status"' in p for p in places)
    assert 'id="toast" role="status"' in PAGE and "!seen(e)" in PAGE          # msg() falls back to the toast
    assert not re.search(r'\b(?:sm|msgEl|m)\.textContent="(?:Saving|Saved|Not saved)', PAGE)
