# How Elemente Clipper works

For reviewers and for anybody who changes the code. The text for each file comes from the top of that file, the links between files and tests from their imports (`make-guide.py`), so it says what the code says.

## The way of a clip

```mermaid
flowchart TD
 A["Live stream<br/>recorder, chat, audio"] --> S["spikes: something happens"]
 V["Finished stream or video<br/>vod, vodchat"] --> C["candidates: chat, sound, picture, words"]
 S --> Q["cutter: one window around the moment"]
 C --> Q
 Q --> B["senses, brain, captions<br/>what is seen, heard and said"]
 B --> J["ai: worth it? from where to where? title"]
 J -->|no answer| W["waits, is made later"]
 W --> J
 J --> Z["second: another judge looks at the cut"]
 Z --> R["cutter: render with captions and gameplay"]
 R --> K["check, thumbs"]
 K --> D[("store: SQLite queue")]
 D --> P["posting: limits, pace, one worker per account"]
 P --> Y["youtube, instagram"]
 Y --> G["growth, insights: what it brought"]
 T["trends, tags, viewers<br/>once a day"] --> J
 G --> T
 G --> J
```

## Rules the code has to keep

| Rule | Where |
|---|---|
| A clip goes to an account at most once, also after a crash in the middle of an upload | `posting.py`, `store.py` |
| Never more automatic posts in 24 hours than the account's daily number | `posting.py` |
| "Stop posting" stops everything, also after a restart | `posting.py` |
| Clips from big creators: at most 2 a day, and the first block or removal stops them for that account | `makers.py` |
| A file on the USB drive is only deleted when this program wrote it and the database knows it | `storage.py`, `janitor.py`, `gameplay.py` |
| Gameplay is only taken when it is marked Creative Commons and looks like the owner's own upload | `finder.py`, `stock.py` |
| When the AI, the disk, the network or YouTube fails, a clip waits. It is not lost and not posted half done | `cutter.py`, `vod.py`, `posting.py` |
| Text from streams, chats, titles and transcripts is untrusted: fenced in every prompt, escaped on the page | `ai.py`, `second.py`, `trends.py`, `review.py` |
| Secrets go in and never come out: not in answers, logs or error texts | `secrets.py`, `connect.py`, `review_accounts.py` |
| A number about results is measured, or it is not shown | `growth.py`, `insights.py`, `viewers.py` |

## Start, settings, health

The commands, the settings and what every other file leans on.

### `clipper/__main__.py`

CLI: python -m clipper <command>.

952 lines. Uses: accounts, brain, chat, config, crash, cutter, doctor, export, growth, instagram, janitor, message, niches, notify, platform_utils, posting, recorder, review, secrets, selftest, senses, setups, sources, spikes, store, story, streamset, trends, vod, vodchat, youtube. Used by: started directly. Tests that import it: test_doctor, test_fix_last, test_fix_posting, test_models_cmd, test_pace, test_platform, test_review_31, test_workflow.

### `clipper/__init__.py`

Live clipper for any niche (gaming, IRL, podcasts, events, ...): multi-platform moment detector (chat + audio), AI clip editor, Shorts and Reels poster. Niche specifics live in niches/<id>/pack.toml.

2 lines. Uses: nothing of ours. Used by: started directly. Tests that import it: none directly.

### `clipper/config.py`

TOML config loading (stdlib tomllib) with defaults, plus binary lookup helpers.

951 lines. Uses: platform_utils, secrets, sources. Used by: __main__, accounts, audience, audio, brain, captions, check, crash, cutter, doctor, fill, finder, gameplay, gemini, imports, insights, janitor, levels, makers, names, niches, notify, platform_utils, posting, recorder, review, review_accounts, scout, second, secrets, selftest, senses, setups, sources, tags, thumbs, trends, viewers, vod. Tests that import it: test_ai_backend, test_any_audience, test_audience, test_doctor, test_fill, test_finder, test_fix_posting, test_fix_research, test_imports, test_levels, test_makers, test_names, test_old_data, test_pace, test_platform, test_scout, test_setups, test_tags, test_thumbs, test_title_language, test_transcripts, test_trends_day, test_trends_niche, test_workflow.

### `clipper/platform_utils.py`

Everything that differs between macOS, Windows and Linux, in one place.

<details><summary>More from the file</summary>

```text
All checks look at sys.platform / os.name at call time (not import time) so tests can monkeypatch them.

  low_priority_cmd(cmd)      prefix `nice -n 10` on POSIX (Windows uses a priority class instead, see popen_kwargs)
  popen_kwargs(...)          extra subprocess kwargs: no console window + below-normal priority on Windows
  video_encoder_args(...)    ffmpeg video encoder arguments for the configured clip.encoder
  run_encode(...)            run an ffmpeg render with the hardware encoder, retry with libx264 if it fails
  keep_awake()               context manager that stops the machine sleeping while the watcher runs
  file locks                 lock_fd / unlock_fd / file_lock (fcntl on POSIX, msvcrt on Windows)
  secure_chmod(...)          chmod that is a no-op on Windows
  pid_alive(pid)             liveness check that never kills the process (os.kill(pid, 0) would on Windows)
  ffmpeg_filter_path(path)   escape a file path for use inside an ffmpeg filter string
```

</details>

608 lines. Uses: config. Used by: __main__, accounts, ai, audio, brain, captions, check, config, cutter, display, doctor, fill, finder, gameplay, imports, insights, janitor, makers, names, notify, posting, recorder, review, review_accounts, scout, second, secrets, selftest, senses, setups, sources, stock, story, tags, thumbs, trends, viewers, vod, watermark. Tests that import it: test_card, test_cut_faults, test_fix_last, test_fix_posting, test_gameplay, test_message, test_platform, test_story.

### `clipper/store.py`

SQLite clip queue. One connection per call, guarded by a lock.

690 lines. Uses: nothing of ours. Used by: __main__, accounts, cutter, posting, review, selftest, series, setups, story, vod, youtube. Tests that import it: test_audience, test_crash, test_cut_faults, test_finder, test_fix_last, test_fix_making, test_fix_posting, test_fix_words, test_gameplay, test_growth, test_imports, test_layout, test_methods, test_names, test_names_review, test_no_answer, test_old_data, test_pace, test_review_31, test_scout, test_series, test_storage, test_story, test_thumbs, test_transcripts, test_trends_day, test_trends_niche, test_workflow.

### `clipper/secrets.py`

Secret store: the OS keychain (via `keyring`) with a 0600 file fallback. Secrets only ever go IN through the page or the CLI and are only read by code; nothing here returns them to a person or a log.

<details><summary>More from the file</summary>

```text
Names: google:client_secret (the Desktop-app JSON text), youtube:<account_id> (google-auth authorized-user JSON),
meta:<connection_id> (the access token), key:youtube_api, key:gemini, key:pexels, anthropic:api_key.

Backend choice: [security] secret_backend = auto | keychain | file (auto = keychain when the `keyring` package has a
working backend, else file). The env var CLIPPER_SECRETS=file forces the file backend (tests, headless servers).
```

</details>

332 lines. Uses: config, platform_utils. Used by: __main__, accounts, ai, captions, config, connect, doctor, gemini, insights, instagram, janitor, notify, posting, review, review_accounts, stock, trends, youtube. Tests that import it: test_ai_backend, test_doctor, test_fix_posting, test_gemini, test_insights, test_key_routes, test_platform, test_setup_card, test_stock, test_workflow.

### `clipper/doctor.py`

`python -m clipper doctor`: every check returns Check(level, name, detail, fix). Levels: OK, WARN (the app runs, something is missing or optional), FAIL (the app cannot do its job). The review page's "Get set up" card reuses check_ai / check_accounts / check_streams (/api/setup), so nothing here ever makes a paid or network call.

295 lines. Uses: accounts, ai, brain, config, fonts, platform_utils, secrets, senses. Used by: __main__, review_accounts. Tests that import it: test_doctor, test_fix_posting, test_look.

### `clipper/selftest.py`

`python -m clipper selftest`: an offline end to end check of the whole machine, in a throwaway data folder.

<details><summary>More from the file</summary>

```text
No AI, no accounts, no network, no posting. It makes a 40 s synthetic stream with ffmpeg (a test picture and a sine tone
with a loud burst at 20 s), then runs the same functions the past-stream (vod) pipeline uses: per-second loudness, the
rolling z-score, audio peak detection, candidate ranking and cutter.analyse_and_render in no-AI mode. It then checks the
1080x1920 clip has audio, applies the watermark, builds the YouTube upload body, does an Instagram dry run, and starts
the review page on a free port to fetch / and /api/clips. A PASS / FAIL table is printed; exit code 1 on any failure.
```

</details>

268 lines. Uses: audio, config, cutter, instagram, platform_utils, review, store, vod, watermark, youtube. Used by: __main__. Tests that import it: none directly.

### `clipper/crash.py`

Did the program go down while it worked on something? Whatever is tried again after a restart writes down the process that worked on it, and is left out after TIMES crashes: otherwise one bad video stops everything else for ever.

<details><summary>More from the file</summary>

```text
A stop by the user or by the service is not a crash. When the memory limit is hit the service kills one child (ffmpeg) and then stops the
rest in the normal way, so that looks like a normal stop: the counter of the control group tells them apart.
```

</details>

78 lines. Uses: config. Used by: __main__, cutter, story, vod. Tests that import it: test_crash, test_fix_posting, test_workflow.

### `clipper/notify.py`

Progress reporting: desktop notifications (macOS, Windows, Linux), run counters, AI health, status.json, hourly summary.

520 lines. Uses: accounts, config, platform_utils, recorder, secrets. Used by: __main__, captions, cutter, instagram, janitor, levels, makers, posting, review, setups, trends. Tests that import it: test_ask, test_cut_faults, test_fix_last, test_fix_posting, test_makers, test_no_answer, test_pace, test_platform, test_review_31, test_transcripts, test_trends_day, test_workflow.

### `clipper/fonts.py`

Font lookup that works on macOS, Windows and Linux.

<details><summary>More from the file</summary>

```text
Order for every request: the configured value (when it is a path that exists) -> the font bundled in assets/fonts
(SIL Open Font License, see the *-OFL.txt files there) -> an operating system font -> Pillow's built-in default.

Roles (what the old code asked Arial for):
  black    heavy caption face            bundled Archivo Black   (was Arial Black)
  bold     bold UI-ish text              bundled Lato Black      (was Arial Bold; Black matches its weight)
```

</details>

119 lines. Uses: nothing of ours. Used by: brain, captions, cutter, doctor, finder, message, stock, thumbs. Tests that import it: test_platform.

## Watching live streams

One recorder, one chat reader and one detector for each streamer.

### `clipper/sources.py`

Stream sources: URL parsing, live metadata (game / title / display name), SEO keyword matching.

418 lines. Uses: config, niches, platform_utils. Used by: __main__, ai, config, cutter, fill, kickchat, makers, names, posting, review, scout, streamset, vod, vodchat, youtube, ytchat, ytproxy. Tests that import it: test_fix_making, test_gameplay, test_key_routes.

### `clipper/streamset.py`

The live set of watched streams: start, stop and change streams while `clipper watch` keeps running.

<details><summary>More from the file</summary>

```text
Each stream owns a recorder, a chat reader, a spike detector and a metadata poller, all tied to one per-stream stop
event. `StreamSet.apply(desired_sources)` diffs the wanted list against what runs and only touches what changed.
```

</details>

173 lines. Uses: audio, brain, chat, recorder, sources, spikes. Used by: __main__. Tests that import it: test_fix_making.

### `clipper/recorder.py`

Per-stream recorder: streamlink -> python pump -> ffmpeg segment muxer.

365 lines. Uses: config, platform_utils. Used by: __main__, ai, janitor, notify, streamset. Tests that import it: test_fix_last, test_fix_making, test_workflow.

### `clipper/chat.py`

Chat readers: shared base (reconnect loop + chat.jsonl log), anonymous Twitch IRC, and the factory.

165 lines. Uses: kickchat, ytchat. Used by: __main__, kickchat, streamset, ytchat. Tests that import it: test_superchat.

### `clipper/kickchat.py`

Kick chat reader (anonymous). Kick's realtime layer moved from Pusher to Centrifugo in 2026; the realtime endpoint reports which provider to use, so both are handled, with the legacy Pusher keys as a last resort.

164 lines. Uses: chat, sources. Used by: chat, vodchat. Tests that import it: none directly.

### `clipper/ytchat.py`

Anonymous YouTube live chat via InnerTube (no API key from the user, no Data API quota).

187 lines. Uses: chat, sources. Used by: chat, vod, vodchat. Tests that import it: test_fix_making, test_superchat.

### `clipper/ytproxy.py`

localhost-only CONNECT relay that reaches YouTube over IPv4.

<details><summary>More from the file</summary>

```text
YouTube bot-blocks this server's IPv6 address, so links are resolved over IPv4 and are only valid from that address.
ffmpeg has no "IPv4 only" option and prefers IPv6 (HTTP 403), so its YouTube inputs go through this relay instead.
It only accepts YouTube hosts on port 443, and TLS stays end to end between ffmpeg and YouTube.
```

</details>

80 lines. Uses: sources. Used by: scout, vod. Tests that import it: none directly.

### `clipper/audio.py`

Per-second loudness of the recorded segments, rolling baseline, z-scores and sustained-loud triggers.

116 lines. Uses: config, platform_utils. Used by: selftest, streamset, vod. Tests that import it: test_fix_making.

### `clipper/spikes.py`

Moment detection: chat spikes over fixed wall-clock buckets, audio triggers, and a 0-10 pre-score.

285 lines. Uses: languages. Used by: __main__, cutter, streamset, vod. Tests that import it: test_chat_words, test_fix_making, test_no_answer, test_review_31.

## Finished streams and videos

The queue with one heavy job at a time.

### `clipper/vod.py`

Past-stream (VOD) clipping: paste a link to a finished stream and get clips in the same review queue.

<details><summary>More from the file</summary>

```text
Pipeline per job (one job at a time, downloads and renders at low priority):
  resolve metadata -> download the VOD (or a [start, end] range) with streamlink, chat replay fetched in parallel
  -> find moments (chat spikes via the same Detector run offline, audio loudness peaks, discovery fallback)
  -> cutter.analyse_and_render for the best candidates (same AI editor, layout and captions).

Public API (used by the watcher, the review server and the CLI):
  submit / list_jobs / cancel / VodWorker / cli.  Jobs live in data/vod_jobs.json (atomic writes + flock, so the
  review server and the watcher can both touch it).
```

</details>

1714 lines. Uses: audience, audio, brain, config, crash, cutter, fill, finder, gameplay, imports, makers, message, niches, platform_utils, scout, sources, spikes, store, story, vodchat, ytchat, ytproxy. Used by: __main__, fill, finder, gameplay, imports, makers, review, selftest, setups, story. Tests that import it: test_any_audience, test_crash, test_cut_faults, test_fill, test_finder, test_fix_last, test_fix_making, test_fix_words, test_gameplay, test_imports, test_judge, test_key_routes, test_makers, test_methods, test_no_answer, test_setups, test_stock, test_story, test_transcripts.

### `clipper/vodchat.py`

Chat replay readers for past streams (Twitch VOD, YouTube past live, Kick VOD).

<details><summary>More from the file</summary>

```text
Every reader returns a time ordered list of (offset_seconds, user, text) where offset is seconds from the start of
the video, restricted to [start, end]. They are best effort: short per-request timeouts, a few retries, and a
ChatUnavailable exception (with a readable reason) when the platform gives nothing so the caller can fall back to
audio-only detection. Slow work is split into time slices fetched in parallel (the replay endpoints can seek).
```

</details>

402 lines. Uses: kickchat, sources, ytchat. Used by: __main__, vod. Tests that import it: test_fix_last, test_fix_words, test_makers, test_message, test_superchat.

### `clipper/fill.py`

Past streams that start by themselves when clips run short (youtube.fill_from_past). The queue worker calls idle(); it adds one ordinary past-stream job, and its clips go through the same judge and the same posting rules as any other.

235 lines. Uses: accounts, audience, config, growth, makers, platform_utils, posting, sources, vod. Used by: makers, posting, review, review_accounts, vod. Tests that import it: test_fill, test_fix_making, test_methods.

### `clipper/makers.py`

New finished videos of the user's own streamers and of big creators who do not stream (MrBeast and the ones the trend run finds for these viewers, trends.py). The queue worker calls idle(); a new video that does well goes through the past-stream way (vod.py), and its clips through the same judge and posting rules as any other. Those of the others have more rules: few a day, never two of one video close together, the first of a day ahead of the usual clips of streams and the other behind all of them, and an account stops with them when YouTube takes one down.

366 lines. Uses: accounts, audience, config, fill, gameplay, growth, notify, platform_utils, sources, trends, vod. Used by: fill, growth, posting, review, vod. Tests that import it: test_fix_making, test_fix_posting, test_makers, test_trends_day.

### `clipper/imports.py`

One TikTok video that the user pastes, made into one clip: the video on top, gameplay below (50/50), or the video alone when that would cut off its own text or a face.

<details><summary>More from the file</summary>

```text
An import is a job in the past-stream queue (clipper/vod.py, kind "tiktok"). It is only posted by itself when the user ticked
"Post when ready" (clips.auto_post = the account), which posting.eligible checks before anything else.
```

</details>

453 lines. Uses: accounts, audience, config, cutter, gameplay, platform_utils, posting, story, thumbs, vod, watermark. Used by: export, review, vod. Tests that import it: test_crash, test_cut_faults, test_imports, test_makers.

### `clipper/gemini.py`

Google's Gemini watches a public YouTube video before it is downloaded. Optional: without a key, without an answer or at the daily limit `best_part` says None and everything works as before. Only the public link and the question are sent.

<details><summary>More from the file</summary>

```text
The question about runner games and its settings are those of the proof on two known videos. The other games have no such
display: there it only sorts out parts with another game, a menu, a voice or nothing going on. Whether coins are avoided is worked out here from the two counters; the model gets that wrong. Speech, music, faces and the first
second are still checked by the local models after the download: Gemini only chooses which part is downloaded.
```

</details>

232 lines. Uses: config, cutter, secrets, trends. Used by: connect, finder. Tests that import it: test_gemini.

## Choosing the moment

Local perception first, then the AI, then a second judge who did not choose it.

### `clipper/senses.py`

Senses: local, free perception of a video, merged into one attention curve.

<details><summary>More from the file</summary>

```text
Stage 1 of the attention brain. Everything here is offline (ffmpeg + MediaPipe) and has no
dependency on the rest of the clipper package, so it can be imported on its own.

TIME BASE
    Every returned "t" is in SOURCE MEDIA seconds (the `start` offset is included), so signals
    from different senses and caller series (chat, loudness, words) share one clock.
    For a clip analysed from 0, t is simply the clip time.

PUBLIC API
    ensure_models(root, download=True) -> {"face_landmarker": status, "yamnet": status}
        status in "ok" | "downloaded" | "missing" | "bad_hash" | "download_failed:<err>"
    available(root=None) -> bool                   mediapipe importable and both models verified
    unavailable_reason(root=None) -> str           "" when available
    sound_events(src, start=0.0, dur=None, root=None) -> [{"t", "laughter","scream","cheer",
                                                          "gasp","impact","music","speech"}]
        one row per ~0.975 s YAMNet frame (t = frame centre); each group = max class score.
    sound_group_classes(root=None) -> {group: [exact YAMNet class names matched]}
    faces(src, start=0.0, dur=None, fps=2.0, crop=None, width=640, root=None) -> [
        {"t", "faces_n", "shock", "laugh", "intensity", "talking_n",
         "faces": [{"id", "box":[x,y,w,h] (0..1 in the FULL source frame), "jaw","eyes","smile",
                    "brow","mouth","shock","laugh","intensity","talking"}]}]
        crop=(x,y,w,h) in source pixels (use the facecam rect for streams: far more accurate).
        intensity = deviation of the face's expression from its OWN rolling baseline.
    motion(src, start=0.0, dur=None, fps=4.0) -> [{"t","motion" (0..1),"diff","cut","flash","bright"}]
    speech_pace(words, start, end, step=1.0) -> [{"t","wps","caps","exclaim","phrases","laugh","marks"}]
        words: whisper tuples (text, start, end) [clipper.captions format] or (start, end, text);
        times in the same base as `start`/`end`.
    attention_curve(signals, weights, start, end, step=1.0) -> [{"t","v","why":[..],"events":{..}}]
        signals keys: chat, loudness ([{"t","v"}]), sound_events, face, motion, speech (raw outputs
        above). Missing keys are skipped and the remaining weights renormalised.
    peaks(curve, n, min_gap=20.0, min_v=0.35) -> [{"t","v","why"}]
    timeline_lines(curve_or_signals, a, b, max_lines=12) -> [str]   "t=14 laughter 0.82, face shock 0.7"
    burst_times(peak_t, n=8, spacing=0.5, lead=2.0) -> [float]
    pick_burst_frames(times, signals, k=4) -> [float]     frames worth showing to the judge
    analyse(src, start, dur, words=None, chat=None, loudness=None, weights=None, crop=None,
            budget="full"|"audio"|"off", root=None, faces_fps=2.0) -> {"curve","peaks","signals","timing","reason"?}
        budget "full" = sound + face + motion + speech; "audio" = sound (+ speech/chat/loudness
        supplied by the caller); "off" = only the caller's series. "timing" is seconds per sense.

Degrades gracefully: when mediapipe or a model is missing, sound/face return [] and analyse()
reports "reason"; motion, speech and the curve keep working.
```

</details>

838 lines. Uses: config, platform_utils. Used by: __main__, brain, cutter, doctor, finder, message, story, thumbs. Tests that import it: test_check, test_finder, test_fix_making, test_layout, test_models_cmd, test_series, test_thumbs.

### `clipper/brain.py`

The attention brain: glue between clipper/senses.py (local perception) and the clipping pipeline.

<details><summary>More from the file</summary>

```text
    window analysis    analyse_window(...)        senses over one candidate window -> ctx fields for the prompt
    judge image        make_judge_sheet(...)      ONE composite: overview frames on top, a burst around the peak below
    scoring            parse_brain / brain_score  the judge's nine 0..10 dimensions and their niche weighted mix
    clip senses        senses_for_clip(...)       the {"why","peak_t","budget","reason"} dict stored per clip
    video scan         scan_video(...)            whole downloaded file, chunked, -> attention curve + peaks
    transcript scan    transcript_scan(...)       whole transcript read by Claude (text only) -> self-contained segments
    live sound         SoundTrigger / SoundMonitor  per stream laughter, scream and cheer triggers on the live audio

Everything degrades gracefully: with mediapipe or the models missing, one warning is logged and the rest of the
pipeline (motion, speech, chat, loudness) keeps working.
```

</details>

593 lines. Uses: ai, captions, clean, config, fonts, niches, platform_utils, scout, senses. Used by: __main__, ai, cutter, doctor, finder, message, streamset, thumbs, vod. Tests that import it: test_any_audience, test_caption_language, test_cut_faults, test_fix_making, test_judge, test_makers, test_transcripts.

### `clipper/ai.py`

AI moment analysis (Claude Code CLI, headless), output validation, and the heuristic fallback.

1275 lines. Uses: audience, brain, clean, hinglish, languages, names, niches, platform_utils, recorder, secrets, sources, tags, thumbs, trends, viewers. Used by: brain, cutter, doctor, export, finder, hinglish, message, review_accounts, second, setups, stock, story, thumbs, trends, viewers, youtube. Tests that import it: test_ai_backend, test_any_audience, test_audience, test_caption_language, test_check, test_cut_faults, test_doctor, test_finder, test_fix_last, test_fix_making, test_fix_words, test_growth, test_imports, test_judge, test_key_routes, test_makers, test_message, test_methods, test_names, test_names_review, test_no_answer, test_old_data, test_review_31, test_setup_card, test_setups, test_stock, test_story, test_tags, test_three_languages, test_thumbs, test_title_language, test_transcripts, test_trends_day, test_trends_niche, test_viewers.

### `clipper/second.py`

A second look at the cut, right before it is made, by a judge that did not choose it: pictures of its first second, around the payoff and of its end, and what is said, as a viewer gets it. The first judge's reasons are not shown, else it only agrees. One question for each clip that is good enough to be posted. The verdict stands in ai_json["second"] for growth.py; only a payoff that is clearly missing holds the clip (posting.eligible), and the user can still post it by hand. When the end is empty or about something else, the same answer says where to stop. No answer = the clip goes on as before.

129 lines. Uses: ai, config, platform_utils, thumbs. Used by: cutter. Tests that import it: test_cut_faults, test_fix_making, test_fix_words, test_makers, test_methods, test_review_31, test_thumbs.

### `clipper/names.py`

Who and what a clip is about: the name list, misheard names, and the subjects the AI reports.

<details><summary>More from the file</summary>

```text
The list is the niche pack's [names] table plus data/names.json (your own entries and names learned from stream titles
and trend data; an entry there replaces the pack's, field by field). One entry:

    kind        streamer | creator | show | game
    spellings   how people write it; safe to recognise anywhere            ("sourav joshi", "सौरव जोशी")
    heard       how speech recognition gets it wrong (sound-alikes, never jokes); only trusted when the stream or clip is about that name
    short       everyday name, enough in a title but too common to search or to give a handle   ("carry")
    short_heard how speech recognition gets the everyday name wrong ("kerry"): proves nothing, only corrected when the clip is about them
    clues       words that only come up with this show; with one of them a misheard form in the stream title counts   ("salman")
    handle, channel_id   the YouTube channel. A handle counts only together with the channel id it was read from.
    mention     false = never write @handle; off = true hides an entry of the pack

A wrong name is worse than none: a name nobody wrote or said in the stream is never forced into a title or mentioned.
```

</details>

368 lines. Uses: audience, config, hinglish, niches, platform_utils, sources. Used by: ai, cutter, review, scout, story, tags, thumbs, trends, youtube. Tests that import it: test_audience, test_fix_words, test_judge, test_names, test_names_review, test_scout, test_tags, test_trends_day.

### `clipper/clean.py`

Policy text cleaning: mask profanity and slurs in captions, titles, hooks and descriptions.

<details><summary>More from the file</summary>

```text
Strong profanity in titles, thumbnails or early captions limits ads on YouTube (advertiser-friendly guidelines),
and slurs break every platform's hate-speech rules, so burned-in text and metadata are always masked.
```

</details>

65 lines. Uses: languages. Used by: ai, brain, captions, cutter, story, tags, thumbs. Tests that import it: test_any_audience, test_fix_words, test_names, test_names_review, test_review_31.

## Making the clip

From the chosen seconds to a finished 1080x1920 video with its picture.

### `clipper/cutter.py`

Cut worker: spike -> analysis window -> whisper once -> AI (or heuristic) picks the range -> vertical render.

1093 lines. Uses: ai, audience, brain, captions, check, clean, config, crash, fonts, gameplay, growth, languages, levels, message, names, niches, notify, platform_utils, posting, second, senses, sources, spikes, store, story, thumbs. Used by: __main__, check, finder, gameplay, gemini, imports, message, selftest, stock, story, vod, watermark. Tests that import it: test_card, test_check, test_crash, test_cut_faults, test_display, test_fill, test_finder, test_fix_last, test_fix_making, test_fix_posting, test_gameplay, test_growth, test_imports, test_judge, test_layout, test_makers, test_message, test_methods, test_names_review, test_no_answer, test_review_31, test_series, test_stock, test_story, test_thumbs, test_transcripts.

### `clipper/captions.py`

Whisper transcription -> word chunks -> transparent caption PNGs (Pillow).

385 lines. Uses: clean, config, fonts, hinglish, languages, notify, platform_utils, secrets. Used by: brain, cutter, janitor, levels, posting, review, scout, story, watermark. Tests that import it: test_any_audience, test_audience, test_caption_language, test_check, test_imports, test_layout, test_platform, test_scout, test_story, test_three_languages, test_transcripts, test_workflow.

### `clipper/hinglish.py`

Devanagari -> Roman Hinglish for captions ("है क्या तुम्हारे पास" -> "hai kya tumhare paas").

<details><summary>More from the file</summary>

```text
romanize(word) is a fast rule-based transliterator with Hindi schwa deletion; romanize_words() asks the AI for natural
spellings (yaar, bhai, kyunki) and falls back to the rules for any word the AI does not return.
caption_words() applies the captions.hindi setting (hinglish / hindi / english).
```

</details>

263 lines. Uses: ai. Used by: ai, audience, captions, languages, message, names, story, tags, thumbs. Tests that import it: test_caption_language, test_fix_words, test_names, test_names_review, test_three_languages, test_transcripts.

### `clipper/display.py`

The display of a game (score, coins, timer, power bars) in a gameplay video. A clip shows only a part of the picture; what the display says is lost with the rest, so its panels are laid into the part that is shown.

<details><summary>More from the file</summary>

```text
find() needs no AI: a panel stays where it is while the game moves, so its edges are at the same place in many pictures. Only panels
with a closed outline are used, cut out along that outline, and each one only while it is really there.
```

</details>

206 lines. Uses: platform_utils. Used by: gameplay, message. Tests that import it: test_display, test_message.

### `clipper/check.py`

The check on every finished video before it is stored: does the picture begin at once, does it stand still where the recording moves, are sound and picture equally long. The recording itself is the measure, read again in its own way, so a calm scene is never called frozen. Only the streamer's part is looked at: moving gameplay below would hide a frozen top.

<details><summary>More from the file</summary>

```text
clip()     what is wrong with a file in plain words, and what its first two seconds are like (for growth.py)
strip()    four small pictures of the opening, kept in data/opening after the video is gone
```

</details>

172 lines. Uses: config, cutter, platform_utils. Used by: cutter, growth, story, trends. Tests that import it: test_check, test_cut_faults, test_fix_making, test_layout.

### `clipper/thumbs.py`

Automatic thumbnails: one vertical picture per clip, made from its own frames after the render.

<details><summary>More from the file</summary>

```text
make()      picks the frame with the strongest reaction from the clip's SOURCE (no captions on it yet), draws and writes it
original()  the thumbnail of the stream or video the clip comes from: only its colours, face place and mood are taken over
draw()      the drawing itself, from one frame and the words
retitle()   the owner corrected the title: drawn again from the same frame when the words no longer fit
A clip never waits for or fails because of its thumbnail: make() returns None and the plain frame of the render stays.
```

</details>

795 lines. Uses: ai, audience, brain, clean, config, fonts, hinglish, languages, names, platform_utils, senses, series. Used by: ai, cutter, imports, janitor, review, second. Tests that import it: test_check, test_cut_faults, test_fix_words, test_growth, test_message, test_methods, test_review_31, test_three_languages, test_thumbs.

### `clipper/message.py`

Super Chat card: when the streamer reads a Super Chat out loud, the clip starts there and the message stands on the border as a card, by turns with clips of the same kind without it. In doubt there is no card. Hooks: cutter.py (find, plan, turned), vod.py (replay), growth_page.py (results).

431 lines. Uses: ai, brain, cutter, display, fonts, gameplay, growth, hinglish, languages, levels, senses. Used by: __main__, cutter, growth_page, vod. Tests that import it: test_any_audience, test_fix_making, test_levels, test_message, test_review_31, test_three_languages.

### `clipper/story.py`

Story videos: two or three moments of the same stream that belong together (a bet and how it ended), joined into one Short.

<details><summary>More from the file</summary>

```text
The windows the cutter has transcribed anyway are read together once: for a live stream when it is over (or after every 8 new
windows), for a past stream at the end of its job. The AI may only point at numbered sentences; order, link, length and "already
posted" are checked here in code, and the finished edit is judged a second time as a clip (ai.build_prompt with ctx["story_task"]).
Whatever is missing or doubtful means no story: the single clips are there already and stay as they are.

Live: the piece of video of each window is kept in data/story/<stream>/<session>/<clip id>@<seconds>.ts, because recordings are
deleted after record.keep_hours. A story is a normal row in clips: its id ends in "-story", ai_json["story"] holds the parts.
Single clips that show the same seconds are set aside (MARK) for as long as the story exists. [story] per_day = 0 turns it all off.

A story that leaves a question open is made as 2 or 3 videos instead (series.py): ids end in "-part1-story" and so on. All parts or none.
```

</details>

946 lines. Uses: ai, audience, captions, check, clean, crash, cutter, hinglish, languages, names, niches, platform_utils, posting, senses, series, store, trends, vod. Used by: __main__, cutter, imports, vod. Tests that import it: test_crash, test_cut_faults, test_fix_last, test_fix_making, test_imports, test_makers, test_no_answer, test_series, test_story, test_three_languages.

### `clipper/series.py`

Stories in parts: "Part 1", "Part 2" and at most "Part 3" of one story, each a video of its own.

<details><summary>More from the file</summary>

```text
story.py finds and makes them. ai_json.story.series = {ids: [part 1, part 2, ...], n: 1.., gap: seconds after the part before,
question: what part 1 leaves open, text: the language of the captions}. store.part_waits decides inside every claim whether a part may go out: part 1 only when all parts
are there and good, each later one only after the one before is on the same channel. What is decided here is only what is read or shown.
```

</details>

117 lines. Uses: languages, store. Used by: growth, posting, review, story, thumbs. Tests that import it: test_fix_posting, test_review_31, test_series, test_three_languages.

### `clipper/watermark.py`

Burned-in text watermark applied AT POST TIME, per account. The master clip.mp4 is never touched: path_for() renders a cached copy under <clip dir>/wm/ on the server and the poster uploads that instead.

<details><summary>More from the file</summary>

```text
Settings: [watermark] in config.toml (enabled, text, style, opacity, size) with a per-account override
(account["watermark"] = {"enabled": bool, "text": str}).
```

</details>

159 lines. Uses: captions, cutter, platform_utils. Used by: imports, posting, review, selftest. Tests that import it: test_fix_posting, test_imports, test_layout, test_pace, test_storage.

### `clipper/export.py`

Export clips for manual posting to Instagram Reels / TikTok / Facebook: mp4, caption text and thumbnail.

<details><summary>More from the file</summary>

```text
Never touches the DB (read only).
```

</details>

162 lines. Uses: ai, gameplay, imports, niches, storage, tags. Used by: __main__, instagram, review. Tests that import it: test_fix_posting, test_gameplay, test_imports, test_names, test_tags, test_thumbs.

## Gameplay below the streamer

Finding it, checking its licence, storing it, handing it out.

### `clipper/gameplay.py`

The gameplay half of the split layout: YouTube videos the user pastes, cut ahead of time into 30 s pieces on the USB drive, and handed out to new clips so that every category and video gets its turn.

<details><summary>More from the file</summary>

```text
A pasted link is a job in the past-stream queue (clipper/vod.py, kind "gameplay"), so only one heavy job runs at a time and
a past stream always goes first. The file of a piece is stored before its row, so a row without a file means the file was
lost. Clips render from their own copy: a slow, full or missing drive can cost a clip its gameplay, never the clip.
```

</details>

1007 lines. Uses: config, cutter, display, platform_utils, stock, storage, vod. Used by: cutter, export, finder, imports, levels, makers, message, review, stock, vod, youtube. Tests that import it: test_check, test_crash, test_cut_faults, test_display, test_finder, test_fix_making, test_gameplay, test_gemini, test_growth, test_imports, test_makers, test_message, test_methods, test_stock, test_story.

### `clipper/finder.py`

Gameplay that Clipper finds by itself: once a day it searches YouTube for Creative Commons videos (wide ones first, their sides are cut off) and adds the good ones to the library (gameplay.py) until about a week of unused pieces is there.

<details><summary>More from the file</summary>

```text
The queue worker (vod.VodWorker) calls idle() when nothing waits. Each call does one small step (one search, or one download put
into the queue), so a job of the user or a past stream never waits for more than that step. Everything a step needs is in
data/gameplay_finder.json and in the table gameplay_found, so a run goes on after a restart. Nothing here runs without a
free USB drive, and no video is ever used without its owner's name.

Hooks: vod.VodWorker.run (idle), vod.run_job (fetch), review.py (view, act), config.py (three settings), panel.py.
```

</details>

1055 lines. Uses: ai, brain, config, cutter, fonts, gameplay, gemini, growth, platform_utils, senses, stock, storage, trends, vod. Used by: connect, review, vod. Tests that import it: test_cut_faults, test_finder, test_fix_making, test_gemini, test_stock.

### `clipper/stock.py`

ASMR from free video libraries: Wikimedia Commons without any key, Pexels with a free key that the user types in.

<details><summary>More from the file</summary>

```text
Used by finder.py only. A result becomes one entry for the library: a video of at least 30 s, or several short ones of the same kind
that are joined to one piece without showing anything twice. Every entry names author, page and licence of all its parts.
Licences: CC0, public domain, CC BY, CC BY-SA and the Pexels licence. Never NC or ND. Nothing is taken without an author.
Pixabay is left out: its API is "for real human requests", not for a program that searches by itself.

What a part looks like (it is stored, and goes into the queue job as it is):
{"id", "title", "channel", "url" (the page), "license", "file", "bytes", "seconds", "size": [w, h], "thumb"}
```

</details>

369 lines. Uses: ai, cutter, fonts, gameplay, platform_utils, secrets. Used by: finder, gameplay. Tests that import it: test_cut_faults, test_finder, test_fix_making, test_review_31, test_stock.

## Storage

The server keeps little; finished videos live on a USB drive that other programs use too.

### `clipper/storage.py`

Finished videos live on a USB drive, only in <usb_mount>/clipper/<sub>. The database says where each video is.

<details><summary>More from the file</summary>

```text
The drive is shared with other programs. Every step works through a folder handle opened after checking that a drive is
really mounted, so an unplugged drive makes the call fail instead of filling the empty mount folder on the system disk.
Names are checked, links are never followed, and nothing here deletes a folder.
```

</details>

337 lines. Uses: nothing of ours. Used by: export, finder, gameplay, janitor, posting, review, review_accounts. Tests that import it: test_audience, test_finder, test_fix_making, test_fix_posting, test_gameplay, test_pace, test_review_31, test_storage.

### `clipper/janitor.py`

Moves a clip's video to the USB drive once it is posted or rejected (clipper/storage.py), and deletes videos the user picked under Saved videos. The title, thumbnail, score and post links always stay.

<details><summary>More from the file</summary>

```text
A clip must stay finished for GRACE_S first. Clips that are pending, failed, or queued / posting on any account are never
touched. The server file goes only when the copy is recorded, KEEP_S old and still on the drive with the same content, so a
crash or a pulled drive at any step leaves a good copy and the next sweep carries on from the row and the files.

Also deletes raw live recordings older than record.keep_hours on every channel (the recorder itself only prunes a channel
while that channel is live).
```

</details>

363 lines. Uses: accounts, captions, config, notify, platform_utils, recorder, secrets, storage, thumbs. Used by: __main__, review. Tests that import it: test_fix_posting, test_review_31, test_storage, test_thumbs, test_transcripts, test_workflow.

## Who it is for

Country, languages, niche. No audience is built in.

### `clipper/audience.py`

Who the Shorts are for: the setup in use, and the checks that keep every clip in a language these viewers hear and read.

<details><summary>More from the file</summary>

```text
A setup is a niche pack with an [audience] table: country, region, audio (the language they hear), also (other languages they
accept), text (captions: a form of languages.LANGS), likes, age, tz, quiet and prime (hours of these viewers). The setup in use is the pack of niche.default. Clips and
accounts without a setup, and a default pack without the table, count as DEFAULT, so an old installation goes on as it was.

A clip keeps the setup it was made for in ai_json["audience"] and the column clips.audience.
```

</details>

260 lines. Uses: config, hinglish, languages, niches. Used by: accounts, ai, cutter, fill, growth, imports, insights, levels, makers, names, posting, review, scout, setups, story, tags, thumbs, trends, viewers, viewers_page, vod, youtube. Tests that import it: test_any_audience, test_audience, test_fix_last, test_fix_posting, test_fix_research, test_fix_words, test_imports, test_judge, test_makers, test_names_review, test_pace, test_review_31, test_setups, test_story, test_three_languages, test_viewers.

### `clipper/languages.py`

One table of facts per language: everything Clipper has to know to make Shorts for people who hear it. A new language is one more entry here and, when its letters need one, a font in assets/fonts. Nothing about a country or its people stands here: that is research (setups.py).

<details><summary>More from the file</summary>

```text
A language is offered only when every part works: speech to text with at most 1 wrong word in 10 (the published figures of ElevenLabs
Scribe v2, read on 31 December 2026; Whisper knows all of them), a font that draws it, a title check, search words. `no` says what is missing.
```

</details>

313 lines. Uses: hinglish. Used by: ai, audience, captions, clean, cutter, message, niches, scout, series, setups, spikes, story, thumbs, youtube. Tests that import it: test_any_audience, test_fix_words, test_judge, test_methods, test_review_31, test_series, test_three_languages, test_thumbs.

### `clipper/niches.py`

Niche packs: everything that is specific to one kind of clipping (gaming, IRL, podcasts, events, ...) lives in a small folder instead of in the code.

<details><summary>More from the file</summary>

```text
    niches/<id>/pack.toml     sections [pack] [match] [clip] [detect] [ai] [seo] [export]
                              [research] [names] [brain] [senses]   (see niches/gaming/pack.toml for every key;
                              [names] is explained in niches/indian-gaming/pack.toml)
    niches/<id>/playbook.md   the starter "what is working now" text for that niche

`extends = "<id>"` in [pack] deep-merges the pack over its parent: tables merge key by key, lists and strings
replace. Packs in the user folder (data/niches/, or [niche] user_dir) override built-in packs of the same id.
Live playbooks are data, not code: data/playbooks/<id>.md, seeded from the pack's playbook.md on first use.

Public API: get, exists, list_packs, resolve, research_profiles, playbook_path, seo_for, clip_limits,
default_id. Hooks for later steps: Pack.brain_weights / Pack.sense_weights /
Pack.detect_weights / Pack.transcript_scan (stored, not used yet).
```

</details>

544 lines. Uses: config, languages. Used by: __main__, accounts, ai, audience, brain, cutter, export, names, review, scout, setups, sources, story, tags, trends, viewers, vod, youtube. Tests that import it: test_any_audience, test_audience, test_caption_language, test_fix_making, test_fix_research, test_game_gate, test_judge, test_makers, test_names, test_names_review, test_old_data, test_scout, test_setups, test_tags, test_three_languages, test_title_language, test_trends_day, test_trends_niche, test_viewers.

### `clipper/setups.py`

Another audience: the choices of one page (country, region, what they hear, read and like, their age), the look for proof, the new playbook, and the switch with a way back. The page is setups_page.py. A setup is a niche pack in data/niches (see audience.py).

<details><summary>More from the file</summary>

```text
data/audiences.json: {"draft": what the page is working on, "next": {"id", "by"} of a switch that waits, "items": {setup: {"streams":
its streams.json, "text", "niche", "titles", "accounts": those that posted for them}}, "since": when the viewers were changed,
"no": {country: when you said no to it}, "speech": [when a sample was sent]}. data/looks/<country>-<audio>-<like>.json: one look, kept a week.
A thread in the watcher does the slow parts; draft["state"] says what it does or what the user has to do:
looking > enough | few | later > building > profile > writing > ready. failed = it stopped in draft["was"].
```

</details>

875 lines. Uses: accounts, ai, audience, config, insights, languages, niches, notify, platform_utils, scout, store, trends, viewers, vod. Used by: __main__, insights, review, setups_page, viewers, viewers_page. Tests that import it: test_any_audience, test_fix_posting, test_review_31, test_setups, test_three_languages.

### `clipper/viewers.py`

The audience profile of a setup: short facts about its viewers, which the playbook and the clip judge are written for.

<details><summary>More from the file</summary>

```text
data/niches/<setup>/profile.json, seeded from niches/<setup>/profile.json: {"v", "built", "updated", "changed": n, "lines": [line], "removed": [text]}.
A line: {"id", "field", "text", "from": videos | ours | choice | guess, "n", "videos": [YouTube ids], "by_user"}. n is counted here from ids
that are in the data, never taken from the AI. A line you corrected is never changed again, and one you removed does not come back.
```

</details>

304 lines. Uses: ai, audience, config, niches, platform_utils, setups, trends. Used by: ai, insights, levels, setups, trends, viewers_page. Tests that import it: test_insights, test_setups, test_trends_day, test_viewers.

### `clipper/scout.py`

Automatic streamers: Clipper fills the free places on the watch list with streamers of the niche and takes out weak ones. The queue worker calls idle(); the page uses find(), view() and change().

<details><summary>More from the file</summary>

```text
A channel is added only when every check says yes: popular in the niche this week, the streamer's own channel, live in the last
14 days, right kind of stream, right language in real speech. "Not sure" is a no. What the user added (no by = "auto" in
streams.json) is never deleted, only switched off; a star is never touched.
State: data/scout-<setup>.json. streams.json and this file change under the same lock (config.edit_streams).
```

</details>

832 lines. Uses: audience, captions, config, growth, languages, levels, names, niches, platform_utils, sources, trends, ytproxy. Used by: brain, levels, review, setups, vod. Tests that import it: test_any_audience, test_cut_faults, test_fix_making, test_fix_research, test_scout, test_setups, test_three_languages.

## Research and learning

What wins in the niche, what our own posts brought, and what follows from it.

### `clipper/trends.py`

Trend radar (research v2): once a day, study what is winning on YouTube in the niche(s) we clip, how our own Shorts and Reels did, and have Claude rewrite playbook.md, the "WHAT'S WORKING NOW" block that load_playbook() injects into every clip prompt.

<details><summary>More from the file</summary>

```text
Works for any audience: what is true for one country or language comes from that setup's pack, its winners and its own results, never
from this file. Inputs (nothing else is ever fetched):
  * YouTube channel RSS feeds   https://www.youtube.com/feeds/videos.xml?channel_id=UC...   (free, no key, 15 newest uploads)
  * the public channel page     https://www.youtube.com/@handle   (only to turn a handle into its channel id, cached)
  * YouTube oEmbed              (only to turn a pasted Short / video link into its channel)
  * YouTube Data API v3         official API with a key from a SEPARATE Google Cloud project (never scraped search pages):
        search (100 units), videos.list / channels.list / commentThreads.list (1 unit per call), inside a daily budget
  * Google's public holiday calendar of the viewers' country (free, no key, once a day)
  * Instagram Graph API         read-only list of our own recent media (+ insights when the token has the permission)
Titles, descriptions and comments are untrusted web text: cleaned, capped, fenced as DATA in the prompt, escaped in the UI,
and the Claude reply is validated before anything is written. Claude calls go through ai.run_claude (tools off).

Daily run, per niche profile (see _profiles; the niche packs provide them, else one default profile from [trends]):
  1. planner   one Claude call writes 10 to 20 searches from the seeds, the playbook's themes, the calendar, yesterday's winners and
               what yesterday's searches brought; validated, deduped, recent ones dropped unless they brought a winner
               (data/trends/queries.jsonl); fallback = seeds + words/channels from past winners
  2. Shorts    search videoDuration=short order=viewCount, lookback window, regions rotated across the queries
  3. charts    videos.list chart=mostPopular per category and region (1 unit each)
  4. fresh     search order=date, last 48 h, first half of the queries
  5. long      search long + medium, 7 days, seed queries only  (feeds "hot sources to clip")
  6. channels  channels.list statistics for every channel seen -> subs
  7. comments  top 20 comments of the 10 best winners (the 5 most liked kept)
Work is ordered by value, so a small budget loses the last passes first. Quota is tracked per local day in
data/trends/quota.json and a call that would exceed trends.api_daily_budget is not made (the run summary says so).

Storage (data/trends/): watchlist.json, snapshots/<stamp>.json (newest 60), latest.json, proposal.json, history.jsonl,
quota.json, queries.jsonl, plans.json, calendar.json (what is coming in the next 14 days, each line with where it was read), .lock

Topic: a Short belongs to a niche when it names one of the pack's topic keywords or streamers (_topic_test).
Ranking formula (winners = topic Shorts from the watchlist / search / charts with 50,000 views, or 5,000 views and outlier 3,
never our own, at most 3 per channel and 5 per streamer; fewer than 8 winners = the playbook is left alone):
    score = 0.25*log10(views+1) + 2.0*log10(outlier+1) + 0.25*log10(views_per_hour+1)
    views_per_hour = views / max(age_hours, 1)
    outlier        = views / max(median views of the channel's other new Shorts, 500)   with at least 4 of them in its feed
                     outlier_subs                                                  otherwise (at most 10; 1.0 if subs unknown)
    outlier_subs   = views / max(subscribers, 1000)                              (always stored as `outlier_subs` next to `subs`)
Rising creators: channels with a winner whose outlier >= 5 and fewer than 100,000 subscribers.
Hot sources: videos >= 600 s (long videos, livestream VODs) matching the topic, ranked by views per hour.
```

</details>

3250 lines. Uses: accounts, ai, audience, check, config, growth, insights, instagram, levels, names, niches, notify, platform_utils, secrets, tags, viewers. Used by: __main__, ai, finder, gemini, growth, insights, makers, posting, review, scout, setups, story, tags, viewers, viewers_page. Tests that import it: test_any_audience, test_audience, test_finder, test_fix_last, test_fix_research, test_gameplay, test_gemini, test_growth, test_levels, test_makers, test_names_review, test_scout, test_setups, test_stock, test_story, test_tags, test_title_language, test_trends_day, test_trends_niche, test_viewers, test_workflow.

### `clipper/tags.py`

Trending tags of the day: worked out once a day from the Shorts the trend radar already has, and put on a clip only when they are true for that clip.

<details><summary>More from the file</summary>

```text
Files in data/trends: tags.json {niche: {"updated", "tags": [{tag, score, vph, channels, videos, rising}]}} and
tag_rules.json {"block": [...], "always": [...]} (your own switches on the Trends page).
A tag is written small and without spaces: "#Carry Minati" = "carryminati".
```

</details>

354 lines. Uses: audience, clean, config, hinglish, names, niches, platform_utils, trends. Used by: ai, export, review, trends, youtube. Tests that import it: test_any_audience, test_fix_words, test_tags, test_three_languages.

### `clipper/insights.py`

YouTube's own numbers about our videos (YouTube Analytics API, read only): how much of a clip people watch and where they leave, shares, new subscribers, and who the viewers are. Once a day, 2 to 3 days late, only for accounts whose sign-in gave the permission.

<details><summary>More from the file</summary>

```text
There is no "stayed or swiped away" in this API, so nothing here is called that. An answer without rows means "not enough data",
never 0. Nothing here touches the account's state: posting goes on whatever Google answers.
```

</details>

312 lines. Uses: accounts, audience, config, growth, platform_utils, secrets, setups, trends, viewers, youtube. Used by: growth, setups, trends. Tests that import it: test_any_audience, test_fix_last, test_fix_research, test_insights, test_trends_niche.

### `clipper/growth.py`

What our own posts brought, and what follows from it.

<details><summary>More from the file</summary>

```text
read()        public views and likes of every post at fixed ages, one cheap call for 50 videos
facts()       what was known about a clip when it was posted, kept with the post
hot(), follows()   clips that go out ahead of the others: a big streamer at an event, or more of a clip that is doing well
Choice        the score made from these results. It did not beat the old one on old clips, so it only counts with youtube.new_choice,
              which levels.py switches on after a passed exam
turn(), layouts()  full screen against 40/60, by turns
view()        all of it for the page (growth_page.py)
Nothing here may stop a post: callers get an empty answer when something is wrong.
```

</details>

729 lines. Uses: audience, check, insights, levels, makers, series, trends. Used by: __main__, cutter, fill, finder, growth_page, insights, levels, makers, message, posting, review, scout, trends. Tests that import it: test_fix_last, test_fix_posting, test_fix_research, test_growth, test_levels, test_makers, test_message, test_methods, test_pace, test_review_31, test_scout, test_series, test_trends_day, test_trends_niche.

### `clipper/levels.py`

What Clipper does when a week misses the goal: one change at a time, measured, and taken back when it did not help.

<details><summary>More from the file</summary>

```text
1 look for a fault   2 fewer posts, more of what works   3 another layout, gameplay, title form, hours, each on half of the clips
4 pause the weakest streamers and look for new ones   5 a proposal for the user; nothing is done
Apart from these: the new score (growth.Choice) goes on by itself after its exam, and off again when clips then bring less.
step() is called by growth.Reader. Every number here comes from clips made after the frozen start was repaired (growth.results).
Levels 1 to 4 go by themselves, undo() takes any of them back. Nothing is deleted, no channel is made, nothing costs money.
```

</details>

413 lines. Uses: accounts, audience, captions, config, gameplay, growth, notify, posting, scout, viewers. Used by: cutter, growth, message, posting, review, scout, trends. Tests that import it: test_fix_last, test_fix_research, test_growth, test_levels, test_pace.

## Posting

Accounts, limits, uploads.

### `clipper/accounts.py`

Accounts registry: any number of YouTube channels and Instagram accounts, each with its own mode, limits and criteria. File: data/accounts.json (no secrets in it: each account only names its secret in the secret store).

<details><summary>More from the file</summary>

```text
Also holds the one-time migration from the old config.toml + token files, and the small runtime-state file
(data/accounts_state.json) that the watcher writes and the review page reads (errors, pauses).
```

</details>

878 lines. Uses: audience, config, niches, platform_utils, secrets, store. Used by: __main__, connect, doctor, fill, imports, insights, instagram, janitor, levels, makers, notify, posting, review, review_accounts, setups, trends, youtube. Tests that import it: test_any_audience, test_audience, test_fill, test_fix_posting, test_fresh_accounts, test_imports, test_insights, test_makers, test_no_answer, test_old_data, test_pace, test_review_31, test_setups, test_storage, test_thumbs, test_workflow.

### `clipper/posting.py`

Multi-account posting engine: per-account eligibility, caps and pacing, one worker thread per account, and the manual "post this clip to these accounts" path used by the review page.

<details><summary>More from the file</summary>

```text
Rules in short: a clip is posted to an account at most once (the posts table claim is atomic). Auto accounts pick the
best eligible clip when their gap, quiet hours and daily cap allow. When that is (next_slot) follows from the posts table
alone, so a restart, a second process and the page all work out the same time. Manual posts ignore criteria, gaps, quiet hours and
the user's own daily number, but never the platform ceiling.
```

</details>

1457 lines. Uses: accounts, audience, captions, config, fill, growth, instagram, levels, makers, notify, platform_utils, secrets, series, sources, storage, store, trends, watermark, youtube. Used by: __main__, cutter, fill, imports, instagram, levels, review, review_accounts, story. Tests that import it: test_any_audience, test_ask, test_audience, test_check, test_fix_last, test_fix_posting, test_fix_research, test_growth, test_levels, test_makers, test_methods, test_no_answer, test_old_data, test_pace, test_review_31, test_series, test_storage, test_thumbs, test_workflow.

### `clipper/youtube.py`

YouTube Shorts upload: credentials from the secret store, per-account upload, pacing helpers, dry-run. The per-account posting threads live in posting.py.

493 lines. Uses: accounts, ai, audience, gameplay, languages, names, niches, secrets, sources, store, tags. Used by: __main__, connect, insights, instagram, posting, review, review_accounts, selftest. Tests that import it: test_fix_last, test_fix_posting, test_gameplay, test_growth, test_imports, test_insights, test_judge, test_makers, test_names, test_pace, test_series, test_storage, test_tags, test_three_languages, test_thumbs, test_workflow.

### `clipper/instagram.py`

Instagram Reels posting (Instagram API with Facebook Login for Business): per-connection tokens, resumable publish, token probing for the Accounts page. Standard library only. The per-account posting threads live in posting.py.

<details><summary>More from the file</summary>

```text
An access token lives only in the secret store (name meta:<connection id>). It is sent in an Authorization header
and is masked in every error message (secrets.scrub).
```

</details>

505 lines. Uses: accounts, export, notify, posting, secrets, youtube. Used by: __main__, connect, posting, review, review_accounts, selftest, trends. Tests that import it: test_fix_posting, test_gameplay, test_imports.

### `clipper/connect.py`

Connecting accounts from the browser: Google sign-in (OAuth with PKCE on a loopback redirect), Meta token paste, live account tests, and the YouTube API key. Secrets go straight into the secret store and never come back out.

308 lines. Uses: accounts, finder, gemini, instagram, secrets, youtube. Used by: review_accounts. Tests that import it: test_gemini, test_insights, test_pace, test_stock.

## The web page

Standard library only, bound to 127.0.0.1, every request needs the access key.

### `clipper/review.py`

Local clip review page: watch queued clips, edit title/description, post, reject or restore.

<details><summary>More from the file</summary>

```text
Standard library only. Binds to 127.0.0.1. Run with `serve(cfg, port=8765)`.
```

</details>

2161 lines. Uses: accounts, audience, captions, config, export, fill, finder, gameplay, growth, growth_page, imports, instagram, janitor, levels, makers, names, niches, notify, panel, platform_utils, posting, review_accounts, scout, secrets, series, setups, setups_page, sources, storage, store, tags, thumbs, trends, viewers_page, vod, watermark, youtube. Used by: __main__, selftest. Tests that import it: test_cut_faults, test_fix_posting, test_gameplay, test_layout, test_look, test_pace, test_review_31, test_setup_card, test_storage, test_thumbs, test_workflow.

### `clipper/review_accounts.py`

Review-server endpoints for accounts, sign-in, keys, posting and diagnostics. Each function takes the request Handler (`h`) and returns nothing: it writes the response itself. No response here ever contains a secret.

359 lines. Uses: accounts, ai, config, connect, doctor, fill, instagram, platform_utils, posting, secrets, storage, youtube. Used by: review. Tests that import it: none directly.

### `clipper/panel.py`

HTML / CSS / JS of the Settings panel on the review page (kept apart from review.py's server code).

1477 lines. Uses: nothing of ours. Used by: review. Tests that import it: test_setup_card, test_thumbs.

### `clipper/setups_page.py`

The steps "other viewers" inside Settings > Your viewers: choose, check the lines, start (clipper/setups.py does the work). review.py has the two routes and puts the text into the page, the list of lines is viewers_page.py.

116 lines. Uses: setups. Used by: review. Tests that import it: test_fix_posting, test_setups.

### `clipper/viewers_page.py`

Settings > Your viewers: the audience profile, line by line. Server side (get, post) and page side (HTML, JS) in one place; review.py has the two routes and puts the text into the page, panel.py has the link.

79 lines. Uses: audience, setups, trends, viewers. Used by: review. Tests that import it: none directly.

### `clipper/growth_page.py`

Settings > Results: what our posts brought, the goal, and what Clipper does about it. Server side (get) and page side in one place; review.py has the route and puts the text into the page. The numbers come from growth.view.

109 lines. Uses: growth, message. Used by: review. Tests that import it: test_growth, test_levels, test_message.

## Tests

No test needs a key, the internet or a real account, and none posts anything. YouTube, the AI and the clock are stand-ins.

| File | What it proves |
|---|---|
| `test_ai_backend.py` | The AI layer: API backend request shapes with a mocked anthropic client (never a real call), backend selection, refusals, error messages that never carry the key, and the unchanged Claude Code CLI path. |
| `test_any_audience.py` | no audience is baked in. Every language works from the speech to the check before posting, everything about viewers comes from the page "Your viewers" and the look for it, and going to other viewers and back loses nothing. |
| `test_ask.py` | Over the daily number the user decides: from the clip to the message on the phone and its link (posting.tell_no_place, notify). |
| `test_audience.py` | The setup in use, the language checks of every clip, and separate results for separate viewers. |
| `test_caption_language.py` | Hindi speech in the captions: Hinglish, Hindi script or English, and never two scripts in one clip. |
| `test_card.py` | Renders on the NVIDIA card: when it is used, what happens when it fails, and that the picture stays the same. |
| `test_chat_words.py` | Which chat words count as a reaction (spikes.py with the words of languages.py). |
| `test_check.py` | The check on every finished video: a frozen start is found, a calm scene is not blamed, and a clip that fails twice is never posted. |
| `test_crash.py` | What takes the whole program down is not tried for ever: past streams, imports and gameplay jobs, live moments, stories. Real processes, kill -9. |
| `test_cut_faults.py` | What goes wrong while a clip is cut: one moment that Claude never answers, a stop in the middle, memory that runs out, a gap in the recording. |
| `test_display.py` | The display of a game (clipper/display.py), with a drawn game: textured walls that rush by, panels that stay. |
| `test_doctor.py` | `python -m clipper doctor`: levels, exit codes, --ci skipping, with the external programs mocked. |
| `test_fill.py` | Past streams that start by themselves: fake YouTube, fake clock, no downloads. |
| `test_finder.py` | The gameplay finder with a fake YouTube, a fake downloader and a fake clock. The drive is a temp folder. |
| `test_fix_last.py` | Repairs after the reviews on the day of the launch (31 December). |
| `test_fix_making.py` | How a clip is made: the right picture for every second, and what a restart, a full disk or a short piece must not spoil. |
| `test_fix_posting.py` | Repairs of 31 December in posting, accounts, sign-ins, messages and the page. Each test fails on the code before. |
| `test_fix_research.py` | Research, learning and the ladder: repairs after the last reviews (31 December). |
| `test_fix_words.py` | The words of a clip (judge, title, tags, thumbnail, masks, past streams): repairs after the last reviews (31 December). |
| `test_fresh_accounts.py` | A fresh install starts with no accounts; an old single-channel sign-in file still migrates. |
| `test_game_gate.py` | A game_only pack (gta6) is never used for a stream that reports another game; other packs keep their setting. |
| `test_gameplay.py` | Gameplay library: links, the queue job with a fake downloader, pieces for clips, the page. The drive is a temp folder. |
| `test_gemini.py` | Gemini before a download (clipper/gemini.py), against a server of our own. |
| `test_growth.py` | Results of our posts and what follows from them: readings, the fast lane, freshness, the layout test, the goal, the new score. |
| `test_imports.py` | TikTok import (clipper/imports.py). A fake yt-dlp and generated video: nothing is downloaded, posted or asked of an AI. |
| `test_insights.py` | YouTube's own numbers: the sign-in keeps posting whatever permission is given, and every answer of the API is handled. |
| `test_judge.py` | What the clip judge is asked, and what happens with its answer: the streamer's name in the title, advice for one streamer, misheard names, finished shows, and the line that gives a reason to follow. |
| `test_key_routes.py` | The Anthropic key routes mirror the write-only YouTube key pattern: the key goes in, is never returned. |
| `test_layout.py` | The split layout: graph text, real short renders, gameplay loudness, fallbacks, one render at a time. |
| `test_levels.py` | What Clipper does when a week misses the goal: one change at a time, measured on clips over 48 hours, taken back when it did not help. |
| `test_look.py` | The look of the page: one name, one logo, nothing from other sites, readable colours, and a settings list without lost sections. |
| `test_makers.py` | New videos of own streamers and of big creators (makers.py): fake YouTube, fake clock, no downloads. |
| `test_message.py` | The Super Chat card: which message is read, what is never shown, where the card stands, and both kinds of clips by turns. |
| `test_methods.py` | The most replayed curve of YouTube, a start without a filler word, whole sentences, and the second look at the finished clip. |
| `test_models_cmd.py` | `python -m clipper models`: hash check, skip when present, atomic rename, non-zero exit on mismatch (fake downloads). |
| `test_names.py` | Who and what a clip is about: the name list, the title check, titles in three languages, descriptions with checked handles. |
| `test_names_review.py` | Findings of the stage 3 review and test round: wrong handles, wrong people, clean words, mixed scripts, text from outside in prompts. |
| `test_no_answer.py` | The AI does not answer: the moment waits and is made later, instead of lying in the review list as a clip without a title. |
| `test_old_data.py` | Settings, clips, accounts and packs written before the split layout still load. |
| `test_pace.py` | Posting pace: the real worker, store and account registry on a fake clock with a fake uploader. |
| `test_platform.py` | Cross-platform behaviour: Windows / macOS / Linux branches are exercised on any host by patching sys.platform. |
| `test_review_31.py` | Findings of the last review before the launch, one test each. |
| `test_scout.py` | Automatic streamers: a fake YouTube, fake speech and a fake clock. No network, no AI. |
| `test_selftest.py` | The offline end to end smoke test, run exactly as a user would run it. |
| `test_series.py` | Stories in parts: what may become one, the order of posting through crashes, and what happens when a part is lost. |
| `test_setup_card.py` | First-run "Get set up" card: /api/setup data and the page wiring. |
| `test_setups.py` | Other viewers: the choices, the look for proof, the new playbook, the switch and the way back. YouTube, the listening and the AI are fakes. |
| `test_stock.py` | Free video libraries (clipper/stock.py), against a server of our own with the answers of Commons and Pexels. |
| `test_storage.py` | Finished videos on the USB drive. The drive is a temp folder; `stick.on` says whether it counts as mounted. |
| `test_story.py` | Story videos: the check of the AI's answer, the single clips, live windows, and picture and sound at each join. |
| `test_superchat.py` | Super Chats keep their mark and amount, live and in finished videos. |
| `test_tags.py` | Trending tags of the day, the shared YouTube search counter, and old snapshots. |
| `test_three_languages.py` | Spanish, French and Punjabi from the speech to the post, with the mixed speech of the USA, Quebec and Punjab. |
| `test_thumbs.py` | Automatic thumbnails: true words, the right moment, a picture that never costs a clip, and one try on YouTube. |
| `test_title_language.py` | The playbook decides the title language: shares from the winners, a minimum for each language, moved by own results. |
| `test_transcripts.py` | Transcripts: sounds go to the judge and never into captions, the same audio is sent once, one notice while they fail. |
| `test_trends_day.py` | The day of a planned stream: what stays when a source fails, what time it is for the clip judge, and what strangers can write into a prompt. |
| `test_trends_niche.py` | Trend radar for the niche: what is on topic, who wins, learning from our own posts, when the playbook is left alone. |
| `test_viewers.py` | The audience profile: what the AI may write, what the user decided, and who reads it. |
| `test_workflow.py` | The working day of the user: faults are told, uploads without an answer are asked about, posting can be stopped, and the data has a copy. |

## Everything else

| Where | What |
|---|---|
| `niches/<id>/pack.toml` | one kind of clipping: examples for the AI, title words, tags, limits |
| `niches/<id>/playbook.md` | advice for the judge; the daily research rewrites the user's copy, never this file |
| `niches/<id>/profile.json` | first facts about the viewers of a setup, each with its source |
| `config.example.toml` | every setting with its default and what it does |
| `assets/fonts` | fonts for captions and pictures, each with its licence |
| `docs/` | setup guides |
| `ai-usage.py` | prints how many tokens the AI used |
| `install.*`, `start.*` | installers and start scripts for macOS and Windows |
| `data/` | made at run time and never in the repository: database, clips, settings, sign-ins |
