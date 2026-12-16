"""Autopilot: produce (and optionally upload) videos on a schedule, unattended.

Every scheduled slot is remembered in autopilot_state.json (in the data folder). A slot missed because
the PC was off, asleep or signed out is made up as soon as the autopilot runs again, if it is less than
autopilot.catch_up_hours old. A failed slot gets one more try after retry_failed_after_minutes. One that
failed only because of a temporary problem (Google's AI busy, the voice service or the internet down)
keeps getting tries, with growing gaps, for up to autopilot.busy_retry_hours. A try that was cut off
(the autopilot restarted, or the PC slept or signed out) doesn't count. Before each video the autopilot
waits for the internet, which can take a moment after the PC wakes up."""
from __future__ import annotations

import datetime as dt
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from . import computers, jobwatch, pause, updates
from .config import load_config
from .utils import ROOT, data_home, is_temporary_error, kill_children, log, run, system_awake

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
GRACE_HOURS = 2.0  # even with catch_up_hours: 0, a slot the PC slept through runs if it wakes within this
STATE_FILE = "autopilot_state.json"
BUSY = "busy"  # what an execute() returns when the job failed only because of a temporary problem
MAX_INTERRUPTIONS = 3  # a video cut off this many times (restart, sleep, sign-out) isn't started again
RESTART = "restart"  # what run_forever returns when a new version of AutoTube should be loaded
STUCK = "stuck"  # what run_forever returns when a stuck video can only be freed by starting the autopilot again
STUCK_MINUTES = 45  # autopilot.stuck_minutes: no progress for this long and the video counts as stuck
UPDATE_CHECK_SECONDS = float(os.environ.get("AUTOTUBE_UPDATE_CHECK", 60))
HANDOVER_FILE = "autopilot.restarting"  # an autopilot is handing over to a fresh copy of itself


def _parse(item: dict) -> tuple[int, int, set[str]]:
    hh, mm = (int(x) for x in str(item["time"]).split(":"))
    days = {str(d).lower()[:3] for d in (item.get("days") or [])} or set(DAYS)
    return hh, mm, days


def slots_between(schedule: list[dict], start: dt.datetime, end: dt.datetime) -> list[tuple[dt.datetime, dict]]:
    """Scheduled slots with start <= time <= end, oldest first."""
    out = []
    day = start.date()
    while day <= end.date():
        for item in schedule:
            hh, mm, days = _parse(item)
            when = dt.datetime.combine(day, dt.time(hh, mm))
            if start <= when <= end and DAYS[when.weekday()] in days:
                out.append((when, item))
        day += dt.timedelta(days=1)
    out.sort(key=lambda slot: slot[0])
    return out


def slot_key(when: dt.datetime, item: dict) -> str:
    return f"{when:%Y-%m-%d %H:%M} {item.get('format', 'short')}"


def item_key(item: dict) -> str:
    """One schedule entry: its time, format and days, e.g. "09:00 short" or "12:00 long mon,wed,fri"."""
    hh, mm, days = _parse(item)
    named = "" if days == set(DAYS) else " " + ",".join(d for d in DAYS if d in days)
    return f"{hh:02d}:{mm:02d} {item.get('format', 'short')}{named}"


def note_schedule(state: dict, schedule: list[dict], now: dt.datetime) -> None:
    """Remember when each schedule entry was first seen, so an entry added today doesn't make up the slots it
    would have had before it existed (user, 9 Dec 2026: an 18:00 Short added at 19:00 isn't a "missed" 18:00
    Short). The entries there when this was first kept count as always there, so a slot missed before the
    update is still made up. An entry taken out is forgotten; put back later, it counts from then."""
    first = "since" not in state
    since = state.setdefault("since", {})
    keys = {item_key(item) for item in schedule}
    for key in [k for k in since if k not in keys]:
        del since[key]
    for key in keys:
        since.setdefault(key, "" if first else now.isoformat(timespec="seconds"))


def _added_after(state: dict, when: dt.datetime, item: dict) -> bool:
    """Is this slot from before its schedule entry was added (see note_schedule)?"""
    start = _time((state.get("since") or {}).get(item_key(item)))
    return bool(start and when < start)


def _window(catch_up_hours: float) -> dt.timedelta:
    return dt.timedelta(hours=max(float(catch_up_hours or 0), GRACE_HOURS))


def _time(value) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def _config_stamp() -> float:
    """When config.yaml last changed (0 if it can't be read), so a waiting autopilot sees a new schedule at once."""
    try:
        return (ROOT / "config.yaml").stat().st_mtime
    except OSError:
        return 0.0


def load_state() -> dict | None:
    try:
        state = json.loads((data_home() / STATE_FILE).read_text(encoding="utf-8"))
        return state if isinstance(state.get("slots"), dict) else None
    except (OSError, ValueError, AttributeError):
        return None


def save_state(state: dict) -> None:
    path = data_home() / STATE_FILE
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def seed_from_history(slots: list[tuple[dt.datetime, dict]]) -> dict:
    """First run with catch-up: count a past slot as done if a video of its format was started around
    its time (so videos made before this feature existed aren't made again)."""
    from . import history

    history.init()
    rows = []
    for r in history.recent(500):
        created = _time(r.get("created_at"))
        if created and r.get("status") != "failed":  # a video that failed wasn't made
            rows.append((created, r.get("format"), r["id"]))
    rows.sort()
    first = rows[0][0] if rows else None
    used: set[int] = set()
    seeded = {}
    for when, item in slots:
        if first is None or when < first - dt.timedelta(minutes=15):  # before the very first video: a new install
            seeded[slot_key(when, item)] = {"result": "ok", "attempts": 1, "seeded": True}
            continue
        fmt = item.get("format", "short")
        for created, rfmt, rid in rows:
            if (rid not in used and rfmt == fmt
                    and when - dt.timedelta(minutes=15) <= created <= when + dt.timedelta(hours=4)):
                used.add(rid)
                seeded[slot_key(when, item)] = {"result": "ok", "attempts": 1, "seeded": True}
                break
    return seeded


def next_try(rec: dict, now: dt.datetime, retry_minutes: int, busy_hours: float) -> dt.datetime | None:
    """After a failed try of a slot: when to try it again, or None to give up.
    Every failure gets one more try after `retry_minutes`. When the problem was temporary (the AI busy,
    the voice service or the internet down), tries go on with growing gaps (20, 30, 45, then every 60 minutes with the default 20) until
    `busy_hours` after the first try."""
    if retry_minutes <= 0:
        return None
    attempts = int(rec.get("attempts", 1))
    if rec.get("busy") and busy_hours > 0:
        first = _time(rec.get("first_try")) or now
        gap = min(max(60.0, retry_minutes), retry_minutes * 1.5 ** (attempts - 1))
        at = now + dt.timedelta(minutes=gap)
        if at <= first + dt.timedelta(hours=busy_hours):
            return at
    return now + dt.timedelta(minutes=retry_minutes) if attempts < 2 else None


def plan(schedule: list[dict], state: dict, now: dt.datetime, catch_up_hours: float
         ) -> tuple[tuple[dt.datetime, dict] | None, dt.datetime, dict, bool]:
    """Decide what to do: (slot to make now or None, when to wake up next, that slot's item, is_retry).
    Due: a slot in the catch-up window that never ran, a failed one whose retry time has come, or one that
    was cut off in the middle of making it (up to MAX_INTERRUPTIONS times)."""
    retries = []
    for when, item in slots_between(schedule, now - _window(catch_up_hours), now):
        if _added_after(state, when, item):
            continue  # the entry wasn't in the schedule yet at that time
        rec = state["slots"].get(slot_key(when, item))
        if rec is None:
            return (when, item), now, item, False
        if rec.get("result") == "ok":
            continue
        if rec.get("result") == "started":  # cut off in the middle (restart, sleep, sign-out): go again
            if int(rec.get("interrupted", 0)) < MAX_INTERRUPTIONS:
                return (when, item), now, item, True
            continue
        retry_at = _time(rec.get("retry_at"))
        if retry_at is None:
            continue  # failed, and no tries left
        if retry_at <= now:
            return (when, item), now, item, True
        retries.append((retry_at, item, True))
    nxt, item = next_run(schedule, now)
    wake, item, is_retry = min([(nxt, item, False)] + retries, key=lambda w: w[0])
    return None, wake, item, is_retry


def upcoming(schedule: list[dict], state: dict | None, now: dt.datetime, catch_up_hours: float,
             days: int = 31) -> list[tuple[dt.datetime, str, bool]]:
    """The autopilot's next videos as (when, format, is_retry), soonest first: the new tries planned for
    recent failed slots (see plan()), then the schedule for the next `days` days. Each one takes the next
    queued topic of its format."""
    slots = (state or {}).get("slots") or {}
    runs = []
    for when, item in slots_between(schedule, now - _window(catch_up_hours), now):
        rec = slots.get(slot_key(when, item)) or {}
        retry_at = _time(rec.get("retry_at"))
        if rec.get("result") == "failed" and retry_at:
            runs.append((max(now, retry_at), item.get("format", "short"), True))
    runs += [(when, item.get("format", "short"), False)
             for when, item in slots_between(schedule, now, now + dt.timedelta(days=days))]
    runs.sort(key=lambda run: run[0])
    return runs


def coming_up(cfg: dict, now: dt.datetime | None = None) -> tuple[list[dict], str | None, list]:
    """Coming up: the topics queued in topics.txt in the order they get used, each with the time of the autopilot
    video it goes to (this computer's slots, assuming every video works); also the date of the latest topic
    research and the planned runs (see upcoming)."""
    from .pipeline import read_queue

    now = now or dt.datetime.now()
    queued, last_research = read_queue()
    try:  # this computer's slots (with two computers, the other one's topics wait for it)
        runs = upcoming(computers.my_schedule(cfg), load_state(), now,
                        float(cfg["autopilot"].get("catch_up_hours", 24) or 0))
    except Exception as exc:  # e.g. a typo in the schedule; still show the list
        log.debug("Could not plan the coming videos: %s", exc)
        runs = []
    free = list(range(len(queued)))  # topics not yet given a video, top first
    for when, fmt, retry in runs:
        if not free:
            break
        for n, i in enumerate(free):
            if queued[i]["format"] in (None, fmt):  # the same rule the autopilot uses to take a topic
                queued[i].update(when=when.isoformat(timespec="minutes"), slot=fmt, retry=retry)
                del free[n]
                break
    return queued, last_research, runs


def _prune(state: dict, now: dt.datetime, catch_up_hours: float) -> None:
    keep = max(dt.timedelta(days=3), _window(catch_up_hours) + dt.timedelta(days=1))
    cutoff = (now - keep).strftime("%Y-%m-%d %H:%M")
    for key in [k for k in state["slots"] if k[:16] < cutoff]:
        del state["slots"][key]


def next_run(schedule: list[dict], after: dt.datetime) -> tuple[dt.datetime, dict]:
    best: tuple[dt.datetime, dict] | None = None
    for item in schedule:
        hh, mm, days = _parse(item)
        for add in range(8):
            when = dt.datetime.combine((after + dt.timedelta(days=add)).date(), dt.time(hh, mm))
            if when > after and DAYS[when.weekday()] in days:
                if best is None or when < best[0]:
                    best = (when, item)
                break
    if best is None:
        raise RuntimeError("autopilot.schedule in config.yaml has no valid entries")
    return best


class SingleInstance:
    """Cross-process lock so only one autopilot runs at a time."""

    def __init__(self, name: str):
        self.path = data_home() / f"{name}.lock"
        self.fh = None

    def acquire(self) -> bool:
        self.fh = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.fh.close()
            self.fh = None
            return False

    def release(self) -> None:
        if self.fh:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.fh.seek(0)
                    msvcrt.locking(self.fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.fh.close()
            self.fh = None


def _default_execute(item: dict) -> bool | str:
    """Make one video: True when it worked, BUSY when it failed only because of a temporary problem,
    else False."""
    from .pipeline import JobOptions, Pipeline

    try:
        pipe = Pipeline(load_config())
        pipe.maintenance()  # catch up on failed uploads, delete old local copies
        fmt = item.get("format", "short")
        limit = int(pipe.cfg["autopilot"].get("max_waiting_shorts") or 0)
        waiting = pipe.waiting_to_publish(fmt) if fmt == "short" and limit > 0 else 0
        if waiting >= limit > 0:
            log.info("Autopilot: no new Short this time: %d are already waiting to go public "
                     "(autopilot.max_waiting_shorts is %d)", waiting, limit)
            return True
        pipe.run(JobOptions(fmt=item.get("format", "short"), topic=item.get("topic"),
                            pillar=item.get("pillar"), origin="autopilot"))
        if (pipe.cfg.get("posts") or {}).get("daily", True):
            try:  # today's two channel posts, ready in AutoTube Studio
                from . import posts
                posts.ensure_today(pipe.cfg)
            except Exception as exc:
                log.warning("Today's channel posts: %s", exc)
        return True
    except Exception as exc:
        log.error("Autopilot job failed: %s", exc)
        if is_temporary_error(exc):
            return BUSY
        try:  # fix what AutoTube can fix by itself (a full disk, a missing package, a broken cached file)
            from . import selfheal

            if selfheal.heal(exc, load_config()):
                return BUSY  # fixed: the next tries come sooner, like after a temporary problem
        except Exception as exc2:  # noqa: BLE001
            log.warning("Self-heal skipped: %s", exc2)
        return False


def _online() -> bool:
    """Can this PC reach Google's AI service? Not right after waking up, until Wi-Fi is back."""
    try:
        socket.create_connection(("generativelanguage.googleapis.com", 443), timeout=5).close()
        return True
    except OSError:
        return False


def _wait_for_internet(stop, max_minutes: int = 10) -> bool:
    """Wait (up to `max_minutes`) until the internet works. False only when the autopilot is stopping."""
    if _online():
        return True
    log.info("Autopilot: waiting for the internet (the PC may have just woken up)")
    deadline = dt.datetime.now() + dt.timedelta(minutes=max_minutes)
    while dt.datetime.now() < deadline:
        if stop.wait(timeout=15):
            return False
        if _online():
            log.info("Autopilot: the internet is back")
            return True
    log.warning("Autopilot: still no internet after %d minutes; trying anyway", max_minutes)
    return not stop.is_set()


def _handover_path() -> Path:
    return data_home() / HANDOVER_FILE


def _handing_over() -> bool:
    """Did an autopilot just stop to load a new version, with its fresh copy still starting up?"""
    try:
        return (dt.datetime.now().timestamp() - _handover_path().stat().st_mtime) < 120
    except OSError:
        return False


def _run_watched(execute: Callable[[dict], bool | str], item: dict, stuck_minutes: float,
                 poll: float = 15.0, grace: float = 120.0) -> bool | str:
    """execute(item), watched for a video that gets stuck (see jobwatch.py). Returns execute's outcome, or STUCK
    when the video made no progress for stuck_minutes and was still stuck after its programs were stopped."""
    if stuck_minutes <= 0:
        return execute(item)
    box: dict = {}

    def job() -> None:
        try:
            box["out"] = execute(item)
        except Exception as exc:  # noqa: BLE001 - execute normally reports failures itself
            log.error("Autopilot job failed: %s", exc)
            box["out"] = BUSY if is_temporary_error(exc) else False

    jobwatch.install()
    jobwatch.begin()
    worker = threading.Thread(target=job, daemon=True, name="video-job")
    worker.start()
    try:
        while worker.is_alive():
            worker.join(poll)
            if not worker.is_alive() or jobwatch.idle_seconds() < stuck_minutes * 60:
                continue
            log.error("Autopilot: the video has made no progress for %d minutes, so it is stuck. Last thing it did: "
                      "%s. It was waiting here:\n%s", stuck_minutes, jobwatch.where() or "?", jobwatch.stacks())
            stopped = kill_children()
            log.info("Autopilot: stopped %d program(s) the video had started; waiting for it to give up", stopped)
            worker.join(grace)
            if worker.is_alive():
                return STUCK
            break
    finally:
        jobwatch.end()
    return box.get("out", False)


def run_forever(stop: threading.Event | None = None, execute: Callable[[dict], bool | str] | None = None,
                status: dict | None = None, wait_for_lock: bool = False, restart_on_update: bool = False,
                handover: bool = False, on_stuck: Callable[[], None] | None = None) -> str | None:
    """Make each scheduled video on time, and make up recently missed ones (oldest first).
    Reloads config.yaml every cycle. With wait_for_lock (`autotube autopilot`: Start Autopilot.bat and the
    Windows startup shortcut), a running autopilot elsewhere (e.g. switched on inside AutoTube Studio) is
    waited for and taken over when it stops, instead of this one giving up.
    With restart_on_update (the background autopilot), it returns RESTART between videos once a new
    version of AutoTube is ready to load (see updates.py); the caller then starts a fresh copy, which
    passes `handover` (take over within 2 minutes, else leave it to whoever did).
    A video that gets stuck (no progress for autopilot.stuck_minutes, see jobwatch.py) counts as a failed try. If
    stopping its programs doesn't free it, this returns STUCK (the background autopilot; the caller starts a fresh
    copy) or calls on_stuck (AutoTube Studio restarts itself)."""
    stop = stop or threading.Event()
    execute = execute or _default_execute
    lock = SingleInstance("autopilot")
    if not lock.acquire():
        if handover:
            deadline = dt.datetime.now() + dt.timedelta(minutes=2)
            while not lock.acquire():
                if stop.wait(1) or dt.datetime.now() > deadline:
                    log.info("Autopilot: another autopilot is already running; this copy isn't needed.")
                    return None
        elif not wait_for_lock:
            raise RuntimeError("Another autopilot is already running (dashboard or startup task).")
        else:
            log.info("Autopilot: another autopilot is running (probably switched on in AutoTube Studio); "
                     "this one takes over when that one stops.")
            while not lock.acquire():
                if stop.wait(60):
                    return None
            log.info("Autopilot: the other autopilot stopped; taking over.")
    if handover:
        _handover_path().unlink(missing_ok=True)
        log.info("Autopilot: running the new version of AutoTube")
    try:  # one-time edits to config.yaml that updates can't make (they never overwrite it): see migrations.py
        from . import migrations

        migrations.run()
    except Exception as exc:  # noqa: BLE001 - never stop the autopilot over this
        log.warning("Couldn't check for config updates: %s", exc)
    watcher = updates.Watcher() if restart_on_update else None
    last_check = [0.0]

    def update_ready(cfg: dict) -> bool:
        """Checked between videos only, at most once every UPDATE_CHECK_SECONDS. Also where a new version is
        fetched from GitHub (every few hours, see ghupdate.py): never while a video is being made."""
        now = dt.datetime.now().timestamp()
        if now - last_check[0] < UPDATE_CHECK_SECONDS:
            return False
        last_check[0] = now
        try:
            from . import ghupdate

            ghupdate.check(cfg)
        except Exception as exc:  # an update that can't be fetched must not stop the videos
            log.warning("Couldn't check GitHub for a new version of AutoTube: %s", exc)
        if watcher is None or not updates.enabled(cfg):
            return False
        if not watcher.ready():
            return False
        log.info("Autopilot: restarting to load the new version of AutoTube (no video is being made)")
        try:
            _handover_path().write_text(dt.datetime.now().isoformat(timespec="seconds"))
        except OSError:
            pass
        return True

    state = load_state()
    idle_noted = False
    notes_stop = threading.Event()  # this computer's note for the other computer(s), every few minutes
    computers.keep_writing_notes(notes_stop, load_config)
    try:  # the phone app: live status out, its commands in (see phonesync.py; nothing until the app is built)
        from . import phonesync
        phonesync.start(notes_stop, load_config)
    except Exception as exc:
        log.warning("Couldn't start the phone app's sync: %s", exc)
    try:
        while not stop.is_set():
            cfg = load_config()
            ap = cfg["autopilot"]
            if update_ready(cfg):
                return RESTART
            schedule = computers.my_schedule(cfg)  # two computers: only this one's formats (autopilot.computers)
            if not schedule:
                if not idle_noted:
                    log.info("Autopilot: the other computer makes all the scheduled videos; checking every 10 minutes")
                    system_awake(False)
                    idle_noted = True
                if status is not None:
                    status.update(next_run=None, next_format=None)
                stop.wait(600 if watcher is None else min(600.0, UPDATE_CHECK_SECONDS))
                continue
            idle_noted = False
            catch_up = float(ap.get("catch_up_hours", 24) or 0)
            retry_minutes = int(ap.get("retry_failed_after_minutes") or 0)
            busy_hours = float(ap.get("busy_retry_hours", 4) or 0)
            now = dt.datetime.now()
            if state is None:  # first run with catch-up: learn which recent slots already have a video
                state = {"slots": seed_from_history(slots_between(schedule, now - _window(catch_up), now))}
            _prune(state, now, catch_up)
            note_schedule(state, schedule, now)
            due, wake, item, is_retry = plan(schedule, state, now, catch_up)
            fmt = item.get("format", "short")
            if due is None:
                save_state(state)
                if status is not None:
                    status.update(next_run=wake.isoformat(timespec="minutes"), next_format=fmt)
                log.info("Autopilot: next %s video at %s%s", fmt, wake.strftime("%a %d %b %H:%M"),
                         " (retry)" if is_retry else "")
                tick = 30.0 if watcher is None else min(30.0, UPDATE_CHECK_SECONDS)
                keep_up = bool(ap.get("stay_awake", True))
                config_seen = _config_stamp()
                while not stop.is_set() and dt.datetime.now() < wake:
                    # A few minutes before a video (e.g. Windows just woke the PC for it): don't fall back asleep.
                    system_awake(keep_up and (wake - dt.datetime.now()).total_seconds() <= WAKE_LEAD_SECONDS)
                    stop.wait(timeout=min(tick, max(1.0, (wake - dt.datetime.now()).total_seconds())))
                    if update_ready(cfg):
                        return RESTART
                    if _config_stamp() != config_seen:  # config.yaml was edited: plan again with the new schedule
                        break
                continue
            when = due[0]
            key = slot_key(when, item)
            rec = state["slots"].get(key) or {"attempts": 0}
            system_awake(bool(ap.get("stay_awake", True)) and not pause.is_paused())  # up until the video is made
            if pause.is_paused():  # the Pause button in AutoTube Studio: no new video until Resume
                log.info("Autopilot: paused; the %s video for %s starts when you press Resume",
                         fmt, when.strftime("%a %d %b %H:%M"))
                if status is not None:
                    status.update(next_run=when.isoformat(timespec="minutes"), next_format=fmt)
                while pause.is_paused() and not stop.is_set():
                    stop.wait(5)
                    if update_ready(cfg):
                        return RESTART
                continue  # re-plan after the pause (more slots may be due now)
            if not _wait_for_internet(stop):
                continue  # stopping
            now = dt.datetime.now()
            if rec.get("result") == "started":  # the last try was cut off, so it doesn't count as a try
                rec["attempts"] = max(0, int(rec.get("attempts", 1)) - 1)
                rec["interrupted"] = int(rec.get("interrupted", 0)) + 1
                log.info("Autopilot: the %s video for %s was cut off last time; making it again",
                         fmt, when.strftime("%a %d %b %H:%M"))
            elif is_retry:
                log.info("Autopilot: trying the %s video for %s again", fmt, when.strftime("%a %d %b %H:%M"))
            elif now - when > dt.timedelta(minutes=10):
                log.info("Autopilot: making up the %s video missed at %s (the PC was off, asleep or signed out)",
                         fmt, when.strftime("%a %d %b %H:%M"))
            rec.setdefault("first_try", now.isoformat(timespec="seconds"))
            rec.update(result="started", attempts=int(rec.get("attempts", 0)) + 1, retry_at=None)
            state["slots"][key] = rec
            save_state(state)
            if status is not None:
                status.update(running=True, next_run=when.isoformat(timespec="minutes"), next_format=fmt)
            outcome = _run_watched(execute, item, float(ap.get("stuck_minutes", STUCK_MINUTES) or 0))
            ok = outcome is True
            rec.update(result="ok" if ok else "failed", busy=outcome == BUSY)
            if outcome == STUCK:
                rec["stuck"] = int(rec.get("stuck", 0)) + 1
            if not ok:
                retry = next_try(rec, dt.datetime.now(), retry_minutes, busy_hours)
                rec["retry_at"] = retry.isoformat(timespec="seconds") if retry else None
                slot = when.strftime("%a %d %b %H:%M")
                if retry:
                    log.info("Autopilot: %s; trying the %s video for %s again at %s",
                             "the AI is busy" if rec["busy"] else "it failed", fmt, slot, retry.strftime("%H:%M"))
                else:
                    log.warning("Autopilot: giving up on the %s video for %s after %d tries",
                                fmt, slot, rec["attempts"])
            save_state(state)
            if status is not None:
                status.update(running=False, last_run=dt.datetime.now().isoformat(timespec="minutes"), last_ok=ok)
            if outcome == STUCK:  # still stuck inside Python: only a fresh autopilot frees it
                if watcher is not None or on_stuck is None:
                    log.info("Autopilot: starting again to free the stuck video")
                    try:
                        _handover_path().write_text(dt.datetime.now().isoformat(timespec="seconds"))
                    except OSError:
                        pass
                    return STUCK
                on_stuck()
                return None
    finally:
        notes_stop.set()
        lock.release()
        if status is not None:
            status.update(next_run=None, running=False)


# ---------------------------------------------------------------- always on


def _spawn_detached(cmd: list[str]) -> None:
    flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)) \
        if os.name == "nt" else 0
    subprocess.Popen(cmd, cwd=str(ROOT), creationflags=flags, close_fds=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def background_command(*extra: str) -> list[str]:
    """The background autopilot: what Start Autopilot.bat and AutoTube Studio start."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = pythonw if pythonw.exists() else Path(sys.executable)
    return [str(exe), str(ROOT / "main.py"), "autopilot", *extra]


def start_new_version(spawn: Callable[[list[str]], None] | None = None) -> None:
    """After run_forever returned RESTART: a fresh background autopilot, which loads the new code."""
    (spawn or _spawn_detached)(background_command("--handover"))


def ensure_running(spawn: Callable[[list[str]], None] | None = None) -> bool:
    """The autopilot is always on: if no autopilot is running (in the background or switched on inside
    AutoTube Studio), start the background one, the same one Start Autopilot.bat starts. AutoTube Studio
    calls this when it opens and every few minutes. Returns True if it started one."""
    if _handing_over():  # one is restarting itself to load a new version: its fresh copy takes over
        return False
    lock = SingleInstance("autopilot")
    if not lock.acquire():
        return False
    lock.release()
    (spawn or _spawn_detached)(background_command())
    log.info("Autopilot: none was running, so it was started in the background (it's always on).")
    return True


# ---------------------------------------------------------------- wake from sleep
# The PC can't make videos while it's off, but it can while it sleeps: a Windows scheduled task wakes it a couple
# of minutes before each video's time (only when plugged in: Windows' wake timers are off on battery), starts the
# autopilot if it isn't running, and the autopilot keeps the PC up until the video is made. Then Windows lets it
# sleep again. Shutting down or signing out still stops everything.

WAKE_TASK = "AutoTube Wake-up"
WAKE_MINUTES_BEFORE = 2
WAKE_LEAD_SECONDS = 180  # the autopilot keeps the PC awake from this long before a video's time
_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def wake_times(schedule: list[dict]) -> list[tuple[str, list[str]]]:
    """(HH:MM, days) for each scheduled video, WAKE_MINUTES_BEFORE minutes early (days move back one if that
    crosses midnight). Every slot is included, also ones another computer makes now, in case it's away."""
    out: dict[str, set[str]] = {}
    for item in schedule:
        hh, mm, days = _parse(item)
        early = dt.datetime(2000, 1, 3, hh, mm) - dt.timedelta(minutes=WAKE_MINUTES_BEFORE)  # 3 Jan 2000: a Monday
        shift = 0 if early.day == 3 else -1
        names = {_DAY_NAMES[(DAYS.index(d) + shift) % 7] for d in days}
        out.setdefault(early.strftime("%H:%M"), set()).update(names)
    return sorted((t, sorted(d, key=_DAY_NAMES.index)) for t, d in out.items())


def _ps(text: str | Path) -> str:
    return "'" + str(text).replace("'", "''") + "'"


def wake_script(schedule: list[dict]) -> str:
    """The PowerShell that registers the wake-up task (for the current user; no admin rights needed)."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    target = pythonw if pythonw.exists() else Path(sys.executable)
    triggers = []
    for hhmm, days in wake_times(schedule):
        if len(days) == 7:
            triggers.append(f"(New-ScheduledTaskTrigger -Daily -At {_ps(hhmm)})")
        else:
            triggers.append(f"(New-ScheduledTaskTrigger -Weekly -DaysOfWeek {','.join(days)} -At {_ps(hhmm)})")
    return (
        "$ErrorActionPreference = 'Stop'; "
        f"$action = New-ScheduledTaskAction -Execute {_ps(target)} "
        f"-Argument {_ps(chr(34) + str(ROOT / 'main.py') + chr(34) + ' ensure-autopilot')} -WorkingDirectory {_ps(ROOT)}; "
        f"$triggers = @({', '.join(triggers)}); "
        "$settings = New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
        "-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew; "
        "$principal = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) "
        "-LogonType Interactive -RunLevel Limited; "
        f"Register-ScheduledTask -TaskName {_ps(WAKE_TASK)} -Description "
        f"{_ps('Wakes the PC from sleep a few minutes before each AutoTube video and makes sure the autopilot runs.')} "
        "-Action $action -Trigger $triggers -Settings $settings -Principal $principal -Force | Out-Null"
    )


def install_wake() -> list[tuple[str, list[str]]]:
    """Create (or update to the current schedule) the wake-up task. Returns the wake times."""
    if os.name != "nt":
        raise RuntimeError("Waking from sleep is set up with Windows Task Scheduler; this isn't Windows.")
    schedule = load_config()["autopilot"]["schedule"]
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", wake_script(schedule)])
    return wake_times(schedule)


def uninstall_wake() -> bool:
    out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
               f"if (Get-ScheduledTask -TaskName {_ps(WAKE_TASK)} -ErrorAction SilentlyContinue) "
               f"{{ Unregister-ScheduledTask -TaskName {_ps(WAKE_TASK)} -Confirm:$false; 'removed' }}"])
    return "removed" in (out.stdout or "")


# ---------------------------------------------------------------- Windows startup


def _startup_link() -> Path:
    return (Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu"
            / "Programs" / "Startup" / "AutoTube Autopilot.lnk")


def install_startup() -> Path:
    """Start the autopilot silently every time you log in to Windows."""
    if os.name != "nt":
        raise RuntimeError("Startup install is only available on Windows; use cron/systemd elsewhere.")
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    target = pythonw if pythonw.exists() else Path(sys.executable)
    link = _startup_link()

    def q(p: Path | str) -> str:
        return str(p).replace("'", "''")

    script = (
        "$s = (New-Object -ComObject WScript.Shell).CreateShortcut('" + q(link) + "');"
        "$s.TargetPath = '" + q(target) + "';"
        "$s.Arguments = '\"" + q(ROOT / "main.py") + "\" autopilot';"
        "$s.WorkingDirectory = '" + q(ROOT) + "';"
        "$s.WindowStyle = 7;"
        "$s.Description = 'AutoTube autopilot';"
        "$s.Save()"
    )
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script])
    return link


def uninstall_startup() -> bool:
    link = _startup_link()
    if link.exists():
        link.unlink()
        return True
    return False
