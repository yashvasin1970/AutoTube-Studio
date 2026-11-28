# AutoTube: autonomous YouTube Shorts and long-video studio

AutoTube turns "make a video" into a finished, uploaded YouTube video with no manual steps:

1. **Topic**: the AI writer (Google Gemini on its free tier, or Claude) picks a fresh topic, rotating through your content pillars and avoiding repeats. You can also give it a topic or queue topics in `topics.txt`.
2. **Research** (optional): the AI fact-checks with live web search and keeps the sources.
3. **Script**: a hook-first script plus title, description, tags, hashtags and chapters for long videos.
4. **Voiceover**: free Microsoft neural voices (edge-tts) with word-level timing.
5. **Footage**: matching clips for every line: real mission footage from NASA's public-domain library (no key) plus Pixabay/Pexels stock (free keys). A quality check scores how well the footage fits the script.
6. **Captions**: Shorts get big centered words with the spoken word highlighted; long videos get bottom subtitles. Ranked countdowns ("Top 5 …") also get a title bar and a popping **#5 → #1** badge with each item's name.
7. **Audio**: background music ducks under the voice, and the mix is normalized to YouTube's -14 LUFS.
8. **Render**: 1080×1920 Shorts or 1920×1080 videos (H.264/AAC), plus a thumbnail.
9. **Upload**: to your channel through the official YouTube API, on a schedule.

## Quick start

1. **Add your keys** to `.env` (open it with Notepad, paste each key right after its `=`, save):
   - `GEMINI_API_KEY` writes the scripts for free. Sign in at <https://aistudio.google.com> with a Google account and click **Get API key**.
   - `PIXABAY_API_KEY` provides free stock footage. Sign up at <https://pixabay.com>, then open <https://pixabay.com/api/docs/> and copy the key shown next to **key (required)**. A `PEXELS_API_KEY` also works, but Pexels paused new API keys in November 2026. Without a footage key, videos use animated gradient backgrounds.
2. **Open the studio**: double-click **AutoTube Studio** on your Desktop (it's also in the Start menu). It opens in its own window after a couple of seconds.
3. Choose **Short** or **Long**, leave the topic empty, and click **Generate video**. Finished videos appear in `output\`.

To try it without any keys, tick **Demo mode**. It renders a sample Short about octopuses.

**About the AutoTube Studio app**
- It's a window of its own, with its own taskbar button. Clicking the icon again brings the open window to the front.
- Closing the window never stops a video that's being made. The studio finishes in the background and quits by itself about 5 minutes after the window is closed.
- The daily autopilot is separate: it keeps running whether the app is open or not.
- **Open on YouTube** links open in your normal browser, where you're signed in.
- **Under the progress bar** is the making-of of the video being made (or the last one). It covers videos you start and the background autopilot's:
  - each step as it happens, from topic to upload;
  - where the topic came from, and the script;
  - a strip of every shot, with the ones the AI check swapped in tagged NEW and the shots it threw out, with its reasons;
  - the thumbnail and the result: a Play button, or why it failed and whether its topic went back to your list.
- If the icon goes missing, run `autotube install-app` (or `setup.bat`) to create it again.
- `Start Dashboard.bat` still works: it opens the same studio in your browser, with a console window.

## Install on another computer (Windows)

1. **Get the folder.** This `Youtube Automation` folder is on your OneDrive Desktop. On the other PC, sign in to OneDrive with the same Microsoft account and it appears on the Desktop. Without OneDrive, copy the folder over with a USB drive; you can leave out `output\`.
2. **Double-click `Install AutoTube.bat`** in the folder and keep its window open for 5–10 minutes. It installs Python and FFmpeg if they're missing, installs AutoTube into `C:\Users\<you>\AutoTube`, brings your video history, puts the **AutoTube Studio** icon on the Desktop, and opens the Studio.
3. In AutoTube Studio, click **Connect YouTube**. Your keys (`.env`) and YouTube files (`credentials\`) came with the folder; keep them private.

Your video history comes from the `backup` folder. The autopilot keeps that copy up to date (or run `autotube backup`), and the installer never overwrites a history that's already on the new PC. `Install AutoTube.bat` is safe to run again; it skips what's already installed.

**Two computers working together** (both signed in to the same OneDrive, so they share this folder): they split the daily videos and keep each other informed. `autopilot.computers` in `config.yaml` says who makes what, by Windows computer name. Now: **YASHVASIN makes the Shorts, any other computer makes the long videos.**
- Every few minutes each computer writes a small note in `shared\computers\` (what it makes, when it was last on, what it's making, its latest videos), and the other one reads it.
- AutoTube Studio shows the other computer under the Autopilot schedule, and its time slots are greyed out ("other PC").
- Until the second computer has run AutoTube, this one makes everything. If a computer is off, its videos wait for it. If it isn't seen for `computer_gone_days` (7), the other one makes them again.
- Each computer keeps its own history copy in `backup\<computer name>`.
- Install the second computer from the OneDrive folder (not from a downloaded zip, whose copy can't talk to this one). To go back to one computer making everything, remove `computers:` from `config.yaml`.
- Without a split (`computers:` empty), run AutoTube on one computer at a time, or both make and upload the same videos.

**Updates load by themselves.** A change to AutoTube's code in this folder (made on either computer, or by Claude) reaches every computer that runs from the OneDrive folder. The running autopilot and AutoTube Studio notice it and restart themselves to load it:
- only between videos, never while one is being made or uploaded;
- only after the files have stopped changing for 10 minutes (OneDrive may still be bringing the rest);
- only if the new version loads without errors (otherwise the log says so and the running version keeps going; running `setup.bat` usually fixes it).

The Studio window stays open and its page reloads itself. To turn this off, set `autopilot.restart_on_update: false` in `config.yaml`.

## Command line

Run these from this folder (`autotube.bat` uses the app's own Python):

| Command | What it does |
|---|---|
| `autotube make --format short` | Make one Short (the AI picks the topic) |
| `autotube make --format long --topic "How GPS works"` | Make a long video on your topic |
| `autotube make -f short -n 3` | Make three Shorts in a row |
| `autotube make -f short --upload --publish-at "2026-11-20 18:00"` | Upload now, go public at that local time |
| `autotube schedule 21 22 23 --times 12:00,19:00` | Upload library videos #21–23, set to go public at those times, one slot after another from tomorrow |
| `autotube make -f short --demo` | Test the pipeline with the built-in sample script (no AI key) |
| `autotube make -f short --script "output\<folder>\script.json"` | Render a saved script again, for example after you edited the wording in Notepad |
| `autotube learn` | Study your channel's videos and views. New topics and scripts then follow what your audience watches (also refreshed weekly on its own) |
| `autotube ideas -n 10` | Brainstorm 10 new topics from the channel profile and queue them in `topics.txt` |
| `autotube app` | Open AutoTube Studio in its own window (what the Desktop icon runs) |
| `autotube install-app` | Create the AutoTube Studio icon on the Desktop and in the Start menu |
| `autotube dashboard` | The same studio in your browser (keeps running until you close the console) |
| `autotube autopilot` | Run the schedule from `config.yaml` until stopped |
| `autotube install-startup` | Start the autopilot silently at every Windows login |
| `autotube auth` | Connect your YouTube channel (one time) |
| `autotube upload 12` | Upload library video #12 |
| `autotube list` | Show recent videos and their status |
| `autotube voices` | List English voices (`--lang hi-` for Hindi, and so on) |
| `autotube doctor` | Check the setup |

## Make it fully autonomous

1. Connect YouTube (next section) and set `upload.enabled: true` in `config.yaml`.
2. Edit `autopilot.schedule` in `config.yaml`. It's currently set to **2 Shorts (09:00, 18:00) and 2 ten-minute videos (12:00, 20:00) every day**. Uploads go to your YouTube **drafts** (`privacy: private`): review them in YouTube Studio → Content and set Visibility to Public. Set `privacy: public` to publish straight away. Public uploads are blocked automatically when the footage score is below `min_footage_match`.
3. Start the autopilot in one of these ways:
   - Double-click **`Start Autopilot.bat`**. It runs hidden in the background; starting it twice is harmless.
   - Run `autotube install-startup` once. The autopilot then starts hidden every time you log in (already set up on this PC).
   - Or turn on the **Autopilot** switch in AutoTube Studio. That one runs inside the studio: it keeps going after you close the window, but stops when you turn it off or restart the PC.

   Only one autopilot runs at a time. If you start `Start Autopilot.bat` while the studio's switch is on, it waits and takes over as soon as you turn the switch off. After an app update, turn the switch off (if it's on) and double-click `Start Autopilot.bat`, so the autopilot runs the new version.

If the PC is off, asleep or signed out at a scheduled time, the autopilot makes that video as soon as it runs again, up to 24 hours later (`autopilot.catch_up_hours`). Missed videos are made one after another, oldest first. A failed video is retried once after 20 minutes. If it failed because of a temporary problem (Google's free AI busy, the free voice service or the internet down), the autopilot keeps trying for up to 4 hours: after 20, 30 and 45 minutes, then every hour (`autopilot.busy_retry_hours`). After the PC wakes up, it first waits up to 10 minutes for the internet. A video that stops before the end continues where it left off on its next try, instead of starting over. This covers a failed voice line, the AI being busy, or the PC shutting down or signing out mid-video. The next try keeps the same script and reuses the voice lines, footage and shots that were already finished. A video cut off by a shutdown is noticed as soon as AutoTube runs again. Unfinished work is kept for 3 days, and recorded voice lines for 14 days. A video that's already on your channel is never uploaded a second time automatically.

A failed video never loses its topic. The topic goes back to the top of `topics.txt` (including one the AI picked itself), so the retry makes the same video. A video cut off when the app or PC was closed gives its topic back too, a few hours later. The one exception: a topic that fails twice for a reason that may be its own, for example the AI refusing it, is dropped, so it can't block the list.

To steer topics, add lines to `topics.txt`, one per line. Prefix a line with `short:` or `long:` to target a format. Queued topics are used before the AI invents new ones.

**Coming up.** Under the Autopilot switch, AutoTube Studio lists the queued Shorts and long videos in the order they'll be made, with the planned time of each one while the autopilot is on. Click a topic to see the facts it will use. Countdown topics, which get rank badges, are tagged. **Generate video** with an empty topic box also takes the next topic from this list.

**Daily topic research.** A scheduled task in the Claude app, "Daily YouTube topic research", runs every morning at about 8 AM, before the first video at 9. It searches the web for the latest science, tech and space news and picks the stories that fit the channel. It adds them to the top of `topics.txt` with their key facts and dates, because the free AI writer can't search the web itself. That's normally 2 Shorts and 2 long topics, the same number the autopilot uses each day, with a "Top 5" countdown about every other day.
- **It keeps the list moving.** When 10 or more Shorts or 6 or more long topics are already waiting, it adds at most one of that kind, so older topics still get made. It skips weak news instead of padding, and clears out stale news topics after 14 days.
- **It needs the Claude app open.** If the app is closed at 8 AM, the task runs the next time you open it.
- **You control it** from **Scheduled** in the Claude app's sidebar: pause it, change the time, or run it now.

## Connect YouTube (one-time, about 10 minutes)

1. Open <https://console.cloud.google.com/> and create a project.
2. In **APIs & Services → Library**, enable **YouTube Data API v3**.
3. Under **OAuth consent screen** (Google Auth Platform), choose **External**, fill in the app name and your email, and add your Google account as a test user.
   Then, on the **Audience** page, either:
   - click **Publish app** (moves it to "In production"; the login then lasts indefinitely), or
   - if Google won't let you publish, add your Gmail under **Test users → Add users**. This works too, but in Testing mode Google ends the login every 7 days. The dashboard then shows **Connect YouTube** again; click it and sign in. Videos that couldn't upload in the meantime upload automatically afterwards.

   When you sign in you'll see an "unverified app" warning. That's expected for your own app: click *Advanced → Go to AutoTube*.
4. Under **Clients**, choose **Create client → Desktop app**. Download the JSON and save it as `credentials\client_secret.json`.
5. In the dashboard, click **Connect YouTube** (or run `autotube auth`) and sign in with the account that owns the channel.
6. Set `upload.enabled: true` in `config.yaml`.

If Google shows **"Error 403: access_denied … can only be accessed by developer-approved testers"**, your Gmail isn't on the Test users list yet (or the app isn't published). Fix that on the Audience page and connect again.

**YouTube limits to know:**
- YouTube's documentation says uploads from Google projects that haven't passed **YouTube's API compliance audit** can be **locked to private**. In a real test on 2026-11-11, a public upload from this app's project stayed public; it was checked anonymously for 10 minutes. So public uploads may simply work for you. If a video ever shows as **Private (locked)** in YouTube Studio, YouTube has started enforcing it. Then either:
  - request the free audit (YouTube API Services audit and quota extension form), or
  - upload the finished videos yourself in YouTube Studio (drag in `video.mp4` and copy the title and description from `description.txt`), with `upload.enabled: false`.
- Upload quota: recent sources report a default of about 100 API uploads per day per project (it used to be about 6). Your project's real number is in Google Cloud Console → APIs & Services → YouTube Data API v3 → Quotas.
- Custom thumbnails (long videos) need a phone-verified channel.

## Choosing the AI writer (and costs)

Set `llm.provider` in `config.yaml`:

| | `gemini` (default) | `claude` |
|---|---|---|
| Cost | Free tier (no card needed) | Paid, roughly $0.30–0.70 per Short with Opus 5.5 |
| Key in `.env` | `GEMINI_API_KEY` | `ANTHROPIC_API_KEY` |
| Limits | Daily request caps per model (each video uses 2–3 requests) | Pay-as-you-go |
| Writing and fact-checking | Good | Best; built-in web research |

Things to know about Gemini's free tier:
- Google sets the daily caps per model and changes them over time; check your current limits in AI Studio. When the main model (`gemini_model`) hits its cap, the app switches to `gemini_fallback_models`. Caps reset at midnight Pacific time.
- On the free tier, Google may use your prompts and responses to improve its products. Scripts about public topics are usually fine; don't put private information into topics.
- The web research step is off by default (`llm.research: false`), because Google Search grounding may not be included in the free tier.

Everything else is free: the voice (edge-tts), Pexels/Pixabay footage and the YouTube API.

## Channel posts

Every new video comes with a ready-to-paste post for your channel's **Posts** tab: a few lines written with the script (a question or surprising fact, a teaser and a question for comments), the video's link once it's uploaded, 3 hashtags, and a square picture (1080×1080) in the thumbnail style. YouTube doesn't let apps publish posts, so you paste it yourself:

1. Publish the video in YouTube Studio first, so the link works.
2. In AutoTube Studio, click **Post** on the video, then **Copy text** and **Open my Posts tab**.
3. Click **Create post**, paste the text, and add the picture: **Show picture in folder** opens it in File Explorer, ready to drag in.

The post is also saved in the video's `.txt` in the Desktop videos folder, next to `… (post picture).jpg`. If YouTube doesn't show a **Create post** box on your Posts tab, turn on advanced features in YouTube Studio (Settings → Channel → Feature eligibility).

## Shorts upload tips (built in)

From the November 2026 "right way to upload Shorts" changes:

- **Titles that pay off at the end**: a Short's title keeps its question, plus a short promise that the answer comes at the end ("Why Is Tejas Built to Be Unstable? The Reason Is Genius"). The last scene delivers it. No "watch till the end" bait.
- **Cover frame**: the designed thumbnail is the Short's very last frame (0.1 s, `formats.short.thumbnail_last_frame`). YouTube only lets you choose a Short's cover in the app: edit the Short, tap the thumbnail and slide to the very end. A cover helps Shorts show up on the home page next to long videos.
- **Related video**: each Short names the best-matching long video already on your channel. Add it as the Short's related video in the YouTube app or Studio; YouTube's API can't set it.
- **Publish at your viewers' peak**: list times in `upload.shorts_publish_times`, about an hour before your viewers' busiest time (YouTube Studio → Analytics → Audience → "When your viewers are on YouTube"). Each Short is then uploaded as private and goes public by itself at the next free time, one Short per time. Shorts whose footage doesn't fit well enough stay private drafts. Empty `[]` = drafts you publish yourself.
- Already done: only a few hashtags (#Shorts plus 3) and the right category.

The Studio's **Post** button shows these steps for each Short, next to its channel post.

## Customize (`config.yaml`)

- **Channel**: name, audience, tone, and the **pillars** the autopilot rotates through (Facts & explainers, Tech & AI explainers). Add or replace pillars freely.
- **Voice**: any edge-tts voice (`autotube voices`) and its speed. `provider: sapi` uses the offline Windows voice.
- **Formats**: Short length (`formats.short.target_seconds`, now 60 s: breakout Shorts in this niche mostly run 50–90 s), long length (10 min), how often footage cuts, caption style.
- **Video style** (from November 2026 research into which faceless videos in this niche get views): each video is built around one surprising question or problem. Titles are that question ("Why Is India's Pralay Missile So Hard to Intercept?"), never "… Explained" or news-headline wording, and must stay literally true. Every video opens with big hook text on its very first frame, for the first 2–3 seconds (`hook_text` in `script.json`, e.g. "DODGING AIR DEFENSE / BY DESIGN"). Topics in `topics.txt` work best phrased the same way.
- **Music**: drop royalty-free tracks into `assets\music\`, for example from the YouTube Audio Library (YouTube Studio → Audio Library). A random track is picked per video.
- **Captions and thumbnails**: font files and colors. Poppins and Anton are included under the SIL Open Font License.
- **Rank badges**: when a script counts down a ranked list, the AI marks each item and the video shows a title bar plus a big badge (#5 … #1) with the item's name. Change the badge colour with `captions.rank_color`. To get more of these, queue topics like `short: Top 5 Fastest Fighter Jets` in `topics.txt`.
- **Language**: set `channel.language`, `channel.language_name` and a matching voice (for example `hi-IN-MadhurNeural`) to make videos in another language.

## Play it safe

- **Review before going public.** Uploads default to *private* (your drafts), so you can check facts and quality first. Research lowers the error rate, but AI can still get things wrong.
- **AI visual check.** Before rendering, the AI looks at one frame of every shot (cropped as viewers see it) next to the narration heard over it. It replaces shots that are wrong or misleading (a swimming pool for a submarine, the Moon for Venus), that show text, logos or a talking head, and it picks the thumbnail frame. It costs about 1–3 AI requests per video; turn it off with `visuals.ai_check: false`.
- **Footage quality check.** Each video gets a footage score (`footage_match` in its `metadata.json`). It's the share of shots that clearly match the script and actually show the main subject. Below `min_footage_match` (0.6), a public or scheduled upload is held for review. Free stock sites have almost no real military hardware footage, so defense topics often score low.
- **Monetization.** YouTube does not monetize mass-produced, repetitive ("inauthentic") content. Keep topics varied and quality high, and add your own touch where you can.
- **AI disclosure.** Descriptions note the synthetic voice. If a video ever shows realistic AI-generated people or events, set `upload.contains_synthetic_media: true`.
- Stock footage credits are added to every description automatically.

## Troubleshooting

| Problem | Fix |
|---|---|
| `No Gemini API key found` | Add `GEMINI_API_KEY` to `.env`, or use `--demo` |
| `Gemini's free daily limit is used up` | Wait until midnight Pacific time, or make fewer videos per day |
| `Gemini rejected the API key` | Copy the key again from AI Studio; paste it with no spaces or quotes |
| Log says a Gemini model `is overloaded or too slow` | Normal on the free tier at busy times. The app moves on to the next model in `gemini_fallback_models` by itself |
| `No Gemini model could answer right now` | Google's free tier is busy. Nothing to fix: the autopilot keeps retrying that video for up to 4 hours. For a video you started yourself, try again later |
| A scene shows the wrong kind of footage | Open the video's `script.json`, change that scene's `visual_queries`, and re-render with `--script` |
| Videos have gradient backgrounds | Add a Pixabay (or existing Pexels) key to `.env` |
| `edge-tts failed` or `No audio was received` | The free voice service has bad moments. Each sentence gets 8 tries over about 2 minutes, and the autopilot retries the video for up to 4 hours. If it keeps failing for days, set `voice.provider: sapi` (offline Windows voice) |
| `ffmpeg was not found` | `winget install Gyan.FFmpeg`, or set `FFMPEG_PATH` in `.env` |
| YouTube `quotaExceeded` | Daily API quota used up. It resets at midnight Pacific time |
| Login expired after a week | Publish the OAuth app ("In production"), then run `autotube auth` again |
| AutoTube Studio shows "has stopped", or the icon shows an error | Click the AutoTube Studio icon again; an open window reconnects by itself. If it keeps failing, run `setup.bat` once. The error message names the log file |

Logs are in `C:\Users\<you>\AutoTube\logs\`, and each video folder also has its own `log.txt`.

## Where things live

```
Desktop and Start menu:
  AutoTube Studio       the app: opens the studio in its own window
Youtube Automation\
  Start Dashboard.bat   opens the studio in your browser instead
  autotube.bat          command line entry point
  Install AutoTube.bat  one-click install on another computer (Python, FFmpeg, AutoTube, history, icon)
  setup.bat             reinstall Python packages (and the AutoTube Studio icon) if ever needed
  backup\               copy of each computer's video history, for another computer (updated automatically)
  shared\computers\     each computer's status note, so two computers can split the work
  config.yaml           all settings
  .env                  your API keys (keep private)
  topics.txt            optional topic queue
  assets\fonts, assets\music, assets\autotube.ico (the app icon)
  credentials\          YouTube OAuth files (keep private)
  output\               finished videos: video.mp4, thumbnail.jpg, script.json, description.txt
  autotube\             the app's source code
C:\Users\<you>\AutoTube\  Python environment, footage cache, temp renders, history database, logs,
                          and app-window\ (the app window's own browser profile)
```

The Python environment and cache live outside OneDrive on purpose, so gigabytes of temporary video don't sync. They're also outside AppData: apps installed from the Microsoft Store (including the Claude desktop app) get their AppData writes redirected into a private folder that other programs can't see.
