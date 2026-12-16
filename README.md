# AutoTube: autonomous YouTube Shorts and long-video studio

AutoTube turns "make a video" into a finished, uploaded YouTube video with no manual steps:

1. **Topic**: the AI writer (Google Gemini on its free tier, or Claude) picks a fresh topic, rotating through your content pillars and avoiding repeats. You can also give it a topic or queue topics in `topics.txt`.
2. **Research** (optional): the AI fact-checks with live web search and keeps the sources.
3. **Script**: a hook-first script plus title, description, tags, hashtags and chapters for long videos.
4. **Voiceover**: free Microsoft neural voices (edge-tts) with word-level timing.
5. **Footage**: matching clips for every line. For each machine the script names (BrahMos, INS Visakhapatnam, Pinaka…) the app first takes the photos and videos filed under its Wikipedia article and its Wikimedia Commons category, which really show that machine and are mostly the Indian government's own media (GODL-India). Then come word searches on Commons, NASA's public-domain library (space topics only) and Pixabay/Pexels stock (free keys). A quality check scores how well the footage fits the script.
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
- **The health bar** (bottom left) is one score from 0 to 100% for whether videos are going out. It's green from 85%, amber from 60% and red below that. It's built from 8 checks, weighted by how much each one stops videos:
  - Autopilot on (25);
  - YouTube connected, with no failed uploads waiting (20);
  - the last 5 videos made without errors (20);
  - the AI writer's key (15);
  - disk space (10);
  - FFmpeg (10);
  - a stock-footage key (5);
  - Wikimedia not asking the app to slow down (5).

  A check that needs a look counts half, and a failing one counts nothing. When the bar is closed, it lists only the checks that need a look and why; click it to see all 8.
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

**It updates itself from GitHub.** Every 6 hours, between videos, the autopilot asks GitHub for a newer version of AutoTube. It downloads it, checks that it loads on this PC (installing a new package first if needed) and copies it in, never touching `config.yaml`, `.env`, your sign-in, music or videos; then the restart above loads it. A file you changed on this PC is never overwritten: the update waits and the log says which file. Turn it off with `updates: from_github: false` in `config.yaml`.

**Get the latest version from GitHub now.** Double-click `Update AutoTube.bat`. It downloads the newest AutoTube, copies it over this folder, keeps your `config.yaml`, `.env`, YouTube sign-in, music and videos, turns on `self_heal` if it's missing and installs any new packages. Then close and reopen AutoTube Studio or the Autopilot.

**A stuck video doesn't stop the channel.** If a video makes no progress for 45 minutes (`autopilot.stuck_minutes`), the autopilot writes in the log where it got stuck (the step, and the line of code it was waiting in), stops the programs it started (ffmpeg and the like) and counts it as a failed try, so it is made again later like any failed video. If that doesn't free it, the autopilot (or AutoTube Studio) restarts itself. A slow video that keeps making progress is never stopped.

**The YouTube skills run on every video.** The skills in `.claude/skills` (see its README) also check each video as it is made (`youtube_skills` in `config.yaml`):
- **yt-human** takes the AI tells out of the narration before the voice is recorded, and out of the description and channel post (em dashes, words like "delve" or "leverage", filler like "in today's video", hidden characters), and scores how human the script reads;
- **yt-title** swaps a title YouTube would refuse, or one a phone cuts off, for one of the script's other titles that passes;
- **yt-seo** keeps the description, chapters, hashtags and tags to YouTube's rules.

AutoTube Studio's making steps (Script, Thumbnail) say what they changed. A check that can't run never stops a video.

**It fixes itself.** When something goes wrong that AutoTube can fix on its own, it fixes it and tries again, without waiting for you (`self_heal` in `config.yaml`):
- **The disk is full:** it deletes old work folders of stopped videos and the least-used half of the footage and voice cache, then makes the video again.
- **A Python package is missing** (often right after an update): it installs `requirements.txt` again. An update that needs a new package gets it installed before it loads.
- **A cached clip, picture or voice file is broken** (cut off by a crash, a full disk or OneDrive): it deletes it, so the next try downloads or records it again.
- **`config.yaml` can't be read** (a typo, or OneDrive caught it half-written): it uses the last copy that could be read and logs a warning until you fix the file. Your file itself is never changed.
- **The autopilot crashes:** it starts itself again a minute later. After 5 crashes in an hour it stops, and AutoTube Studio starts it again when it opens.

A video fixed this way gets its next tries sooner, like one that failed because the AI was busy. Nothing here touches a finished video, the history or your settings. To turn it off, set `self_heal: false`.

## Command line

Run these from this folder (`autotube.bat` uses the app's own Python):

| Command | What it does |
|---|---|
| `autotube make --format short` | Make one Short (the AI picks the topic) |
| `autotube make --format long --topic "How GPS works"` | Make a long video on your topic |
| `autotube make -f short -n 3` | Make three Shorts in a row |
| `autotube make -f short --upload --publish-at "2026-11-20 18:00"` | Upload now, go public at that local time |
| `autotube schedule 21 22 23 --times 12:00,19:00` | Upload library videos #21–23, set to go public at those times, one slot after another from tomorrow |
| `autotube make -f short --style animated --engine blender` | Make an animated Short rendered in 3D with Blender (see below) |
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
2. Edit `autopilot.schedule` in `config.yaml`. It's currently set to **2 Shorts (09:00, 18:00) and 1 ten-minute video (12:00) every day** (since 9 Dec 2026). A slot you add is made from then on: the autopilot doesn't make up the times it would have had earlier that day, and it picks up an edited schedule within 30 seconds. Uploads go to your YouTube **drafts** (`privacy: private`): review them in YouTube Studio → Content and set Visibility to Public. Set `privacy: public` to publish straight away. Public uploads are blocked automatically when the footage score is below `min_footage_match`.
3. Start the autopilot in one of these ways:
   - Double-click **`Start Autopilot.bat`**. It runs hidden in the background; starting it twice is harmless.
   - Run `autotube install-startup` once. The autopilot then starts hidden every time you log in (already set up on this PC).
   - Or turn on the **Autopilot** switch in AutoTube Studio. That one runs inside the studio: it keeps going after you close the window, but stops when you turn it off or restart the PC.

   Only one autopilot runs at a time. If you start `Start Autopilot.bat` while the studio's switch is on, it waits and takes over as soon as you turn the switch off. After an app update, turn the switch off (if it's on) and double-click `Start Autopilot.bat`, so the autopilot runs the new version.

**Two channel posts a day:** AutoTube Studio's Home tab has a **Today's posts** card for your channel's Posts tab. It holds a poll the AI writes about your recent topics, and the post of your newest public video (its text with the link, plus a picture). YouTube doesn't let apps publish posts, so you post them yourself:
1. Copy the question and answers, or open the video post.
2. Click **My Posts tab**, then **Create post**, and paste.
3. Click **Mark as posted**.

In YouTube Studio you can also schedule posts for later. The suggested times and an on/off switch are under `posts:` in `config.yaml`.

**Make videos while the PC sleeps:** double-click **`Set Up Wake-Ups.bat`** once (`autotube install-wake`). From then on, Windows wakes the PC 2 minutes before each video time, as long as the PC is plugged in and asleep. The autopilot makes and uploads the video, then the PC goes back to sleep. Use **Sleep**, or close the lid, instead of **Shut down** or **Sign out**: a PC that's off or signed out can't run anything. Run the file again after you change `autopilot.schedule`. To stop the wake-ups, run `autotube uninstall-wake`.

If the PC is off, asleep or signed out at a scheduled time, the autopilot makes that video as soon as it runs again, up to 24 hours later (`autopilot.catch_up_hours`). Missed videos are made one after another, oldest first. A failed video is retried once after 20 minutes. If it failed because of a temporary problem (Google's free AI busy, the free voice service or the internet down), the autopilot keeps trying for up to 4 hours: after 20, 30 and 45 minutes, then every hour (`autopilot.busy_retry_hours`). After the PC wakes up, it first waits up to 10 minutes for the internet. A video that stops before the end continues where it left off on its next try, instead of starting over. This covers a failed voice line, the AI being busy, or the PC shutting down or signing out mid-video. The next try keeps the same script and reuses the voice lines, footage and shots that were already finished. A video cut off by a shutdown is noticed as soon as AutoTube runs again. Unfinished work is kept for 3 days, and recorded voice lines for 14 days. A video that's already on your channel is never uploaded a second time automatically.

A failed video never loses its topic. The first time, the topic goes back to the top of `topics.txt` (including one the AI picked itself), so the retry makes the same video, continuing where it stopped. A video cut off when the app or PC was closed gives its topic back too, a few hours later. **If the same topic fails to finish twice** (within a week), both tries are deleted (their folders, making-of and library entries) and the topic goes to the **end** of `topics.txt`, so your other topics go first and it is made again later from scratch. A topic that keeps failing after being sent to the end twice is dropped, so it can't block the list. Change these in `config.yaml` under `failed_videos:` (`delete_after_failures: 0` turns the deleting off).

To steer topics, add lines to `topics.txt`, one per line. Prefix a line with `short:` or `long:` to target a format. Queued topics are used before the AI invents new ones.

**Coming up.** Under the Autopilot switch, AutoTube Studio lists the queued Shorts and long videos in the order they'll be made, with the planned time of each one while the autopilot is on. Click a topic to see the facts it will use. Countdown topics, which get rank badges, are tagged. **Generate video** with an empty topic box also takes the next topic from this list.

**Daily topic research.** A scheduled task in the Claude app, "Daily YouTube topic research", runs every morning at about 8 AM, before the first video at 9. It searches the web for the latest science, tech and space news and picks the stories that fit the channel. It adds them to the top of `topics.txt` with their key facts and dates, because the free AI writer can't search the web itself. That's normally 2 Shorts and 2 long topics, the same number the autopilot uses each day, with a "Top 5" countdown about every other day.
- **It keeps the list moving.** When 10 or more Shorts or 6 or more long topics are already waiting, it adds at most one of that kind, so older topics still get made. It skips weak news instead of padding, and clears out stale news topics after 14 days.
- **It needs the Claude app open.** If the app is closed at 8 AM, the task runs the next time you open it.
- **You control it** from **Scheduled** in the Claude app's sidebar: pause it, change the time, or run it now.

## Post to Instagram (optional, one-time, about 10 minutes)

Each Short is also posted to Instagram as a Reel, at the time it goes public on YouTube. AutoTube posts the copy in the "Reels ready" folder, with its caption, through Meta's official Instagram API (free). To connect your account:

1. **Make your Instagram a professional account:** in the Instagram app go to **Settings → Account type and tools → Switch to professional account** and choose **Creator** (free; your posts stay the same).
2. **Create a free Meta developer app:** go to <https://developers.facebook.com>, log in, and choose **My Apps → Create app**. Pick the use case for managing messages and content on **Instagram**, name it "AutoTube", and create it.
3. **Get a token:** in the app, open **Instagram → API setup with Instagram login → Generate access tokens**. Click **Add account**, log in with your Instagram and allow access, then copy the token. If Instagram shows a tester invite, accept it in **Settings → Website permissions / Apps and websites → Tester invites** first.
4. Open `.env`, paste the token right after `INSTAGRAM_ACCESS_TOKEN=`, and save.
5. Check it: `autotube instagram` should print "Connected to Instagram as @yourname".

The token lasts 60 days, and AutoTube renews it by itself every week. Shorts that went public on YouTube in the last 2 days are posted first. Then each new Short follows when it goes public, up to 2 per run before each video (`instagram:` in `config.yaml`). To post right away, run `autotube instagram --post`.

## Phone app (Android)

The AutoTube app shows on your phone what the PC is doing: the video being made with its steps, the latest videos, Coming up, the channel's numbers. When the PC is off, it shows where things stood. From the phone you can add a topic, move or remove one, pause or resume, and upload a video that was held back. The PC does these as soon as it's on.

1. Build it once: `autotube phone-app`. This needs the Android SDK command-line tools and Java 17. The app is saved as `AutoTube\phone\AutoTube.apk` in your user folder.
2. Copy the APK to your phone and open it. Allow installing apps from that source when Android asks.

The PC and the app talk through ntfy.sh, the same free service as the alerts. Everything is encrypted with a key made on this PC and built into the app, so keep the APK to yourself. The PC sends at most 170 updates a day. ntfy keeps them for 12 hours, and the app keeps the last one for good.

When the app's screens change (`autotube/phone/app/index.html`), the PC sends them and the app updates itself, with no reinstall. Rebuild only when the Java side changes. A rebuild installs over the old app. To stop the sync, set `phone_app: enabled: false` in `config.yaml`.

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

- **Titles**: every Short's title names the real system ("BrahMos", "INS Vikrant"), with no added promise and no "What If". Its form rotates (see "Not mass produced" below), and it never starts with the same three words as a recent title. If the AI's pick doesn't fit, the app uses one of its other title ideas that does. The last scene pays it off. No "watch till the end" bait.
- **Cover frame**: the designed thumbnail is the Short's very last frame (0.1 s, `formats.short.thumbnail_last_frame`). YouTube only lets you choose a Short's cover in the app: edit the Short, tap the thumbnail and slide to the very end. A cover helps Shorts show up on the home page next to long videos.
- **Related video**: each Short names the best-matching long video already on your channel. Add it as the Short's related video in the YouTube app or Studio; YouTube's API can't set it.
- **Publish at your viewers' peak**: list times in `upload.shorts_publish_times`, about an hour before your viewers' busiest time (YouTube Studio → Analytics → Audience → "When your viewers are on YouTube"). Each Short is then uploaded as private and goes public by itself at the next free time, one Short per time. Shorts whose footage doesn't fit well enough stay private drafts. Empty `[]` = drafts you publish yourself. A day is full once it has as many Shorts going public as it has times, so `["20:00"]` means one Short a day. After cutting times, `python main.py reschedule --spread --dry-run` shows how the Shorts already waiting would be moved to one per time (drop `--dry-run` to move them on YouTube).
- Already done: only a few hashtags (#Shorts plus 3) and the right category.

The Studio's **Post** button shows these steps for each Short, next to its channel post.

## One Short a day (channel review, 7 Dec 2026)

104 Shorts in 90 days averaged 283 views and 36 long videos averaged 20, while the best Short ("Why India Lands Fighter Jets on Public Highways") got 31,773. So, for now:

- **One Short a day**: made at 09:00, public at 20:00. While `autopilot.max_waiting_shorts` (2) Shorts are already waiting to go public, the day's Short is skipped, so new ones aren't stuck behind a backlog.
- **Long videos paused** until 1,000 subscribers (put the long line back in `autopilot.schedule`). Topic finds marked "long" are queued as Shorts meanwhile.
- **Changed on 9 Dec 2026 (user request): 2 Shorts and 1 long video a day.** Shorts are made at 09:00 and 18:00 and go public at 12:00 and 20:00. The long video is made at 12:00 and goes public at the next free evening time (`upload.long_publish_times`, one a day). The waiting limit above still applies.
- **Clearing the long-video backlog** (9 Dec 2026): long videos were booked 10 days ahead, so `upload.long_catch_up_times` adds a second daily time (18:00 on weekdays, 16:00 at weekends). These extra times are used only while the next free normal time is more than a day away, so it goes back to one long video a day by itself once the backlog has cleared. The 10 booked long videos were moved earlier with `Pipeline.reschedule_waiting("long", catch_up=True)`: the last one now goes public on 14 Dec instead of 19 Dec. Set `long_catch_up_times: []` to turn it off.
- **One mechanism per Short**: the script explains how one named thing actually works, with one "wait, HOW?" turn in the middle (e.g. Rudram: "It doesn't use radar to find the radar. It listens.").
- **The test**: after 5 uploads at one a day, an average still near 283 views means the packaging is the problem; past 500, the flood was.

## Not mass produced (channel check, 8 Dec 2026)

A channel check rated the channel 69/100 "looks mass produced": every thumbnail in one layout, every title opening with Why/How (22 of 30), every script in the same order with the same subscribe line, and every opening stating a fact and then repeating the title question. Now each video is varied, and the app remembers the last 20 choices of each kind in `variety.json` in the data home so it doesn't repeat itself:

- **Thumbnails**: five layouts (highlight box, colour band, name tag, outlined text, dark panel) and five accent colours, neither repeated within the last two covers, and a photo that wasn't on a recent cover when another good one exists. The B/C test covers use other layouts. `thumbnail.vary: false` brings back the single highlight-box look in `thumbnail.accent_color`.
- **Short titles** rotate between seven forms, never the same one twice in a row: a Why/How question (30%), a plain statement of the surprising fact (20%), a number (15%), a story moment (10%), "What happened when…" (10%), "What lies beneath…" (8%) and "We were wrong about…" (7%) (changed 16 Dec 2026, see below). An "X vs Y" title stays a comparison. When a Short is slow after a day and the app retitles it, it now picks a different kind of title (a statement for a question, and the other way round) and never a "What If" one.
- **Openings** rotate between ten styles (the object itself, a scene, a myth, a number, a person, a question, and since 16 Dec 2026 a guess, an if-then, a still-unknown and a quick promise) and **story shapes** between five (the mid-video turn, problem then fix, myth then reality, second by second, follow one object), neither repeated within the last two Shorts. The question is made clear in the first 10 seconds in new words, never the title read out again. Animated Shorts keep their own "what if" structure and only get the title form.
- **Long videos** no longer ask viewers to subscribe; they end on the payoff and one question for the comments.
- Only you can fix the rest of the report: your own voice instead of the AI one, a person on screen or a named creator, and the channel description.

## Viral playbooks (16 Dec 2026)

Defence first, space as one pillar: since 16 Dec 2026 the channel is Indian aerospace and defence tech, and at the user's request space is back as a fifth, smaller pillar, **Space & ISRO Missions** (weight 1 of 8, about one video in 8). It's added to the PC's `config.yaml` by itself, once, with a backup kept (`migrations.py`).

Built from Jon Youshaei's "10 Intro Templates", "100 Viral Video Ideas" and "Top 100 Thumbnails" and Codie Sanchez's toolkit:

- **Openings**: four new styles: a guess ("Guess how hot..."), an if-then ("If you fell into Jupiter, you would..."), a still-unknown ("Nobody knows why...") and a quick promise ("In 40 seconds you'll know..."). Long videos get an opening template too, rotated like the Shorts'.
- **The app learns what works on your channel**: each Short records its opening, story shape, title form and cover kind (in `script.json` and `openings.json`). Once 3 Shorts of a kind have results, kinds that keep viewers (openings), get watched to the end (shapes) or get views (titles, covers) are picked more often, up to 2.5 times, and weak ones less, down to 0.4 times. Nothing is ever dropped.
- **Titles**: three new forms (above), and long videos may use "Every..." titles. Click words (secret, mistake, wrong, hidden, lost, never, first) are allowed when literally true, and famous names (SpaceX, Einstein, Kalpana Chawla, Webb) when they are really part of the story.
- **Ideas**:
  - The gold mines (small channels with a video far above their usual) now also search proven formats from other niches ("what happened when", "we were wrong about", "what lies beneath"; `growth.gold_format_searches`). The AI copies the format, not the topic.
  - **Viewer interest**: every 14 days the top-10 median views of 14 subjects (11 defence, 3 space: `growth.interest_subjects`) are measured and given to the writer, so topic picks lean to what viewers already watch.
  - **Timely calendar**: a few days before Army Day, Republic Day, National Technology Day, Kargil Vijay Diwas, Air Force Day, Navy Day, National Space Day, the Perseids and Geminids, two total eclipses, the Apophis flyby and round anniversaries (Tejas's first flight, BrahMos's first test, Agni-V, INS Vikrant, SLV-3, Apollo 11, Voyager 1, Mangalyaan), a timely Short goes to the top of `topics.txt`, at most one every 3 days (`ideas.timely`, `ideas.timely_gap_days`).
  - **10 starter topics** adapted from the viral ideas (7 defence, 3 space) are added once to the end of `topics.txt` (`ideas.starter_topics`), leaving out ones already made. The first, all-space batch is taken out of `topics.txt` where it's still waiting.
- **Thumbnails**:
  - The cover is planned when the topic is picked, and the script is written to match it.
  - Four kinds, picked by results: plain, **scale** (a big number), **mystery** (a dark spotlight on the subject) and **arrow** (a label and a red arrow pointing at the subject). Comparisons keep their split versus cover.
  - The accent colour is chosen opposite the photo's colour (orange on a blue planet).
  - The **18% rule**: cover text is at most 4 words, and it must still be readable at 18% size (like on a phone's home feed); if not, it's cut to 3 and then 2 words.
  - Long videos still get 3 covers for YouTube's Test & compare.
- **Viral checklist**: after the best script is picked, the AI ticks 9 boxes (curiosity, clear promise, emotion, against what people think, specific, timely, short, enhancer word, famous name). Under 4, the title, cover and opening are rewritten once, and the Script step shows "viral checklist: N of 9 (was M)". `quality.viral_check: false` turns it off; `quality.viral_min` sets the bar.
- **Channel sayings**: every 3rd video's description ends with one of the channel's sayings ("Look up. Then look closer.", "Every machine has a story.", "Stay curious, Horizon Crew."), rotated (`channel.sayings`, `channel.sayings_every`; 0 turns it off).
- **Outro lines**: about one video in 3 ends with one spoken outro line, never the same one twice in a row: "Keep looking up.", "Somewhere out there, the next answer is waiting.", "That's one more secret the sky gave up.", "The horizon is just where the next question starts.", "The universe isn't done surprising us. Neither are we." (space videos only) and, only after a "Why..." title, "Now you know why. Next time, we find out how." A Short with an outro ends on its payoff instead of looping back to its first line. Change them in `channel.outros`; `channel.outro_every: 0` turns them off.
- **Horizon Crew**: the channel calls its viewers the Horizon Crew (`channel.viewer_name`). About one in 4 of the channel's posts, polls and comment replies uses it, and milestone posts thank the Horizon Crew. It is never spoken in the videos. Polls and the topic requests taken from comments now follow the channel's topic areas instead of a fixed list.
- **Viral ranking**: each uploaded video in the Library shows how many times its format's usual views it got (e.g. "4.2× usual", highlighted from 3×). It appears after the weekly channel profile refresh.

## 3D animated Shorts with Blender (optional)

Animated Shorts can be drawn two ways. Both use the same script, so you can switch at any time:

| Engine | How it looks | Needs |
|---|---|---|
| `2d` (default) | The flat shadow figure in drawn 2D scenes | Nothing extra |
| `blender` | The same figure in lit 3D scenes, with 3D icons, an extruded callout and a slow camera move | [Blender](https://www.blender.org/download/) (free), version 4.2 or newer |

1. Install Blender. AutoTube finds it in `C:\Program Files\Blender Foundation` on its own. If it's somewhere else, set `blender.path` in `config.yaml`.
2. Try one video: `autotube make -f short --style animated --engine blender --no-upload`.
3. If you like it, set `formats.short.animation_engine: blender` in `config.yaml` (or `animation_engine: blender` on a single pillar).

The `blender:` settings in `config.yaml` control speed and quality. `speed: draft` gives a quick, flat-looking preview; `balanced` (the default) and `best` use EEVEE, which is quick on a graphics card. `render_engine: cycles` works on any PC but is slower (it uses the graphics card when there is one). `on_twos: true` renders every other frame for half the time, and `scale: 0.5` renders at half size, about 4× faster. A scene that was rendered before with the same settings (for example when a stopped video is tried again) is reused from a cache instead of rendered again. If Blender is missing or a scene fails, that scene is drawn in 2D instead, so a video is never lost. The making-of shows how many scenes were 3D and how many were 2D.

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
- **Approve each video yourself.** Set `upload.review_before_publish: true` and every video that would be scheduled is uploaded as a private draft marked *waiting for your approval* (with a phone alert if alerts are on). Watch it, then click **Approve** on it in AutoTube Studio (or run `python main.py approve <id>`): it gets the next free publish time. The Approve button also appears on drafts held back for another reason: weak footage, a fact-check doubt, or the offline voice.
- **AI visual check.** Before rendering, the AI looks at one frame of every shot (cropped as viewers see it) next to the narration heard over it. It replaces shots that are wrong or misleading (a swimming pool for a submarine, the Moon for Venus), that show text, logos or a talking head, and it picks the thumbnail frame. It costs about 1–3 AI requests per video; turn it off with `visuals.ai_check: false`.
- **Footage quality check.** Each video gets a footage score (`footage_match` in its `metadata.json`). It's the share of shots that clearly match the script and actually show the main subject. Below `min_footage_match` (0.6), a public or scheduled upload is held for review. Free stock sites have almost no real military hardware footage, so defense topics often score low.
- **Monetization.** YouTube does not monetize mass-produced, repetitive ("inauthentic") content. Keep topics varied and quality high, and add your own touch where you can.
- **AI disclosure.** Descriptions note the synthetic voice. If a video ever shows realistic AI-generated people or events, set `upload.contains_synthetic_media: true`.
- Stock footage credits are added to every description automatically.
- **Wikimedia limits** (9 Dec 2026): Wikipedia and Commons allow apps 10 requests a minute, or 200 when the app names a contact. The app sends `visuals.wikimedia_contact` (your channel's address) with every request, spaces its requests to stay under the limit, and when Wikimedia asks for a pause it waits as long as asked. A pause on searches doesn't stop picture downloads, and the other way round. Before this, the app sent no contact, got throttled in nearly every video, and fell back to unrelated stock (NASA rockets for an Indian rocket launcher).
- **Sources per topic area**: a pillar can list its own `providers`. Defence and ISRO leave out NASA, whose library has no Indian hardware.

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
