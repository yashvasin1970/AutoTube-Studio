"""AutoTube command line.

Examples:
  autotube make --format short              # the AI picks a topic, renders a Short
  autotube make --format long --topic "How GPS works"
  autotube make --format short --demo       # test the pipeline without an AI key
  autotube app                              # AutoTube Studio in its own window (the Desktop icon runs this)
  autotube dashboard                        # web UI at http://127.0.0.1:8765
  autotube autopilot                        # run the schedule from config.yaml forever
  autotube auth                             # connect your YouTube channel (one time)
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys

for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy codepage
    if stream is not None and hasattr(stream, "reconfigure"):
        stream.reconfigure(encoding="utf-8", errors="replace")


def _publish_at(value: str) -> str:
    """'2026-11-12 09:00' (local time) -> RFC3339 UTC."""
    local = dt.datetime.strptime(value, "%Y-%m-%d %H:%M")
    return local.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def cmd_make(args) -> int:
    from autotube.pipeline import JobOptions, Pipeline

    pipe = Pipeline(on_progress=None)
    failures = 0
    for i in range(args.count):
        try:
            row = pipe.run(JobOptions(
                fmt=args.format, topic=args.topic if i == 0 else None, pillar=args.pillar,
                upload=args.upload, privacy=args.privacy,
                publish_at=_publish_at(args.publish_at) if args.publish_at else None, demo=args.demo,
                script_path=args.script, style=args.style,
                engine=getattr(args, "engine", None)))
            print(f"\n[OK] {row.get('title')}\n  video:  {row.get('video_path')}")
            if row.get("youtube_id"):
                print(f"  youtube: https://youtu.be/{row['youtube_id']}")
            if row.get("error"):
                print(f"  note:   {row['error']}")
        except Exception as exc:
            failures += 1
            print(f"\n[FAILED] {exc}", file=sys.stderr)
    return 1 if failures else 0


def cmd_autopilot(args) -> int:
    from autotube.autopilot import RESTART, run_forever, start_new_version

    try:
        # wait_for_lock: takes over from an autopilot switched on in AutoTube Studio.
        # restart_on_update: AutoTube was updated (e.g. through OneDrive), so a fresh copy loads the new code.
        if run_forever(wait_for_lock=True, restart_on_update=True,
                       handover=getattr(args, "handover", False)) == RESTART:
            start_new_version()
    except KeyboardInterrupt:
        print("Autopilot stopped.")
    return 0


def cmd_dashboard(args) -> int:
    from autotube.dashboard import serve

    serve(port=args.port, open_browser=not args.no_browser)
    return 0


def cmd_app(args) -> int:
    from autotube.desktop import launch

    return launch(reopen=getattr(args, "reopen", False), autopilot_on=getattr(args, "autopilot_on", False))


def cmd_install_app(args) -> int:
    from autotube.desktop import install

    for link in install():
        print(f"Created {link}")
    print("Double-click AutoTube Studio on your Desktop (or in the Start menu) to open the app.")
    return 0


def cmd_auth(args) -> int:
    from autotube import uploader

    title = uploader.authorize()
    print(f"YouTube connected: {title}\nSet upload.enabled: true in config.yaml to upload automatically.")
    return 0


def cmd_upload(args) -> int:
    from autotube.pipeline import Pipeline

    vid = Pipeline().upload_existing(args.id, privacy=args.privacy,
                                     publish_at=_publish_at(args.publish_at) if args.publish_at else None)
    print(f"Uploaded: https://youtu.be/{vid}")
    return 0


def cmd_approve(args) -> int:
    from autotube.pipeline import Pipeline

    slot = Pipeline().approve(args.id)
    print("You had already published or scheduled it." if slot == "by-you" else f"Approved: goes public at {slot}")
    return 0


def cmd_learn(args) -> int:
    from autotube import insights
    from autotube.config import load_config

    data = insights.build(load_config())
    p = data["profile"]
    print(f"\nChannel profile for {data['channel']} ({data['video_count']} videos, median {data['median_views']:g} views)")
    print(f"\n{p['summary']}\n\nWorks well:")
    for x in p["what_works"]:
        print(f"  + {x}")
    print("Avoid:")
    for x in p["what_to_avoid"]:
        print(f"  - {x}")
    print(f"Title style: {p['title_style']}\nHook style: {p['hook_style']}\nSuggested pillars:")
    for pl in p["pillars"]:
        print(f"  * {pl['name']}: {pl['description']}")
    print(f"\nSaved to {insights.PROFILE_FILE}. New topics and scripts now use it.")
    return 0


def cmd_ideas(args) -> int:
    from autotube import history, insights
    from autotube.config import load_config
    from autotube.llm import ScriptWriter
    from autotube.pipeline import Pipeline

    cfg = load_config()
    history.init()
    writer = ScriptWriter(cfg, insights.refresh_if_stale(cfg))
    ideas = writer.brainstorm(args.count, history.recent_topics())
    for i, idea in enumerate(ideas, 1):
        print(f"{i:>2}. [{idea.format}] {idea.topic}  ({idea.pillar})\n      {idea.angle}")
    if not args.no_queue:
        n = Pipeline.queue_ideas(ideas)
        print(f"\nAdded {n} ideas to topics.txt; the next videos will use them in order.")
    return 0


def cmd_schedule(args) -> int:
    """Upload rendered videos now, each set to go public at its own future slot (YouTube publishes them)."""
    from autotube import history
    from autotube.pipeline import Pipeline

    times = sorted(dt.datetime.strptime(t.strip(), "%H:%M").time() for t in args.times.split(",") if t.strip())
    if not times:
        print("Give at least one time, e.g. --times 12:00,19:00", file=sys.stderr)
        return 1
    day = dt.datetime.strptime(args.start, "%Y-%m-%d").date() if args.start else dt.date.today() + dt.timedelta(days=1)
    pipe = Pipeline()
    earliest = dt.datetime.now() + dt.timedelta(minutes=30)  # YouTube needs publish times in the future
    slots = (dt.datetime.combine(day + dt.timedelta(days=d), t) for d in range(3650) for t in times)
    failures = 0
    for vid in args.ids:
        row = history.get(vid)
        if not row or row["status"] != "rendered":
            print(f"#{vid}: skipped (status: {row['status'] if row else 'not found'})")
            continue
        twin = pipe.already_uploaded(vid)
        if twin:  # 25 Nov 2026: two renders of one script were both scheduled and went public on 5 Dec
            print(f"#{vid}: skipped: the same video (#{twin['id']}) is already on YouTube: "
                  f"https://youtu.be/{twin['youtube_id']} (use `upload {vid}` for a deliberate second copy)")
            continue
        when = next(s for s in slots if s > earliest)
        publish_at = when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            yid = pipe.upload_existing(vid, privacy="private", publish_at=publish_at)
            print(f"#{vid} {row['title']}\n     https://youtu.be/{yid}  goes public {when:%a %d %b %H:%M}")
        except Exception as exc:
            failures += 1
            history.update(vid, error=f"Scheduling failed: {exc}"[:2000])  # not auto-retried (it would publish now)
            print(f"#{vid}: scheduling failed: {exc}", file=sys.stderr)
    return 1 if failures else 0


def cmd_export(args) -> int:
    from autotube import history
    from autotube.pipeline import Pipeline

    pipe = Pipeline()
    count = 0
    for row in reversed(history.recent(500)):
        if row["status"] in ("rendered", "uploaded"):
            path = pipe.export_video(row["id"])
            if path:
                count += 1
                print(f"  {path.name}")
    print(f"{count} videos are in {pipe.videos_folder()}")
    return 0


def cmd_list(args) -> int:
    from autotube import history

    history.init()
    for row in history.recent(args.limit):
        yt = f" https://youtu.be/{row['youtube_id']}" if row.get("youtube_id") else ""
        print(f"#{row['id']:<4} {row['status']:<9} {row['format']:<5} {(row.get('created_at') or '')[:16]}  "
              f"{row.get('title') or row.get('topic') or ''}{yt}")
    return 0


def cmd_voices(args) -> int:
    from autotube.tts import list_voices

    for v in list_voices(args.lang):
        print(f"{v['ShortName']:<40} {v.get('Gender', ''):<7} {', '.join(v.get('VoiceTag', {}).get('VoicePersonalities', []))}")
    return 0


def cmd_doctor(args) -> int:
    from autotube import uploader
    from autotube.config import load_config, resolve
    from autotube.llm import provider_of, writer_status
    from autotube.utils import data_home, find_tool, font_family_name, run

    cfg = load_config()
    ok = True

    def line(good: bool, label: str, detail: str = "", required: bool = True):
        nonlocal ok
        mark = "OK  " if good else ("MISS" if required else "--  ")
        if required and not good:
            ok = False
        print(f"[{mark}] {label}{(': ' + detail) if detail else ''}")

    print(f"Python {sys.version.split()[0]} | data folder: {data_home()}")
    try:
        ff = find_tool("ffmpeg")
        filters = run([ff, "-hide_banner", "-filters"]).stdout
        line(True, "FFmpeg", ff)
        line(" subtitles " in filters, "FFmpeg caption support (libass)")
    except FileNotFoundError as exc:
        line(False, "FFmpeg", str(exc))
    writer_ok, writer_name = writer_status(cfg)
    key_name = "GEMINI_API_KEY" if provider_of(cfg) == "gemini" else "ANTHROPIC_API_KEY"
    line(writer_ok, f"AI writer: {writer_name}", f"{key_name} in .env (needed for real videos)")
    footage = [p for p in ("PEXELS_API_KEY", "PIXABAY_API_KEY") if os.environ.get(p, "").strip()]
    line(bool(footage), "Stock footage key", ", ".join(footage) or "add PEXELS_API_KEY and/or PIXABAY_API_KEY",
         required=False)
    for key in ("captions", "thumbnail"):
        path = resolve(cfg[key]["font_file"])
        line(path.is_file(), f"{key.title()} font", f"{path.name} ({font_family_name(path) or 'unreadable'})"
             if path.is_file() else f"{path} missing; Windows fonts will be used", required=False)
    music_dir = resolve(cfg["music"]["folder"])
    tracks = [p for p in music_dir.glob("**/*") if p.suffix.lower() in {".mp3", ".m4a", ".wav", ".ogg"}] \
        if music_dir.exists() else []
    line(bool(tracks), "Background music", f"{len(tracks)} tracks in {music_dir}", required=False)
    line(uploader.CLIENT_SECRET.exists(), "YouTube OAuth client", str(uploader.CLIENT_SECRET), required=False)
    line(uploader.is_authorized(), "YouTube connected",
         (uploader.channel_name() or "yes") if uploader.is_authorized()
         else "click 'Connect YouTube' in the dashboard (or run: autotube auth)", required=False)
    if cfg["voice"].get("provider", "edge") == "edge":
        try:
            from autotube.tts import list_voices

            names = {v["ShortName"] for v in list_voices("")}
            line(cfg["voice"]["name"] in names, "Voice", cfg["voice"]["name"])
        except Exception as exc:
            line(False, "Edge voice service", f"unreachable ({exc})")
    from autotube import blender_engine

    exe = blender_engine.find_blender(cfg)
    ver = blender_engine.version(cfg) if exe else None
    line(bool(ver), "Blender (3D animation)", f"{ver} at {exe}" if ver else
         f"found at {exe} but it didn't answer" if exe else
         "not installed: 3D Shorts are drawn in 2D (get it free from blender.org)", required=False)
    print("\nReady." if ok else "\nFix the MISS items above, then run doctor again.")
    return 0 if ok else 1


def cmd_blender_test(args) -> int:
    """Renders one sample 3D scene with the blender: settings in config.yaml, to show that Blender works on this
    PC and how long a second of video takes."""
    import time

    from autotube import blender_engine
    from autotube.config import load_config
    from autotube.utils import data_home

    cfg = load_config()
    exe = blender_engine.find_blender(cfg)
    if not exe:
        print("Blender isn't found. Install it from blender.org (Windows Installer), or set blender.path in "
              "config.yaml to its blender.exe.")
        return 1
    s = blender_engine.settings(cfg)
    print(f"{blender_engine.version(cfg) or 'Blender'} at {exe}")
    print(f"Rendering a sample scene with {s['render_engine']} ({s['speed']} speed)... the first time can take a "
          "minute or two while Blender gets ready.")
    scene = {"setting": "space", "action": "point", "mood": "surprised", "props": ["black_hole", "galaxy"],
             "callout": "10 BILLION", "others": 0}
    out = data_home() / "blender_test" / "test.mp4"  # its work folder goes next to it
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    try:  # one second of a real Short, at full size with your settings (not taken from the cache)
        blender_engine.render_scene(exe, scene, 30, out, 1080, 1920, 1, 0, dict(s, cache=False))
    except Exception as exc:
        print(f"\nBlender couldn't render it:\n{exc}")
        if s["render_engine"] == "eevee":
            print("\nEEVEE needs a graphics card it can use. Set  render_engine: cycles  under blender: in "
                  "config.yaml (slower, works on any PC) and run this again.")
        return 1
    took = time.time() - t0
    print(f"\nWorks: 1 second of video in {took:.0f} s. Video: {out}")
    print(f"A 45-second Short takes about {took * 45 / 60:.0f} minutes at these settings (less: this includes "
          "Blender starting). Too slow? Set  speed: draft  under blender: in config.yaml.")
    if os.name == "nt":
        os.startfile(out)  # noqa: S606 - show the picture
    return 0


def cmd_backup(args) -> int:
    from autotube.transfer import backup

    path = backup()
    print(f"Video history copied to {path}" if path else "No video history yet.")
    return 0


def cmd_restore(args) -> int:
    from autotube.transfer import restore

    print({"restored": "Brought your video history from the backup folder.",
           "kept": "This computer already has a video history, so it was kept.",
           "none": "No video history to bring (the backup folder is empty)."}[restore()])
    return 0


def cmd_install_startup(args) -> int:
    from autotube.autopilot import install_startup

    print(f"Autopilot will start silently at every Windows login.\nShortcut: {install_startup()}")
    return 0


def cmd_uninstall_startup(args) -> int:
    from autotube.autopilot import uninstall_startup

    print("Removed." if uninstall_startup() else "Nothing to remove.")
    return 0


def cmd_ensure_autopilot(args) -> int:
    from autotube.autopilot import ensure_running

    print("Started the autopilot." if ensure_running() else "The autopilot is already running.")
    return 0


def cmd_install_wake(args) -> int:
    from autotube.autopilot import install_wake

    times = install_wake()
    print("Done. While the PC is asleep and plugged in, Windows wakes it at:")
    for hhmm, days in times:
        print(f"  {hhmm}  {'every day' if len(days) == 7 else ', '.join(d[:3] for d in days)}")
    print("Use Sleep (or close the lid) instead of Shut down or Sign out. After changing the schedule in\n"
          "config.yaml, run this again so the wake-up times match.")
    return 0


def cmd_instagram(args) -> int:
    """Check the Instagram connection; with --post, post the Shorts that are due now (--dry-run: only list them)."""
    from autotube import instagram
    from autotube.config import load_config

    cfg = load_config()
    if not instagram.is_configured():
        print("Not connected: add INSTAGRAM_ACCESS_TOKEN to .env (README: Post to Instagram).")
        return 1
    acc = instagram.account(cfg)
    print(f"Connected to Instagram as @{acc.get('username')} (account {acc.get('user_id')}).")
    if args.post or args.dry_run:
        done = instagram.post_due(cfg, limit=args.limit, dry_run=args.dry_run)
        for vid, media in done:
            print(f"  #{vid}: {media}")
        print(f"{len(done)} Short(s) {'would be' if args.dry_run else 'were'} posted.")
    return 0


def cmd_reschedule(args) -> int:
    """Move the Shorts waiting to go public to the earliest free publish times (after adding times), or with
    --spread one per publish time (after cutting times)."""
    import datetime as _dt

    from autotube.pipeline import Pipeline

    pipe = Pipeline()
    spread = getattr(args, "spread", False)
    moved = (pipe.spread_waiting if spread else pipe.reschedule_waiting)(args.format, dry_run=args.dry_run)

    def local(s: str) -> str:
        return _dt.datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().strftime("%a %d %b %H:%M")

    for vid, old, new in moved:
        print(f"#{vid}: {local(old)}  ->  {local(new)}")
    print(f"{len(moved)} video(s) {'would move' if args.dry_run else 'moved'}{'' if spread else ' earlier'}.")
    return 0


def cmd_uninstall_wake(args) -> int:
    from autotube.autopilot import uninstall_wake

    print("Removed the wake-ups." if uninstall_wake() else "There were no wake-ups set up.")
    return 0


def cmd_phone_app(args) -> int:
    from autotube.config import load_config
    from autotube.phoneapp import build

    apk = build(load_config())
    print(f"Built the phone app: {apk}")
    print("Copy it to your Android phone and open it to install (allow installing apps from that source).")
    print("It has this PC's phone key inside: keep it to yourself.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="autotube", description="Autonomous YouTube video studio")
    sub = p.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("make", help="make one or more videos now")
    m.add_argument("--format", "-f", choices=["short", "long"], default="short")
    m.add_argument("--topic", "-t")
    m.add_argument("--pillar", help="content pillar name (default: rotate)")
    m.add_argument("--count", "-n", type=int, default=1)
    up = m.add_mutually_exclusive_group()
    up.add_argument("--upload", dest="upload", action="store_true", default=None)
    up.add_argument("--no-upload", dest="upload", action="store_false")
    m.add_argument("--privacy", choices=["private", "unlisted", "public"])
    m.add_argument("--publish-at", help='schedule going public, local time "YYYY-MM-DD HH:MM"')
    m.add_argument("--demo", action="store_true", help="use the built-in sample script (no AI key needed)")
    m.add_argument("--style", choices=["footage", "animated"],
                   help="Shorts only: footage = narration over real footage; animated = a drawn 'what if' story "
                        "(default: config). Long videos are always footage.")
    m.add_argument("--engine", choices=["2d", "blender"],
                   help="animated Shorts only: 2d = drawn in Python (default); blender = rendered in 3D with Blender "
                        "(falls back to 2d if Blender is missing). Default: config.yaml")
    m.add_argument("--script", help="render an existing script.json (e.g. one you edited) instead of writing a new one")
    m.set_defaults(func=cmd_make)

    ap = sub.add_parser("autopilot", help="run the schedule from config.yaml forever")
    ap.add_argument("--handover", action="store_true", help=argparse.SUPPRESS)  # restarted for a new version
    ap.set_defaults(func=cmd_autopilot)

    d = sub.add_parser("dashboard", help="open the web dashboard")
    d.add_argument("--port", type=int, default=8765)
    d.add_argument("--no-browser", action="store_true")
    d.set_defaults(func=cmd_dashboard)

    a = sub.add_parser("app", help="open AutoTube Studio in its own window (what the Desktop icon runs)")
    a.add_argument("--reopen", action="store_true", help=argparse.SUPPRESS)  # restarted for a new version
    a.add_argument("--autopilot-on", action="store_true", help=argparse.SUPPRESS)  # its switch was on
    a.set_defaults(func=cmd_app)
    sub.add_parser("install-app", help="create the AutoTube Studio icon on the Desktop and in the Start menu"
                   ).set_defaults(func=cmd_install_app)

    sub.add_parser("auth", help="connect your YouTube channel").set_defaults(func=cmd_auth)

    u = sub.add_parser("upload", help="upload a rendered video by its library id")
    u.add_argument("id", type=int)
    u.add_argument("--privacy", choices=["private", "unlisted", "public"])
    u.add_argument("--publish-at")
    u.set_defaults(func=cmd_upload)
    apv = sub.add_parser("approve", help="schedule a private draft that was waiting for you (by its library id)")
    apv.add_argument("id", type=int)
    apv.set_defaults(func=cmd_approve)

    sub.add_parser("learn", help="study the channel's videos and stats (topics, formats, what gets views)"
                   ).set_defaults(func=cmd_learn)

    ide = sub.add_parser("ideas", help="brainstorm new topics based on the channel profile and queue them")
    ide.add_argument("--count", "-n", type=int, default=10)
    ide.add_argument("--no-queue", action="store_true", help="only print the ideas")
    ide.set_defaults(func=cmd_ideas)

    sch = sub.add_parser("schedule", help="upload videos now, set to go public at daily time slots")
    sch.add_argument("ids", type=int, nargs="+", help="library ids, in publishing order (see: autotube list)")
    sch.add_argument("--times", default="12:00,19:00", help="local publish times per day (default 12:00,19:00)")
    sch.add_argument("--start", help="first day YYYY-MM-DD (default: tomorrow)")
    sch.set_defaults(func=cmd_schedule)

    sub.add_parser("export", help="copy all finished videos to the Desktop videos folder").set_defaults(func=cmd_export)

    ls = sub.add_parser("list", help="list recent videos")
    ls.add_argument("--limit", type=int, default=30)
    ls.set_defaults(func=cmd_list)

    v = sub.add_parser("voices", help="list available voices")
    v.add_argument("--lang", default="en-")
    v.set_defaults(func=cmd_voices)

    sub.add_parser("doctor", help="check the setup").set_defaults(func=cmd_doctor)
    sub.add_parser("blender-test", help="render one sample 3D scene to check Blender works on this PC"
                   ).set_defaults(func=cmd_blender_test)
    sub.add_parser("backup", help="copy the video history into backup\\ (for another computer)"
                   ).set_defaults(func=cmd_backup)
    sub.add_parser("restore", help="new computer: bring the video history from backup\\"
                   ).set_defaults(func=cmd_restore)
    sub.add_parser("install-startup", help="start autopilot at Windows login").set_defaults(func=cmd_install_startup)
    sub.add_parser("uninstall-startup", help="remove the login autopilot").set_defaults(func=cmd_uninstall_startup)
    sub.add_parser("ensure-autopilot", help="start the background autopilot if none is running"
                   ).set_defaults(func=cmd_ensure_autopilot)
    sub.add_parser("install-wake", help="wake the PC from sleep before each scheduled video (Windows)"
                   ).set_defaults(func=cmd_install_wake)
    sub.add_parser("uninstall-wake", help="stop waking the PC for videos").set_defaults(func=cmd_uninstall_wake)
    ig = sub.add_parser("instagram", help="check the Instagram connection (--post: post due Shorts as Reels now)")
    ig.add_argument("--post", action="store_true")
    ig.add_argument("--dry-run", action="store_true", help="only list the Shorts that would be posted")
    ig.add_argument("--limit", type=int, default=2)
    ig.set_defaults(func=cmd_instagram)
    sub.add_parser("phone-app", help="build the AutoTube phone app (Android APK) for watching and steering from "
                   "your phone").set_defaults(func=cmd_phone_app)
    rs = sub.add_parser("reschedule", help="move videos waiting to go public to the earliest free publish times")
    rs.add_argument("--format", "-f", choices=["short", "long"], default="short")
    rs.add_argument("--dry-run", action="store_true", help="only show what would move")
    rs.add_argument("--spread", action="store_true",
                    help="one video per publish time from now on, oldest first (after cutting publish times; "
                         "can move videos later)")
    rs.set_defaults(func=cmd_reschedule)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
