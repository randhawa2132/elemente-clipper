"""Super Chats keep their mark and amount, live and in finished videos."""
import json
import threading

from clipper import vodchat, ytchat
from clipper.chat import BaseChat


def item(kind, text, amount=None):
    r = {"id": text, "authorName": {"simpleText": "@a"}, "message": {"runs": [{"text": text}]}}
    if amount:
        r["purchaseAmountText"] = {"simpleText": amount}
    return {"addChatItemAction": {"item": {kind: r}}}


ACTIONS = [item("liveChatPaidMessageRenderer", "bhai ek song", "₹100.00"), item("liveChatPaidMessageRenderer", "no amount"), item("liveChatTextMessageRenderer", "hello")]


def test_the_channels_own_pictures_are_not_words_of_a_super_chat():
    runs = {"runs": [{"text": "bhai "}, {"emoji": {"emojiId": "UCx/abc", "shortcuts": [":_hype:"]}}, {"emoji": {"emojiId": "😂"}}]}
    both = [{"addChatItemAction": {"item": {k: {"id": k, "message": runs}}}} for k in ("liveChatPaidMessageRenderer", "liveChatTextMessageRenderer")]
    assert [a[2] for a in ytchat.parse_actions(both, 5.0)] == ["bhai 😂", "bhai _hype😂"]
    assert [a[3] for a in vodchat.yt_parse_replay_actions([{"replayChatItemAction": {"actions": both}}])] == ["bhai 😂", "bhai _hype😂"]


def test_a_live_super_chat_is_stored_with_its_amount(tmp_path):
    heard = []
    chat = BaseChat("k", lambda *a: heard.append(a), threading.Event(), lambda: tmp_path)
    for ts, user, text, sc, _id in ytchat.parse_actions(ACTIONS, 5.0):
        chat.emit(ts, user, text, sc)
    chat._close_file()
    rows = [json.loads(x) for x in (tmp_path / "chat.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(r["text"], r.get("sc"), r.get("paid")) for r in rows] == [("bhai ek song", 1, "₹100.00"), ("no amount", 1, None), ("hello", None, None)]
    assert [h[3] for h in heard] == [True, True, False]


def test_a_super_chat_of_a_finished_video_is_stored_with_its_amount(tmp_path):
    got = vodchat.yt_parse_replay_actions([{"replayChatItemAction": {"videoOffsetTimeMsec": "7000", "actions": ACTIONS}}])
    vodchat.save(vodchat._dedupe_sort([(off, user, text) for _id, off, user, text in got]), tmp_path / "c")
    msgs = vodchat.load(tmp_path / "c")
    assert msgs == [(7.0, "@a", "bhai ek song"), (7.0, "@a", "no amount"), (7.0, "@a", "hello")]
    assert [getattr(m[2], "paid", None) for m in msgs] == ["₹100.00", "", None]
