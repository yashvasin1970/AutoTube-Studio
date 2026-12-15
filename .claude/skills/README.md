# YouTube skills

The twelve `yt-*` skills here come from
[pedrambuilds/youtube-agent-skill](https://github.com/pedrambuilds/youtube-agent-skill)
(commit 81ff0e0, MIT licence: see `LICENSE-youtube-agent-skill`).

Claude Code loads them for any chat opened in this folder: type `/yt-script`,
`/yt-title`, `/yt-thumb`, `/yt-shorts`, `/yt-seo`, `/yt-hook`, `/yt-human`,
`/yt-reply`, `/yt-retention`, `/yt-ideas`, `/yt-stats` or `/yt-plan`.

- The scripts need Python 3; `/yt-thumb` and `/yt-shorts` also need ffmpeg.
- `/yt-retention`, `/yt-reply`, `/yt-stats`, `/yt-plan` and `/yt-ideas` read
  YouTube Studio or YouTube through Chrome: connect Google Chrome in Claude under
  Customize, then Connectors.
- They keep your voice, channel and retention notes in `~/.claude/youtube/`.
- Nothing is uploaded or posted without your yes.
