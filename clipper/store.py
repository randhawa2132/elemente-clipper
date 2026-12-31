"""SQLite clip queue. One connection per call, guarded by a lock."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS clips(
  id TEXT PRIMARY KEY, channel TEXT, created_wall REAL, path TEXT, thumb TEXT,
  title TEXT, description TEXT, status TEXT, spike_json TEXT, video_id TEXT,
  url TEXT, uploaded_wall REAL, error TEXT)
"""
NEW_COLS = [("platform", "TEXT"), ("stream_key", "TEXT"), ("display_name", "TEXT"), ("game", "TEXT"),
            ("keyword", "TEXT"), ("score", "REAL"), ("duration", "REAL"), ("tags_json", "TEXT"),
            ("ai_json", "TEXT"), ("reason", "TEXT"), ("yt_channel", "TEXT"),
            ("event", "TEXT"), ("theme", "TEXT"),
            ("ig_media_id", "TEXT"), ("ig_url", "TEXT"), ("ig_posted_wall", "REAL"), ("ig_status", "TEXT"),
            ("ig_error", "TEXT"),
            ("origin", "TEXT"), ("vod_job", "TEXT"),   # origin: 'vod' for clips cut from a past stream, 'tiktok' for imports (NULL = live)
            ("niche", "TEXT"),                         # niche pack id the clip was cut with (NULL = made before niche packs)
            ("brain", "TEXT"), ("brain_score", "REAL"), ("senses", "TEXT")]  # attention brain: 9 dims JSON, weighted 0..10, why/peak JSON (NULL = older clips)
NEW_COLS += [("saved_wall", "REAL"), ("video_bytes", "INTEGER")]   # moved to the USB drive; bytes set and path '' = deleted by the user
NEW_COLS += [("audience", "TEXT")]       # the setup it was made for (clipper/audience.py); NULL = made before setups
NEW_COLS += [("touched", "INTEGER")]     # 1 = the user rejected, restored or edited it: no job makes it again
NEW_POST_COLS = [("thumb", "TEXT"), ("thumb_next", "REAL"), ("thumb_tries", "INTEGER")]   # our thumbnail on YouTube: wait | sending | done | why not; next try
NEW_POST_COLS += [("features", "TEXT")]   # what was known about the clip when it was posted (growth.facts)
NEW_COLS += [("auto_post", "TEXT")]      # an import (origin 'tiktok') the user ticked "Post when ready" for: the account id
POSTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS posts(
  clip_id TEXT, account_id TEXT, platform TEXT, status TEXT,   -- queued | posting | posted | failed | skipped
  manual INTEGER, remote_id TEXT, url TEXT, error TEXT,
  created_wall REAL, posted_wall REAL, attempts INTEGER DEFAULT 0,
  PRIMARY KEY (clip_id, account_id))
"""
GAMEPLAY_SCHEMA = """
CREATE TABLE IF NOT EXISTS gameplay_sources(
  id TEXT PRIMARY KEY, url TEXT, title TEXT, channel TEXT, channel_id TEXT, license TEXT,   -- id = YouTube video id
  permission INTEGER NOT NULL DEFAULT 0,       -- 1 = not Creative Commons, the user ticked "I have permission"
  category TEXT, height INTEGER,               -- of its pieces: over 1152 = portrait, cut to `position` when a clip is rendered
  position TEXT NOT NULL DEFAULT 'middle',     -- auto | upper | middle | lower
  look TEXT NOT NULL DEFAULT '',               -- who or what is seen, "Jake, Tricky" (finder.py); '' = not known
  silent INTEGER NOT NULL DEFAULT 0,           -- 1 = there is music in it, so its pieces were cut without sound
  view INTEGER NOT NULL DEFAULT 9,             -- 1 = wide video at full height, or ASMR; 2 = portrait with its display; 3 = portrait; 9 = cut before this was looked at
  at REAL NOT NULL DEFAULT 0.5,                -- the part shown while `position` is 'auto', 0 = top to 1 = bottom
  more TEXT NOT NULL DEFAULT '',               -- JSON: the other videos in a joined piece, [{title, channel, url, license}] (stock.py)
  season TEXT NOT NULL DEFAULT '',             -- winter | halloween | easter: used less at other times
  done INTEGER NOT NULL DEFAULT 0, created_wall REAL);
CREATE TABLE IF NOT EXISTS gameplay_pieces(
  id TEXT PRIMARY KEY, source_id TEXT NOT NULL, n INTEGER NOT NULL, bytes INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT 'on',            -- on | off (by the user) | broken
  slow INTEGER NOT NULL DEFAULT 0,             -- 1 = the last copy took too long; the second time in a row it is broken
  last_used REAL NOT NULL DEFAULT 0, uses INTEGER NOT NULL DEFAULT 0,
  what TEXT NOT NULL DEFAULT '',               -- challenge | letters | power | miss | plain, '' = not looked at
  worth REAL NOT NULL DEFAULT 0,               -- 0 to 10, how much there is to see
  best REAL NOT NULL DEFAULT 0,                -- second of its strongest moment
  still TEXT NOT NULL DEFAULT '[]');           -- where the picture stands still, [[from, to], ...]
"""
GAMEPLAY_COLS = [("gameplay_sources", "look", "TEXT NOT NULL DEFAULT ''"), ("gameplay_sources", "silent", "INTEGER NOT NULL DEFAULT 0"),
                 ("gameplay_sources", "view", "INTEGER NOT NULL DEFAULT 9"), ("gameplay_sources", "at", "REAL NOT NULL DEFAULT 0.5"), ("gameplay_sources", "season", "TEXT NOT NULL DEFAULT ''"), ("gameplay_sources", "more", "TEXT NOT NULL DEFAULT ''"),
                 ("gameplay_pieces", "what", "TEXT NOT NULL DEFAULT ''"), ("gameplay_pieces", "worth", "REAL NOT NULL DEFAULT 0"), ("gameplay_pieces", "best", "REAL NOT NULL DEFAULT 0"),
                 ("gameplay_pieces", "still", "TEXT NOT NULL DEFAULT '[]'")]
RESULTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS results(             -- public numbers of our posts (growth.read)
  video_id TEXT, clip_id TEXT, account_id TEXT, age INTEGER,    -- hours after posting: growth.AGES; 0 = an old post, read once
  views INTEGER, likes INTEGER, read_wall REAL, PRIMARY KEY(video_id, age));
CREATE TABLE IF NOT EXISTS insights(            -- YouTube's own numbers (insights.py)
  video_id TEXT PRIMARY KEY, clip_id TEXT, numbers TEXT, curve TEXT, read_wall REAL);
CREATE TABLE IF NOT EXISTS layout_turns(        -- full screen against 40/60 (growth.turn)
  clip_id TEXT PRIMARY KEY, grp TEXT, layout TEXT, state TEXT NOT NULL DEFAULT 'open', created_wall REAL);    -- open | done | void (did not get its layout)
CREATE TABLE IF NOT EXISTS test_winners(name TEXT PRIMARY KEY, winner TEXT);      -- of a comparison (growth.settled)
CREATE TABLE IF NOT EXISTS score_exams(audience TEXT, n INTEGER, at REAL, result TEXT, PRIMARY KEY(audience, n));      -- tests of the new score (growth.examine), n = clips
CREATE TABLE IF NOT EXISTS changes(             -- what Clipper tried when the goal was missed (levels.py)
  id INTEGER PRIMARY KEY AUTOINCREMENT, level INTEGER, kind TEXT, detail TEXT, text TEXT, started REAL, ended REAL,
  state TEXT, result TEXT NOT NULL DEFAULT '');    -- state: on (being measured) | kept | undone | done (nothing to measure) | fault | met
"""
# posts that count for the daily number and the gap: running ones, and ones cut off by a restart, may be on the channel too
COUNTED = "(status IN ('posted','posting') OR (status='failed' AND error LIKE 'interrupted%'))"
POST_WALL = "COALESCE(posted_wall, created_wall)"
INTERRUPTED = "interrupted: check your channel first, this video may already be there"      # COUNTED looks for the first word
# which seconds of a stream a clip shows, as wall times: ai_json.at of a single clip, ai_json.story.parts of a story (story.py)
_JSON = "CASE WHEN json_valid(c.ai_json) THEN c.ai_json ELSE '{}' END"
_KEY = "COALESCE(NULLIF(c.stream_key,''), c.channel, '')"
SPANS_VIEW = f"""CREATE VIEW IF NOT EXISTS clip_spans AS
  SELECT c.id AS id, CASE WHEN {_KEY} LIKE 'vod-%' THEN substr({_KEY},5) ELSE {_KEY} END AS key, 0 AS story,
         json_extract({_JSON},'$.at') AS a, json_extract({_JSON},'$.at') + COALESCE(c.duration,0) AS b, c.status IN ('uploading','uploaded') AS up
    FROM clips c WHERE c.id NOT LIKE '%-story' AND json_extract({_JSON},'$.at') IS NOT NULL
  UNION ALL
  SELECT c.id, CASE WHEN {_KEY} LIKE 'vod-%' THEN substr({_KEY},5) ELSE {_KEY} END, 1, json_extract(p.value,'$.at'),
         json_extract(p.value,'$.at') + json_extract(p.value,'$.dur'), c.status IN ('uploading','uploaded')
    FROM clips c, json_each({_JSON},'$.story.parts') p WHERE c.id LIKE '%-story'"""
# a story and another clip with more than 2 seconds of the same moment, which is posted, on its way or queued, or is a later part of
# a story whose part 1 went out (series.py). One "?": the clip id
SAME_MOMENT = ("EXISTS (SELECT 1 FROM clip_spans x JOIN clip_spans y ON y.key=x.key AND y.id!=x.id AND (x.story OR y.story) "
               "AND min(x.b,y.b)-max(x.a,y.a)>2 WHERE x.id=? AND (y.up OR EXISTS (SELECT 1 FROM posts WHERE clip_id=y.id "
               f"AND (status='queued' OR {COUNTED})) OR EXISTS (SELECT 1 FROM clips c JOIN posts f ON f.clip_id=json_extract({_JSON},'$.story.series.ids[0]') "
               "WHERE c.id=y.id AND c.status='pending' AND (f.status IN ('posting','posted') OR f.status='failed' AND f.error LIKE 'interrupted%'))))")
NOT_POSTING = "NOT EXISTS (SELECT 1 FROM posts WHERE clip_id=clips.id AND status='posting')"
POST_STATUSES = ("queued", "posting", "posted", "failed", "skipped")
STATUSES = ("pending", "uploading", "uploaded", "failed", "rejected", "skipped")


# a row whose video, post link or decision of the user would be lost if a new clip with the same id took its place
# (rejected without an error, or deleted: also from before the column "touched")
KEPT = ("(status IN ('uploaded','uploading') OR COALESCE(video_id,'')!='' OR COALESCE(ig_status,'') IN ('posting','posted') "
        "OR COALESCE(touched,0)=1 OR (status='rejected' AND COALESCE(error,'')='') OR (video_bytes IS NOT NULL AND path='') "
        "OR (saved_wall IS NOT NULL AND path!='') OR EXISTS (SELECT 1 FROM posts WHERE clip_id=clips.id "
        "AND status IN ('queued','posting','posted')))")


def may_be_there(p: dict) -> bool:
    """COUNTED for one row: the video is on the channel, on its way, or perhaps there."""
    return p["status"] in ("posted", "posting") or p["status"] == "failed" and str(p.get("error") or "").startswith("interrupted")


class ClipKept(RuntimeError):
    """add_clip found a clip with this id that is posted, saved or changed by the user, and left it alone."""


class Store:
    def __init__(self, path: Path):
        self.path = str(path)
        self.lock = threading.Lock()
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute(SCHEMA)
            c.execute(POSTS_SCHEMA)
            c.executescript(GAMEPLAY_SCHEMA + RESULTS_SCHEMA)
            c.execute("CREATE INDEX IF NOT EXISTS posts_acct ON posts(account_id, status, posted_wall)")
            have = {(t, r["name"]) for t in ("clips", "posts", "gameplay_sources", "gameplay_pieces") for r in c.execute(f"PRAGMA table_info({t})")}
            for table, name, typ in [("clips", *x) for x in NEW_COLS] + [("posts", *x) for x in NEW_POST_COLS] + GAMEPLAY_COLS:  # databases of older versions
                if (table, name) not in have:
                    try:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ}")
                    except sqlite3.OperationalError as e:      # the watcher and the page start together
                        if "duplicate column" not in str(e):
                            raise
            c.execute(SPANS_VIEW)

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    @contextlib.contextmanager
    def copy(self):
        """A copy in memory, to try out what would happen. One at a time: growth.py keeps its answers under the name of the file."""
        with _copying:
            c = _Copy(self)
            try:
                yield c
            finally:
                c.base.close()

    def _run(self, sql, args=(), fetch=None):
        with self.lock:
            c = self._conn()
            try:
                cur = c.execute(sql, args)
                res = cur.fetchall() if fetch == "all" else cur.fetchone() if fetch == "one" else None
                c.commit()
                return res
            finally:
                c.close()

    def add_clip(self, id, channel, path, thumb, title, description, spike, status="pending",
                 created_wall=None, error=None, **extra):
        cols = {"id": id, "channel": channel, "created_wall": created_wall or time.time(), "path": str(path),
                "thumb": str(thumb), "title": title, "description": description, "status": status,
                "spike_json": json.dumps(spike, default=str), "error": error}
        allowed = {n for n, _ in NEW_COLS}
        cols.update({k: v for k, v in extra.items() if k in allowed})
        names = ",".join(cols)
        if not self._changed(f"INSERT OR REPLACE INTO clips({names}) SELECT {','.join('?' * len(cols))} WHERE NOT EXISTS "
                             f"(SELECT 1 FROM clips WHERE id=? AND ({KEPT} OR (?='' AND path!='')))",
                             (*cols.values(), id, cols["path"])):
            raise ClipKept(f"{id} is already posted, saved or changed by you: the new version was not stored")

    def kept(self, id) -> bool:
        """True when add_clip would refuse a new video for this id. Ask before rendering."""
        return self._run(f"SELECT 1 FROM clips WHERE id=? AND {KEPT}", (id,), "one") is not None

    def get(self, id):
        r = self._run("SELECT * FROM clips WHERE id=?", (id,), "one")
        return dict(r) if r else None

    def list(self, status=None):
        if status:
            rows = self._run("SELECT * FROM clips WHERE status=? ORDER BY created_wall", (status,), "all")
        else:
            rows = self._run("SELECT * FROM clips ORDER BY created_wall", (), "all")
        return [dict(r) for r in rows]

    def set_status(self, id, status, error=None):
        assert status in STATUSES
        self._run("UPDATE clips SET status=?, error=? WHERE id=?", (status, error, id))

    def set_video(self, id, old: str, new: str, idle: bool = True, **cols) -> bool:
        """Change where a clip's video is, only if it is still at `old`. idle: and only while the clip is posted or
        rejected and no account is posting it, checked in the same statement so a post cannot slip in between."""
        assert set(cols) <= {"saved_wall", "video_bytes"}
        sql = f"UPDATE clips SET path=?{''.join(f', {k}=?' for k in cols)} WHERE id=? AND path=?"
        if idle:
            sql += (" AND status IN ('uploaded','rejected') AND COALESCE(ig_status,'')!='posting' AND NOT EXISTS "
                    "(SELECT 1 FROM posts WHERE clip_id=clips.id AND status IN ('queued','posting'))")
        return self._changed(sql, (new, *cols.values(), id, old))

    def restore(self, id) -> bool:
        """Back to the queue, unless the video was deleted a moment ago."""
        return self._changed("UPDATE clips SET status='pending', error=NULL, touched=1 WHERE id=? AND path!='' "
                             "AND status IN ('rejected','failed')", (id,))

    def reject(self, id) -> bool:
        """The user does not want this clip. Also takes back posts that still wait. False while it is being posted."""
        with self.lock:
            c = self._conn()
            try:
                ok = c.execute("UPDATE clips SET status='rejected', error=NULL, touched=1, auto_post=NULL WHERE id=? AND status IN ('pending','failed') "
                               f"AND {NOT_POSTING}", (id,)).rowcount == 1
                if ok:
                    c.execute("DELETE FROM posts WHERE clip_id=? AND status='queued'", (id,))
                c.commit()
                return ok
            finally:
                c.close()

    def edit_text(self, id, title: str, description: str) -> bool:
        """Save the user's title and description. False while the clip is being posted, unless nothing changes."""
        same = "(title IS :t AND COALESCE(description,'')=:d)"
        return self._changed(f"UPDATE clips SET touched=CASE WHEN {same} THEN touched ELSE 1 END, title=:t, description=:d "
                             f"WHERE id=:id AND ({same} OR {NOT_POSTING})", {"t": title, "d": description, "id": id})

    def set_thumb_words(self, id, words: str, v: int):
        """After thumb.jpg was drawn again: only these two fields, the rest of ai_json stays as it is."""
        self._run("UPDATE clips SET ai_json=json_set(ai_json,'$.thumb.words',?,'$.thumb.v',?) WHERE id=? AND json_valid(ai_json)", (words, v, id))

    def moments(self, key: str, job_id: str) -> list[dict]:
        """Clips of this streamer that a past-stream job must not make again: what this job made before, and what is kept."""
        rows = self._run("SELECT id, status, error, spike_json, vod_job FROM clips WHERE stream_key IN (?,?) AND "
                         f"((vod_job=? AND status!='failed') OR status='pending' OR {KEPT})", (key, key.removeprefix("vod-"), job_id), "all")
        return [dict(r) for r in rows]

    def _changed(self, sql, args) -> bool:
        with self.lock:
            c = self._conn()
            try:
                n = c.execute(sql, args).rowcount
                c.commit()
                return n == 1
            finally:
                c.close()

    def mark_uploaded(self, id, video_id, url, channel: str = "main"):
        self._run("UPDATE clips SET status='uploaded', video_id=?, url=?, uploaded_wall=?, error=NULL, yt_channel=? "
                  "WHERE id=?", (video_id, url, time.time(), channel, id))

    def set_ai_json(self, id, ai_json: str):
        self._run("UPDATE clips SET ai_json=? WHERE id=?", (ai_json, id))

    # ---------------------------------------------------------------- past-stream (VOD) clips
    def mark_vod(self, id, job_id: str):
        """Tag a clip as cut from a VOD job (live clips keep origin NULL)."""
        self._run("UPDATE clips SET origin='vod', vod_job=? WHERE id=?", (job_id, id))

    def list_vod(self, job_id: str | None = None):
        if job_id:
            rows = self._run("SELECT * FROM clips WHERE origin='vod' AND vod_job=? ORDER BY created_wall",
                             (job_id,), "all")
        else:
            rows = self._run("SELECT * FROM clips WHERE origin='vod' ORDER BY created_wall", (), "all")
        return [dict(r) for r in rows]

    def reset_stuck_uploading(self):
        self._run("UPDATE clips SET status='pending' WHERE status='uploading'")


    # ---------------------------------------------------------------- Instagram (independent of the YouTube status)
    def claim_ig(self, id) -> bool:
        """Atomically mark a clip ig_status='posting'. False if it is already posting or posted."""
        with self.lock:
            c = self._conn()
            try:
                cur = c.execute("UPDATE clips SET ig_status='posting', ig_error=NULL WHERE id=? "
                                "AND COALESCE(ig_status,'') NOT IN ('posting','posted')", (id,))
                c.commit()
                return cur.rowcount == 1
            finally:
                c.close()

    def mark_ig_posted(self, id, media_id, url):
        self._run("UPDATE clips SET ig_status='posted', ig_media_id=?, ig_url=?, ig_posted_wall=?, ig_error=NULL "
                  "WHERE id=?", (media_id, url, time.time(), id))

    def mark_ig_failed(self, id, error):
        self._run("UPDATE clips SET ig_status='failed', ig_error=? WHERE id=?", (str(error)[:500], id))

    def clear_ig(self, id, error=None):
        """Back to 'not on Instagram' (for example after a rate limit); optionally keep a note."""
        self._run("UPDATE clips SET ig_status=NULL, ig_error=? WHERE id=?", (error, id))

    def ig_posts_since(self, wall) -> int:
        r = self._run("SELECT COUNT(*) n FROM clips WHERE ig_status='posted' AND ig_posted_wall>=?", (wall,), "one")
        return r["n"]

    def ig_by_stream_since(self, wall) -> dict:
        rows = self._run("SELECT COALESCE(stream_key, channel) k, COUNT(*) n FROM clips "
                         "WHERE ig_status='posted' AND ig_posted_wall>=? GROUP BY k", (wall,), "all")
        return {r["k"]: r["n"] for r in rows}

    def last_ig_wall(self):
        r = self._run("SELECT MAX(ig_posted_wall) m FROM clips WHERE ig_status='posted'", (), "one")
        return r["m"]

    def list_ig_candidates(self):
        """Clips that could still go to Instagram: queued or already on YouTube, not posted / posting there."""
        rows = self._run("SELECT * FROM clips WHERE status IN ('pending','uploaded') "
                         "AND COALESCE(ig_status,'') NOT IN ('posted','posting') ORDER BY created_wall", (), "all")
        return [dict(r) for r in rows]

    def reset_stuck_ig(self):
        self._run("UPDATE clips SET ig_status=NULL WHERE ig_status='posting'")


    # ---------------------------------------------------------------- posts: one row per (clip, account)
    def part_waits(self, clip_id, account_id, now: float, manual: bool, c=None) -> str:
        """Why a part of a story (series.py) must not go out on this account now, "" = it may, and for every other clip. The claims ask it
        in the same transaction. Part 1 needs all parts to be there and good. A later part needs the one before on this channel, and by
        itself also the gap and good parts after it. By hand the user may skip the gap, or go on when part 1 is perhaps there."""
        if not str(clip_id).endswith("-story"):
            return ""
        if c is None:
            with self.lock:
                c = self._conn()
                try:
                    return self.part_waits(clip_id, account_id, now, manual, c)
                finally:
                    c.close()

        def entry(i, what):
            r = c.execute(f"SELECT status, json_extract({_JSON},'$.{what}') v FROM clips c WHERE id=?", (i,)).fetchone()
            return r and (r["status"], r["v"])
        s = json.loads((entry(clip_id, "story.series") or ("", None))[1] or "null")
        if not s:
            return ""
        ids, n = s["ids"], s["n"]
        if n > 1:
            p = c.execute("SELECT status, error, posted_wall FROM posts WHERE clip_id=? AND account_id=?", (ids[n - 2], account_id)).fetchone()
            if not p or p["status"] != "posted" and not (manual and p["status"] == "failed" and may_be_there(dict(p))):
                return f"part {n - 1} of this story is not on this channel yet"
            lost = 0 if manual else next((k for k, i in enumerate(ids[:n - 1], 1) if c.execute(
                "SELECT 1 FROM posts WHERE clip_id=? AND account_id=? AND json_extract(features,'$.gone.n')>1", (i, account_id)).fetchone()), 0)
            if lost:                # growth._gone: YouTube said twice that it is not there
                return f"part {lost} of this story is not on YouTube any more"
            if not manual and now < (p["posted_wall"] or 0) + s["gap"]:
                return f"it follows {s['gap'] / 3600:.0f} hours after part {n - 1}"
        for k, i in enumerate(ids[n - 1:], n) if n == 1 or not manual else ():
            r = entry(i, "check.why")
            if not r or r[0] not in ("pending", "uploading", "uploaded") or r[1]:
                return f"part {k} of this story is " + ("missing" if not r else "not good" if r[1] else "not in the queue")
            if k > n and c.execute(f"SELECT 1 WHERE {SAME_MOMENT}", (i,)).fetchone():
                return f"part {k} of this story shows a moment that is posted in another video"
        return ""

    def _claim(self, sql, args, clip_id, account_id, now: float, manual: bool) -> bool:
        with self.lock:
            c = self._conn()
            try:
                c.execute("BEGIN IMMEDIATE")            # the order of the parts and the claim are one step for every process
                n = 0 if self.part_waits(clip_id, account_id, now, manual, c) else c.execute(sql, args).rowcount
                c.commit()
                return n == 1
            finally:
                c.close()

    def claim_post(self, clip_id, account_id, platform, manual: bool = False, waiting: bool = False) -> float | None:
        """Atomically move (clip, account) to 'posting': INSERT a new row, or UPDATE one that is queued / failed /
        skipped. None when it is already posting or posted (so two workers can never post the same clip twice), else the
        time in created_wall: post_one asks with it whether the claim is still ours. waiting: only one that is still queued,
        not one that the user's Stop has taken back meanwhile."""
        now = time.time()
        return now if self._claim(
            "INSERT INTO posts(clip_id, account_id, platform, status, manual, created_wall, attempts) "
            f"SELECT ?,?,?, 'posting', ?, ?, 1 WHERE NOT {SAME_MOMENT} "
            "AND (NOT ? OR EXISTS (SELECT 1 FROM posts WHERE clip_id=? AND account_id=? AND status='queued')) "      # Reject took the row away
            "ON CONFLICT(clip_id, account_id) DO UPDATE SET status='posting', error=NULL, "
            "manual=excluded.manual, attempts=COALESCE(attempts,0)+1, created_wall=excluded.created_wall "
            "WHERE posts.status='queued' OR posts.status IN ('failed','skipped') AND NOT ?",
            (clip_id, account_id, platform, 1 if manual else 0, now, clip_id, waiting, clip_id, account_id, waiting), clip_id, account_id, now, manual) else None

    def refuse_once(self, clip_id, account_id, platform, answer: str):
        """YouTube said no to this clip with a 403, which can also mean the channel: keep it aside (status "skipped") until
        another clip shows which it was."""
        self._run("INSERT OR IGNORE INTO posts(clip_id, account_id, platform, status, manual, error, created_wall, attempts) "
                  "VALUES(?,?,?, 'skipped', 0, ?, ?, 1)", (clip_id, account_id, platform, answer, time.time()))

    def refused_once(self, account_id) -> list[dict]:
        return [dict(r) for r in self._run("SELECT p.* FROM posts p JOIN clips c ON c.id=p.clip_id WHERE p.account_id=? AND p.status='skipped' "
                                           "AND c.status='pending'", (account_id,), "all")]

    def forget_refused(self, account_id):
        self._run("DELETE FROM posts WHERE account_id=? AND status='skipped'", (account_id,))

    def claim_auto(self, clip_id, account_id, platform, cap: int, gap_s: float, now: float, once: bool = True) -> float | None:
        """claim_post for an automatic post: only a waiting clip that was never tried on this account, and only while the
        daily number and the smallest gap allow it. once: and only if no other account of the platform has it. One statement, so two processes cannot go over the limits together."""
        return now if self._claim(
            "INSERT INTO posts(clip_id, account_id, platform, status, manual, created_wall, attempts) "
            "SELECT ?,?,?, 'posting', 0, ?, 1 WHERE EXISTS (SELECT 1 FROM clips WHERE id=? AND status='pending') "
            "AND NOT (? AND EXISTS (SELECT 1 FROM posts WHERE clip_id=? AND platform=? AND "
            f"{COUNTED})) AND (SELECT COUNT(*) FROM posts WHERE account_id=? AND manual=0 AND {COUNTED} AND {POST_WALL}>?) < ? "
            f"AND NOT EXISTS (SELECT 1 FROM posts WHERE account_id=? AND {COUNTED} AND {POST_WALL}>?) "
            f"AND NOT {SAME_MOMENT} ON CONFLICT(clip_id, account_id) DO NOTHING",
            (clip_id, account_id, platform, now, clip_id, once, clip_id, platform, account_id, now - 86400, cap, account_id, now - gap_s, clip_id),
            clip_id, account_id, now, False) else None

    def same_moment(self, clip_id) -> bool:
        """Is a moment of this clip posted or queued in another video? The claims ask it themselves; this is for telling the user."""
        return self._run(f"SELECT 1 WHERE {SAME_MOMENT}", (clip_id,), "one") is not None

    def queue_post(self, clip_id, account_id, platform, manual: bool = True) -> bool:
        """Leave a post for the running clipper's account worker (manual posts jump the queue). False if the row
        is already queued, posting or posted."""
        now = time.time()
        return self._claim(
            "INSERT INTO posts(clip_id, account_id, platform, status, manual, created_wall, attempts) "
            f"SELECT ?,?,?, 'queued', ?, ?, 0 WHERE NOT {SAME_MOMENT} "
            "ON CONFLICT(clip_id, account_id) DO UPDATE SET status='queued', error=NULL, manual=excluded.manual, created_wall=excluded.created_wall "
            "WHERE posts.status IN ('failed','skipped')",
            (clip_id, account_id, platform, 1 if manual else 0, now, clip_id), clip_id, account_id, now, manual)

    def release_post(self, clip_id, account_id, requeue: bool = False, note: str | None = None):
        """Undo a claim without counting it as a failure (rate limit / quota): back to 'queued' for a manual post (not when
        take_back wrote its error on it meanwhile), else the row is removed so auto posting can pick the clip again later."""
        if requeue:
            self._run("UPDATE posts SET status=CASE WHEN error IS NULL THEN 'queued' ELSE 'failed' END, error=COALESCE(error,?) WHERE clip_id=? AND account_id=? AND status='posting'",
                      (note, clip_id, account_id))
        else:
            self._run("DELETE FROM posts WHERE clip_id=? AND account_id=? AND status='posting'", (clip_id, account_id))

    def mark_post_done(self, clip_id, account_id, remote_id, url, legacy_channel: str | None = None):
        """Record a successful post and keep the old clip columns (status, video_id/url, ig_*) in step."""
        with self.lock:
            c = self._conn()
            try:
                self._done(c, clip_id, account_id, remote_id, url, legacy_channel)
                c.commit()
            finally:
                c.close()

    @staticmethod
    def _done(c, clip_id, account_id, remote_id, url, legacy_channel):
        now = time.time()
        c.execute("UPDATE posts SET status='posted', remote_id=?, url=?, error=NULL, posted_wall=? "
                  "WHERE clip_id=? AND account_id=?", (remote_id, url, now, clip_id, account_id))
        c.execute("UPDATE posts SET thumb='wait', thumb_next=?, thumb_tries=0 WHERE clip_id=? AND account_id=? AND platform='youtube' AND EXISTS "
                  f"(SELECT 1 FROM clips c WHERE c.id=clip_id AND json_extract({_JSON},'$.thumb') IS NOT NULL)", (now + 60, clip_id, account_id))
        row = c.execute("SELECT platform FROM posts WHERE clip_id=? AND account_id=?",
                        (clip_id, account_id)).fetchone()
        clip = c.execute("SELECT video_id, ig_status, uploaded_wall FROM clips WHERE id=?", (clip_id,)).fetchone()
        if row and clip:
            if row["platform"] == "youtube" and not clip["video_id"]:
                c.execute("UPDATE clips SET video_id=?, url=?, uploaded_wall=?, yt_channel=COALESCE(?, yt_channel) "
                          "WHERE id=?", (remote_id, url, now, legacy_channel, clip_id))
            elif row["platform"] == "instagram" and clip["ig_status"] != "posted":
                c.execute("UPDATE clips SET ig_status='posted', ig_media_id=?, ig_url=?, ig_posted_wall=?, "
                          "ig_error=NULL WHERE id=?", (remote_id, url, now, clip_id))
            c.execute("UPDATE clips SET status='uploaded', error=NULL, uploaded_wall=COALESCE(uploaded_wall, ?) "
                      "WHERE id=? AND status IN ('pending','uploading','failed','rejected')", (now, clip_id))

    def thumb_due(self, account_id, now) -> dict | None:
        """The oldest posted video that still needs its thumbnail and may be tried now."""
        r = self._run("SELECT * FROM posts WHERE account_id=? AND status='posted' AND thumb IN ('wait','sending') AND thumb_next<=? "
                      "ORDER BY posted_wall LIMIT 1", (account_id, now), "one")
        return dict(r) if r else None

    def thumbs_missing(self, account_id, since, waiting: bool = False) -> int:
        """Videos posted since then without our thumbnail: refused, or (waiting) not taken yet."""
        what = "thumb IN ('wait','sending')" if waiting else "(thumb LIKE 'refused: %' OR thumb LIKE 'not set: %')"
        return self._run(f"SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND posted_wall>? AND {what}", (account_id, since), "one")[0]

    def set_thumb(self, post: dict, state: str, again: float | None = None) -> bool:
        """Only while the row is still as it was read, so two processes never send the same picture. again: when to try next."""
        return self._changed("UPDATE posts SET thumb=?, thumb_next=?, thumb_tries=COALESCE(thumb_tries,0)+? WHERE clip_id=? AND account_id=? "
                             "AND remote_id=? AND thumb=? AND thumb_next IS ?",
                             (state[:200], again, state == "sending", post["clip_id"], post["account_id"], post["remote_id"], post["thumb"], post["thumb_next"]))

    def mark_post_failed(self, clip_id, account_id, error):
        err = str(error)[:500]
        with self.lock:
            c = self._conn()
            try:
                c.execute("UPDATE posts SET status='failed', error=? WHERE clip_id=? AND account_id=?",
                          (err, clip_id, account_id))
                row = c.execute("SELECT platform FROM posts WHERE clip_id=? AND account_id=?",
                                (clip_id, account_id)).fetchone()
                if row and row["platform"] == "instagram":
                    c.execute("UPDATE clips SET ig_status='failed', ig_error=? WHERE id=? AND COALESCE(ig_status,'')!='posted'",
                              (err, clip_id))
                elif row:
                    c.execute("UPDATE clips SET error=? WHERE id=? AND status IN ('pending','failed','rejected')",
                              (err, clip_id))
                c.commit()
            finally:
                c.close()

    def mirror_ig_posting(self, clip_id):
        """Old clip column: ig_status='posting' while an Instagram post is running (the page follows it)."""
        self._run("UPDATE clips SET ig_status='posting', ig_error=NULL WHERE id=? AND COALESCE(ig_status,'')!='posted'",
                  (clip_id,))

    def clear_ig_mirror(self, clip_id, note=None):
        self._run("UPDATE clips SET ig_status=NULL, ig_error=? WHERE id=? AND ig_status='posting'", (note, clip_id))

    def posts_for_clip(self, clip_id) -> list[dict]:
        rows = self._run("SELECT * FROM posts WHERE clip_id=? ORDER BY created_wall", (clip_id,), "all")
        return [dict(r) for r in rows]

    def posts_for_clips(self, clip_ids) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        ids = list(clip_ids)
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            rows = self._run(f"SELECT * FROM posts WHERE clip_id IN ({','.join('?' * len(part))}) ORDER BY created_wall",
                             tuple(part), "all")
            for r in rows:
                out.setdefault(r["clip_id"], []).append(dict(r))
        return out

    def get_post(self, clip_id, account_id) -> dict | None:
        r = self._run("SELECT * FROM posts WHERE clip_id=? AND account_id=?", (clip_id, account_id), "one")
        return dict(r) if r else None

    def posts_since(self, account_id, wall, auto: bool = False) -> int:
        return len(self.post_walls(account_id, wall, auto))

    def post_walls(self, account_id, wall, auto: bool = False) -> list[float]:
        """Times of the counted posts after `wall`, newest first. auto = without the ones the user sent: they take no place of the daily number."""
        rows = self._run(f"SELECT {POST_WALL} w FROM posts WHERE account_id=? AND {COUNTED} AND {POST_WALL}>? AND NOT (? AND manual=1) ORDER BY w DESC",
                         (account_id, wall, auto), "all")
        return [r["w"] for r in rows]

    def posts_by_stream_since(self, account_id, wall, auto: bool = False) -> dict:
        """Counted posts per streamer. A past stream (key "vod-...") counts for the same streamer as a live one."""
        rows = self._run("SELECT COALESCE(c.stream_key, c.channel) k, COUNT(*) n FROM "
                         f"(SELECT clip_id FROM posts WHERE account_id=? AND {COUNTED} AND {POST_WALL}>? AND NOT (? AND manual=1)) p "
                         "JOIN clips c ON c.id=p.clip_id GROUP BY k", (account_id, wall, auto), "all")
        out: dict = {}
        for r in rows:
            k = str(r["k"] or "").removeprefix("vod-")
            out[k] = out.get(k, 0) + r["n"]
        return out

    def last_post(self, account_id) -> dict | None:
        """{wall, clip, key} of the newest counted post; key = the clip's stream key."""
        r = self._run(f"SELECT {POST_WALL} wall, clip_id clip, (SELECT COALESCE(stream_key, channel) FROM clips WHERE id=clip_id) key "
                      f"FROM posts WHERE account_id=? AND {COUNTED} ORDER BY wall DESC LIMIT 1", (account_id,), "one")
        return dict(r) if r else None

    def first_post_wall(self, account_id):
        r = self._run("SELECT MIN(posted_wall) m FROM posts WHERE account_id=? AND status='posted'", (account_id,), "one")
        return r["m"]

    def platform_posted(self, clip_id, platform) -> bool:
        r = self._run("SELECT 1 FROM posts WHERE clip_id=? AND platform=? AND status IN ('posted','posting') LIMIT 1",
                      (clip_id, platform), "one")
        return r is not None

    def posting(self) -> list[dict]:
        return [dict(r) for r in self._run("SELECT * FROM posts WHERE status='posting'", (), "all")]

    def reset_stuck_posts(self, post: dict | None = None) -> int:
        """Posts whose upload is not running any more: mark failed (manual retry) and clear the IG mirror. post = only this row, and
        only while it is still the same try; None = every row, when nothing else can be running."""
        only, args = ("", ()) if post is None else (" AND clip_id=? AND account_id=? AND created_wall=?", (post["clip_id"], post["account_id"], post["created_wall"]))
        with self.lock:
            c = self._conn()
            try:
                ids = [r["clip_id"] for r in c.execute("SELECT clip_id FROM posts WHERE status='posting' AND platform='instagram'" + only, args)]
                cur = c.execute("UPDATE posts SET status='failed', error=? WHERE status='posting'" + only, (INTERRUPTED, *args))
                for cid in ids:
                    c.execute("UPDATE clips SET ig_status='failed', ig_error='interrupted' WHERE id=? AND ig_status='posting'", (cid,))
                c.commit()
                return cur.rowcount
            finally:
                c.close()

    def too_old(self, before: float, error: str) -> list[dict]:
        """Clips that waited since before that time go to Skipped. Not stories (their parts belong together), not imports, nothing that is
        queued, on its way or perhaps on a channel already, and never what the user restored, edited, checked or posted by hand. Returns them
        as they were, with the place of their video."""
        out, mine = [], (f"COALESCE(touched,0)=0 AND json_extract({_JSON.replace('c.', 'clips.')},'$.audience.checked') IS NULL "
                         f"AND NOT EXISTS (SELECT 1 FROM posts WHERE clip_id=clips.id AND (manual=1 OR status='queued' OR {COUNTED}))")
        for c in self._run(f"SELECT id, path FROM clips WHERE status='pending' AND created_wall<? AND COALESCE(origin,'')!='tiktok' AND id NOT LIKE '%-story' AND {mine}", (before,), "all"):
            with self.lock:
                x = self._conn()
                try:
                    if x.execute(f"UPDATE clips SET status='skipped', error=?, path='' WHERE id=? AND status='pending' AND {mine}", (error, c["id"])).rowcount:
                        out.append(dict(c))
                    x.commit()
                finally:
                    x.close()
        return out

    def unclear(self, account_id: str | None = None) -> list[dict]:
        """Uploads that ended without an answer, of clips that still wait: the video may be on the channel. The user or the channel's own list
        has to say so."""
        return [dict(r) for r in self._run("SELECT p.clip_id, p.account_id, p.platform, p.created_wall, c.title FROM posts p JOIN clips c ON c.id=p.clip_id "
                                           "WHERE p.status='failed' AND p.error LIKE 'interrupted%' AND c.status!='rejected'" + (" AND p.account_id=?" if account_id else "")
                                           + " ORDER BY p.created_wall DESC", (account_id,) if account_id else (), "all")]

    def has_video(self, remote_id: str) -> bool:
        return self._run("SELECT 1 FROM posts WHERE remote_id=? LIMIT 1", (remote_id,), "one") is not None

    def is_there(self, clip_id, account_id, remote_id: str = "", url: str = "", legacy_channel: str | None = None) -> bool:
        """An upload without an answer did arrive: posted, at the time of that upload. False when it is not in that state any more."""
        with self.lock:
            c = self._conn()
            try:
                ok = c.execute("UPDATE posts SET status='posted' WHERE clip_id=? AND account_id=? AND status='failed' AND error LIKE 'interrupted%'", (clip_id, account_id)).rowcount
                if ok:
                    self._done(c, clip_id, account_id, remote_id, url, legacy_channel)
                    c.execute("UPDATE posts SET posted_wall=created_wall, thumb=CASE WHEN remote_id='' THEN NULL ELSE thumb END WHERE clip_id=? AND account_id=?", (clip_id, account_id))
                c.commit()
                return bool(ok)
            finally:
                c.close()

    def take_back(self, before: float, error: str):
        """Posts by hand that were asked for before that time and have not begun. "failed", not removed: then no automatic post takes the clip.
        One that is on its way only gets the error: when it comes back unsent, it is not sent later (release_post, posting._post_one)."""
        self._run("UPDATE posts SET status=CASE status WHEN 'queued' THEN 'failed' ELSE status END, error=? "
                  "WHERE (status='queued' OR status='posting' AND manual=1) AND created_wall<?", (error, before))

    def queued_manual(self, account_id) -> list[dict]:
        rows = self._run("SELECT * FROM posts WHERE account_id=? AND status='queued' AND manual=1 ORDER BY created_wall",
                         (account_id,), "all")
        return [dict(r) for r in rows]

    def backfill_post(self, clip_id, account_id, platform, remote_id, url, posted_wall) -> bool:
        """Migration: insert an already-posted row unless the pair exists. True when inserted."""
        with self.lock:
            c = self._conn()
            try:
                cur = c.execute("INSERT OR IGNORE INTO posts(clip_id, account_id, platform, status, manual, remote_id, url, "
                                "created_wall, posted_wall, attempts) VALUES(?,?,?,'posted',0,?,?,?,?,1)",
                                (clip_id, account_id, platform, remote_id, url, posted_wall, posted_wall))
                c.commit()
                return cur.rowcount == 1
            finally:
                c.close()

    def clips_with_post_on(self, kind: str) -> list[dict]:
        """Migration: clips already posted by the old code. kind: 'youtube' or 'instagram'."""
        if kind == "youtube":
            rows = self._run("SELECT * FROM clips WHERE video_id IS NOT NULL AND video_id!=''", (), "all")
        else:
            rows = self._run("SELECT * FROM clips WHERE ig_media_id IS NOT NULL AND ig_media_id!=''", (), "all")
        return [dict(r) for r in rows]

    def clip_platform_has_post(self, clip_id, platform) -> bool:
        r = self._run("SELECT 1 FROM posts WHERE clip_id=? AND platform=? LIMIT 1", (clip_id, platform), "one")
        return r is not None

    def drop_queued(self, clip_id, account_id):
        self._run("DELETE FROM posts WHERE clip_id=? AND account_id=? AND status='queued'", (clip_id, account_id))


_copying = threading.Lock()


class _Copy(Store):
    def __init__(self, store: Store):
        self.path, self.lock = "file:copy?mode=memory&cache=shared", threading.Lock()
        self.base = self._conn()                # the copy lives as long as this connection
        with contextlib.closing(store._conn()) as c:
            c.backup(self.base)

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30, uri=True)
        c.row_factory = sqlite3.Row
        return c

    def played(self, clip_id, account_id, platform, at: float, manual: bool = False) -> None:
        """As if this clip had gone out at that time."""
        self._run("INSERT OR REPLACE INTO posts(clip_id, account_id, platform, status, manual, created_wall, posted_wall, attempts) VALUES(?,?,?,'posted',?,?,?,1)",
                  (clip_id, account_id, platform, int(manual), at, at))
        self._run("UPDATE clips SET status='uploaded', uploaded_wall=? WHERE id=?", (at, clip_id))
