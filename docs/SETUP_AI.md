# Connect the AI

The clipper uses Claude to judge each candidate moment, choose where the clip starts and ends, and write the title, description and tags. Choose one of two ways to connect it in Settings > Advanced > AI.

## Option 1: Claude Code

Uses your own Claude Code login. Usage counts against the limits of your own Claude plan.

1. Install Node.js if you do not have it, then run `npm install -g @anthropic-ai/claude-code`.
2. Run `claude` once in a terminal and sign in.
3. In the clipper, open Settings > Advanced > AI and choose Claude Code. `python -m clipper doctor` also reports whether the `claude` command was found.

## Option 2: Anthropic API key

Paste your own key from https://console.anthropic.com/ into Settings > Advanced > AI and press Save. Usage is billed per use by Anthropic, to your key. The key is stored in your operating system keychain (or a restricted file if there is no keychain) and is never shown again. Set a spending limit in the Anthropic console if you want a hard cap.

The "How the clipper talks to Claude" control has three choices: Auto (uses your API key when one is saved, otherwise Claude Code), Claude Code, and API key. Pick the model for the API key there too: Opus 5.5 is recommended, Sonnet 5.5 and Haiku 5.5 cost less. Press Test AI to make one tiny call and see that it works. You can also set the `ANTHROPIC_API_KEY` environment variable instead; the clipper only reads it.

## What gets sent

For each candidate moment the clipper sends text such as the stream title, category, a chat summary, a transcript with timestamps and a sensor timeline, plus a contact sheet of frames when frames are enabled. It does not send your keys or tokens.

## If the AI is unavailable

If the AI fails or times out, the clipper keeps the moment and tries again later, so no clip without a real title appears. Only when the AI is switched off, or you run with `--no-ai` or a past stream in the terminal, does it choose the range by simple rules and write a template text. Those clips wait for you to check them.

## Keeping usage under control

- Watch fewer streams at a time, and use the niche pack that fits each stream.
- Raise the minimum number of chat messages for a spike on very large chats.
- Turn frames off if you want smaller requests.
- For past streams, use `--max-clips` and a time range.

## Playbook

The playbook is a plain text file inserted into the AI prompt as "what is working now". The daily trend research rewrites it, and you can edit it by hand in Settings > Advanced > AI. Older versions are backed up first. See [NICHES.md](NICHES.md).
