![Elemente Clipper: finds the best moments in live streams and turns them into vertical clips](docs/images/banner.png)

# Elemente Clipper

Elemente Clipper watches live streams and finished videos (Twitch, YouTube, Kick), finds the moments people react to, and turns them into vertical clips with captions. You look at them on your own page and post them to YouTube Shorts and Instagram Reels, by hand or automatically. It runs on your own computer with your own accounts.

![The clips that are up next, each with its score, title and buttons to post or reject](docs/images/clips-dark.png)

<table><tr>
<td width="50%"><img src="docs/images/clips-light.png" alt="The same page in the light theme"></td>
<td width="50%"><img src="docs/images/gameplay.png" alt="Settings for the gameplay below the streamer"></td>
</tr><tr>
<td><img src="docs/images/look.png" alt="Settings for captions, clip length and loudness"></td>
<td align="center"><img src="docs/images/phone.png" width="230" alt="The clips on a phone"></td>
</tr></table>

The pictures show a demo with made-up clips. Its gameplay comes from Creative Commons videos on YouTube by Btx Soul Gamer, Fox - No Copyright Gameplay, MedG Academy and Kaiju - No Copyright Gameplay.

**Want to read the code?** [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains every file, how a clip moves through the program, and the rules the code has to keep.

## Our version of Operator Clipper

This app is based on [Operator Clipper](https://github.com/theoperatorlogs/operator-clipper) by [Operator Logs](https://theoperatorlogs.com). They built the base: recording streams, reading chats, finding moments with chat, sound and faces, judging with Claude, the review page, posting with limits, niche packs and the daily research. Thank you!

We wanted a channel that runs by itself, for viewers in any country, and learns from its own results. This is what we changed.

| | Operator Clipper | Elemente Clipper | Why |
|---|---|---|---|
| **Picture** | The whole stream, or the face camera on top and the streamer's own game below | The stream on top, separate gameplay below, captions on the border. Clipper finds free-to-use gameplay itself every day | There is always something moving, also when somebody only talks |
| **Choosing moments** | One AI decision | A second judge sees the finished cut without knowing the first one's reasons | A judge who chose a clip tends to like it |
| **Finished videos** | Chat, sound and faces. The spoken words only when a niche turns that on | Also the words from YouTube's own captions, and the places viewers replayed most | A video without chat gave us weak clips. With the words, the same test video gave a clear story |
| **Languages** | English first. Other languages can be set for a stream | 11 languages from speech to title. Hindi and Punjabi also in English letters | Viewers read captions the way they write |
| **Viewers** | A niche | Country, languages and niche together, with research for exactly those people | What works in Canada does not have to work in India |
| **Streamers** | You add them | You add them, or Clipper finds popular ones that fit and drops weak ones | Nobody has to look every day |
| **Big YouTubers** | Not included | New videos of creators who do not stream, at most 2 a day, with credit and link | Much of what people talk about is not live |
| **Thumbnails** | A frame of the clip | A made picture with the strongest face and words that were really said | A picture must not claim something false about a person |
| **Stories** | Single clips | Moments that belong together become one video, or part 1 and part 2 | A bet is only fun with its ending |
| **Super Chats** | Counted | The message is shown while the streamer reads it | Otherwise nobody knows what the answer is about |
| **Learning** | Daily research of what others post | Also reads the views of its own posts every hour, sets the next goal from them and changes one thing at a time | Advice from other channels is a start. Your own numbers are the proof |
| **When something breaks** | Without an answer from the AI, a simple cut by fixed rules | A slow AI, a full disk, a crash or a missing answer from YouTube: the clip waits and is made later | No lost clips, and none posted twice |
| **You and the phone** | Desktop messages | Also phone messages with a link, quiet at night | You decide about extra clips from anywhere |
| **Tests** | 10 test files | 54 test files, run on Linux for every change | So the next change does not break the last one |

**What we do not know yet:** whether these clips get more views than those of the original. We measure it, and we do not promise it.

### The big parts, and how they work

**A new layout.** The stream is on top (40%), gameplay is below (60%), and the captions sit on the border between them, so they cover neither. The gameplay plays at 10% volume. Clipper finds the gameplay itself, mostly Subway Surfers, and takes only videos their owners marked as free to use. Is the split picture really better than full screen? Clips outside of games with a clear face are made both ways by turns, and the results decide.
Files: `cutter.py`, `display.py`, `gameplay.py`, `finder.py`, `captions.py`

**A better research engine.** Once a day it collects the Shorts that win in your niche and compares each one with the size of its channel, so a small channel with a big hit counts more than a big channel with a normal day. It reads titles, lengths, topics, tags, comments, holidays and planned streams, and studies trendsetters like MrBeast. It also reads your own results.
Files: `trends.py`, `tags.py`, `viewers.py`, `insights.py`

**A planner you can check.** From this it writes the plan of the day: which moments to look for, how to begin, which titles work, what to avoid. Every line needs proof, such as a video with its views. A line without proof is marked as a rule of the craft. An AI reviewer compared the old and the new plan without knowing which was which: 32 against 45 of 60 points.
Files: `trends.py`, `growth.py`, `levels.py`

**Automation for each audience.** You choose the country, the languages and the niche. Clipper then looks for proof that this audience exists, and sets up the searches, streamers, title language, captions, tags and posting hours for it. Nothing about one country is fixed in the code. You can switch audiences and go back.
Files: `audience.py`, `setups.py`, `languages.py`, `scout.py`, `niches/`

### Working with the YouTube algorithm

Nobody outside YouTube knows the algorithm, and we have not cracked it. What YouTube says in public is that it follows the viewers: do they stay, or do they swipe away? So we work on that, and measure.

| What should happen | What Clipper does |
|---|---|
| People stop scrolling | No frozen first picture, no filler words at the start, a face or movement in the first second |
| People keep watching | The cut keeps the build-up and the payoff and ends when the moment is over. Gameplay always moves below |
| The right people see it | Title, captions and tags in the language of this audience, and only tags that are true for the clip |
| A hit gets more | When a clip runs at least 5 times better than usual, more clips of that streamer go out first |
| Fresh topics go out in time | Clips from a big live event go ahead of the others |
| Every week gets better | The goal is 20% above our own best clip. When a week misses it, Clipper changes one thing, measures it, and takes it back if it did not help |
| We learn where people leave | With the YouTube Analytics permission it reads how much of each clip is watched and where viewers go |

The goal is a goal, not a result. The page shows whether it was reached.

### Problems we solved

Found while the app ran on a real channel and in our own tests. The numbers were measured on our server.

| Problem | Cause | Now |
|---|---|---|
| **Clips started with a frozen picture.** 42 of 48 posted clips stood still at the start, about 1 second in the typical case | A stream recording shows no picture until its next full frame, and the cut began before it | The cut reads from 10 seconds earlier, and every finished clip is checked for a still start before it is stored |
| **The whole app stopped responding**, once for 3 hours | Memory. The soft limit slowed the program down until nothing moved, but never restarted it | One clip is rendered at a time, and a job that brings the program down three times is left out |
| **The disk filled up** with 22 GB of recordings | Old recordings were not deleted on every channel | Recordings go after a set number of hours. Finished videos move to a USB drive, used gameplay is deleted |
| **Clips were lost when the AI was slow** | A moment without an answer was given up | It waits and is made later. In a test with the AI slow for 2 hours, 0 of 30 live moments were lost |
| **The best part was missing**, or the clip began with "so, um" | The cut followed the AI's seconds exactly | The code knows where the payoff is, skips filler words and ends on a finished sentence |
| **A post could go out twice** after a crash in the middle of an upload | Nobody knew whether YouTube had taken it | The app asks YouTube, or you, before it tries again. 120 crashes on purpose: nothing twice |
| **"Sign in to confirm you're not a bot"** on YouTube | YouTube had blocked the server's IPv6 address | YouTube is reached over IPv4. No cookies needed |
| **The research found nothing** | YouTube's public channel lists stopped answering | The same lists come through the official API |
| **One damaged file stopped the research** | Files were trusted | A damaged file counts as empty or is set aside, and the run goes on |
| **Words on thumbnails said false things**, for example that a player is dead when only the game figure died | Lists of forbidden words never end | Some topics never go on a picture, and the second judge refuses words that could mislead about a person |
| **Finished videos gave weak clips** | Without a chat only movement was left to go by | The AI reads YouTube's own captions of the whole video first |
| **Too many clips were held back** | A joke was treated like an insult | Only a short list of serious things is held back |

Our new code brought faults of its own. Tests found them before they were live: a recording whose sound stopped for 20 seconds needed over 4 GB of memory to render (now under 0.7 GB), and captions came up to 2.8 seconds early when sound or picture started late.

**Not solved: the score.** The AI gave 157 of 167 posted clips 5 or 6 points, and those points did not predict the views. We built a new score that learns from the channel's own results. In its first exam it was not better than the old one, so it stays off until it passes with enough new clips.

It is open source under the same licence, GPL-3.0.

## Use it responsibly

Read this before you post anything.

- Only clip your own content, or content from creators who allow it, or content you are clipping inside a clipping campaign that gives you the right to do so.
- You are responsible for having permission for every stream and clip you process and post.
- You are responsible for following the terms of YouTube, Instagram, Twitch and Kick, including their rules on reused content, automation and API use.
- This tool does not grant you any rights to anyone's content. The license in this repository covers the software only.
- Descriptions and captions generated by the tool intentionally contain no promotional links. Do not add affiliate or spam links to them.
- Review before you post. The default posting mode for a new account is manual review, and you can keep it that way.

## What it does

- Watches live streams from Twitch, YouTube and Kick through streamlink, and keeps a rolling recording on disk. Other sites that streamlink supports are watched with audio detection only.
- Clips past streams too: paste a YouTube video, Twitch VOD or Kick video link and it scans the whole recording.
- Finds candidate moments from several signals: chat spikes (Twitch, YouTube and Kick chat), loudness, laughter, screams and cheers in the audio, facial expressions, motion and speech pace. The audio and face models run locally through MediaPipe.
- Sends each candidate window to Claude, which decides whether it is worth posting, picks the exact start and end, and writes a title, description and tags.
- Scores each clip on nine dimensions (hook, emotion, surprise, humor, clarity, payoff, talkability, shareability, rewatch) so you can sort by it. The score is a guide, not a prediction of how a clip will perform.
- Cuts the clip with ffmpeg into a 1080x1920 video, with the streamer on top, gameplay below and the spoken words as captions on the border. Without gameplay the stream fills the whole height.
- Gives you a local review page with a grid view and a swipe feed, in light and dark themes. You can edit titles, reject clips, and post.
- Posts to YouTube Shorts and Instagram Reels from accounts you connect, with per-account rules and pacing: manual or auto mode, daily limits, spacing, quiet hours and a minimum score.
- Applies a text watermark at post time, per platform and per account. The master clip is never modified. See [docs/WATERMARKS.md](docs/WATERMARKS.md).
- Uses niche packs (gaming, gta6, irl, podcast, events, custom) that hold the AI examples, themes, title keywords and hashtags for one kind of clipping. You can write your own. See [docs/NICHES.md](docs/NICHES.md).
- Runs a daily trend research pass that uses the official YouTube Data API to see what Shorts are doing well in your niche and rewrites an editable playbook that is fed to the AI judge.
- Stores secrets (Google client, YouTube sign-ins, Instagram tokens, API keys) in the operating system keychain: macOS Keychain or Windows Credential Manager.
- Has copyable links for posted clips.

## Requirements

- Linux, macOS 13 or newer, or Windows 10 or 11 on x64. We run and test it on Linux; the installers are for macOS and Windows.
- Python 3.13 and ffmpeg. The installers add them if they are missing (Homebrew on macOS, winget on Windows).
- An AI connection, one of:
  - Claude Code, using your own Claude Code login, or
  - an Anthropic API key of your own.
- For YouTube posting: your own Google Cloud OAuth client (Desktop app). See [docs/SETUP_YOUTUBE.md](docs/SETUP_YOUTUBE.md).
- For Instagram posting: your own Meta app and an Instagram professional account. See [docs/SETUP_INSTAGRAM.md](docs/SETUP_INSTAGRAM.md).
- Optional: whisper.cpp (`whisper-cli`) for transcript captions and podcast mode.

Nothing is shared between users. Everyone uses their own accounts and keys.

## Quick start

### macOS

1. Download this repository: on https://github.com/randhawa2132/elemente-clipper click Code, then Download ZIP, and unzip it (or `git clone https://github.com/randhawa2132/elemente-clipper.git`). Open a Terminal in the folder.
2. Run `./install.sh`. It installs Python 3.13 and ffmpeg with Homebrew if they are missing, creates `.venv`, installs the Python packages, downloads the two MediaPipe models, creates `config.toml` from `config.example.toml`, and runs the setup check.
3. Read the output of the setup check. It says exactly what is missing. You can run it again at any time with `.venv/bin/python -m clipper doctor`.
4. Double-click `start.command`, or run `.venv/bin/python -m clipper start`. This starts the watcher and the review page together and opens http://127.0.0.1:8765 in your browser.
5. Follow the first run walkthrough below.

If macOS blocks `start.command` the first time, right-click it, choose Open, and confirm.

### Windows

1. Download this repository: on https://github.com/randhawa2132/elemente-clipper click Code, then Download ZIP, unzip it, and open the folder.
2. Double-click `install.bat`. It runs `install.ps1`, which installs Python 3.13 and ffmpeg with winget if they are missing, creates `.venv`, installs the packages, downloads the two MediaPipe models, creates `config.toml`, and runs the setup check. If you prefer a terminal, run `powershell -ExecutionPolicy Bypass -File install.ps1`.
3. Read the output of the setup check. You can run it again with `.venv\Scripts\python -m clipper doctor`.
4. Double-click `start.bat`, or run `.venv\Scripts\python -m clipper start`. This starts the watcher and the review page together and opens http://127.0.0.1:8765 in your browser.
5. Follow the first run walkthrough below.

Windows may show a SmartScreen or Defender warning for the scripts. See Troubleshooting.

## First run walkthrough

1. Add the AI. A "Get set up" card at the top of the review page lists the three first steps (AI, account, stream) and links to each one; it disappears when all three are done. Open Settings > Advanced > AI and choose one option.
   - Claude Code: install it with `npm install -g @anthropic-ai/claude-code`, then run `claude` once in a terminal and sign in. The clipper uses that login.
   - Anthropic API key: paste your own key. Usage is billed per use by Anthropic.
   More detail is in [docs/SETUP_AI.md](docs/SETUP_AI.md).
2. Add an account. Open Settings > Accounts. For YouTube, upload your Google OAuth client JSON and sign in. For Instagram, paste your access token. Keep the account in manual mode at first. Guides: [docs/SETUP_YOUTUBE.md](docs/SETUP_YOUTUBE.md) and [docs/SETUP_INSTAGRAM.md](docs/SETUP_INSTAGRAM.md).
3. Add a stream. Open Settings > Streams, paste a channel link, and pick a niche (or leave it on Auto). To clip a past stream, use Settings > Past streams. You can also pass a link on the command line with `python -m clipper vod <url>`.
4. Review. Clips appear on the review page as they are made. Watch them, edit the title, reject the ones you do not want. A clip below your minimum score is kept on disk but marked rejected.
5. Post. Press the post button on a clip for the account you want. When you trust the results, you can switch an account to auto mode and set its daily limit, spacing and quiet hours.

Command line reference: [docs/COMMANDS.md](docs/COMMANDS.md).

## Troubleshooting

1. ffmpeg is missing. Run `python -m clipper doctor`. On macOS install it with `brew install ffmpeg`. On Windows run `winget install Gyan.FFmpeg`, then open a new terminal so the PATH change applies. Run the installer again if you are unsure.
2. Wrong Python version. The project targets Python 3.13. Check with `python --version` inside the virtual environment. If the installer picked another Python, delete `.venv` and run the installer again.
3. Keychain prompts. macOS may ask for your login password when the clipper reads a secret, and Windows may ask the first time Credential Manager is used. Choose Always Allow on macOS if you trust the prompt. If you cannot use the keychain, the app falls back to a restricted local file under `data/secrets`, and you can force that with the environment variable `CLIPPER_SECRETS=file`.
4. Google `invalid_grant` or a login that expires after 7 days. While your OAuth app is in Testing status, Google expires the sign-in after 7 days. Publish the app to Production in the Google Cloud console, then sign in again. See [docs/SETUP_YOUTUBE.md](docs/SETUP_YOUTUBE.md).
5. Instagram permission errors. Check that the account is a professional account, that the token includes the content publishing permission, and that the account is added as a tester on your Meta app. Generate a new token and use Replace token on the Accounts page. See [docs/SETUP_INSTAGRAM.md](docs/SETUP_INSTAGRAM.md).
6. Port 8765 is already in use. Another copy of the clipper or another program holds the port. Close the other copy, or start the review page on another port with `python -m clipper review --port 8766`.
7. Claude usage limits. With Claude Code you share the limits of your own plan. If clips stop getting titles, you may have hit a limit. Wait for it to reset, lower the number of streams, or switch Settings > Advanced > AI to an Anthropic API key. When the AI fails, the clipper falls back to a plain heuristic range and templated text rather than dropping the clip.
8. Windows Defender or SmartScreen warns about the scripts. The installer and start scripts are plain text and unsigned, so Windows may warn about them. Open them in a text editor to read them first. If you are comfortable, choose More info and Run anyway. If your policy blocks scripts, run the installer from PowerShell with `-ExecutionPolicy Bypass` as shown above.

More answers are in [docs/FAQ.md](docs/FAQ.md).

## Costs you should expect

The software is free. These are the costs that come from the services it uses:

- Anthropic usage. Every candidate moment sent to Claude uses tokens, and frame images and transcripts add to that. With Claude Code this counts against your plan's limits. With an API key it is billed per use by Anthropic. Watching many streams for many hours uses more than watching one.
- Your own API quotas. The YouTube Data API has a daily quota per Google Cloud project, and each upload and each trend research run uses part of it. Instagram limits how many posts an account can publish in 24 hours.
- Your computer. Recording, audio analysis, face reading and rendering use CPU and disk. Old recording segments are pruned automatically after the number of hours set in the config.
- Optional services you bring yourself, such as a separate YouTube API key for trend research. That key uses the same free quota system.

The clipper does not promise any views, earnings or growth. What a clip earns is decided by the platforms and your audience.

## Project layout

```
clipper/          the application code (watching, detection, AI judge, cutter, review page, posting)
niches/           built-in niche packs: gaming, gta6, irl, podcast, events, custom
assets/           fonts for the captions and the watermark
docs/             setup guides, niches, watermarks, FAQ, commands
config.example.toml   copied to config.toml by the installer
install.sh        macOS installer
install.bat       Windows installer launcher (runs install.ps1)
install.ps1       Windows installer
start.command     macOS start script (double-click)
start.bat         Windows start script (double-click)
data/             created at run time: database, recordings, clips, your settings (git ignored)
models/           the two MediaPipe models, downloaded by the installer (git ignored)
```

## License

Elemente Clipper is licensed under the GNU General Public License version 3. See [LICENSE](LICENSE). Third party components and their licenses are listed in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## Credits

Built by Operator Logs: https://theoperatorlogs.com

Thanks to the people behind streamlink, FFmpeg, whisper.cpp, MediaPipe, Pillow, NumPy and the other open source projects this tool stands on. Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md). To report a security issue, see [SECURITY.md](SECURITY.md).
