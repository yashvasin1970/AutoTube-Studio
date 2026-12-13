"""The AutoTube phone app's link to this PC, through ntfy (the same free push service as the alerts).

While the autopilot runs, this PC posts a small encrypted summary to a private ntfy topic whenever something changes:
the video being made and its steps, the latest videos, Coming up, pause, the channel's numbers. The phone app shows
it live and keeps the last one, so it still shows where things stood when the PC is off (ntfy.sh keeps messages for
12 hours; the app keeps its own copy for good).

The phone sends commands the same way (add, move or remove a topic, pause or resume, upload a held-back video). This
PC runs them as soon as it's on: ntfy keeps them 12 hours, so ones sent while it was off run when it's back.

Everything is encrypted (AES-GCM) with a key made on this PC (<data home>/phone.json) and built into the app, so only
your phone can read the topics or send commands. The app's screens (autotube/phone/app/index.html) go the same way
when they change, so the app updates itself without reinstalling.

ntfy.sh lets one internet connection post about 250 messages a day; this keeps to DAILY_BUDGET, leaving the rest for
the alerts. Nothing is sent until the phone app has been built (`autotube phone-app`), which makes the key."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
import threading
import time
import urllib.request
import zlib
from pathlib import Path
from typing import Callable

from .utils import data_home, log

APP_DIR = Path(__file__).resolve().parent / "phone"
UI_FILE = APP_DIR / "app" / "index.html"
PREFIX = "AT1"
MAX_PART = 3800          # characters of sealed text per message (ntfy turns bodies over 4096 bytes into attachments)
DAILY_BUDGET = 170       # messages a day for the app (ntfy.sh allows about 250 per connection; alerts use the rest)
REPLY_BUDGET = 195       # replies to the phone's commands may go a little over
LOW_BUDGET = 120         # past this, progress updates while a video is made slow down
HEARTBEAT = 60 * 60      # seconds: a fresh summary at least this often, so the app can tell the PC is on
SETTLE = 20              # seconds a change must stay before it's sent (quick changes go as one message)
STEP_GAP = 20            # seconds between updates when the video moves to its next step
PROGRESS_GAP = 180       # seconds between progress-only updates while a video is made (600 when low on budget)
CHECK = 5                # seconds between looks at what changed
STATS_EVERY = 3 * 3600   # seconds between reads of the channel's numbers from YouTube (2 quota units each)
UI_RESEND = 30 * 60      # the app can ask for its screens again at most this often
UI_SETTLE = 10 * 60      # new screens go out once their file has stayed the same this long (edits come in bursts)
CMD_MAX_AGE = 13 * 3600  # commands older than this are ignored (ntfy keeps them 12 hours)
VIDEOS = 15              # latest videos in the summary
TOPICS = 25              # queued topics in the summary
ENC_LABEL = b"autotube-phone-enc"


# ---------------------------------------------------------------- key and topics

def _key_file() -> Path:
    return data_home() / "phone.json"


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def settings(create: bool = False) -> dict | None:
    """This PC's phone-app key and its ntfy topics; None before the app was first built (unless create)."""
    path = _key_file()
    data = _read_json(path)
    if not data.get("key"):
        if not create:
            return None
        data = {"key": base64.b64encode(secrets.token_bytes(32)).decode(),
                "created": dt.datetime.now().isoformat(timespec="seconds")}
        path.write_text(json.dumps(data, indent=1), encoding="utf-8")
    key = base64.b64decode(data["key"])

    def topic(name: str) -> str:  # secret names: nobody can find them without the key
        return "atp-" + hmac.new(key, b"topic:" + name.encode(), hashlib.sha256).hexdigest()[:24]

    return {"key": key, "out": topic("out"), "cmd": topic("cmd"), "ui": topic("ui")}


def server(cfg: dict) -> str:
    return str((cfg.get("alerts") or {}).get("ntfy_server") or "https://ntfy.sh").rstrip("/")


def enabled(cfg: dict) -> bool:
    return bool((cfg.get("phone_app") or {}).get("enabled", True)) and settings() is not None


# ---------------------------------------------------------------- sealing (the app does the same in Box.java)

def _enc_key(key: bytes) -> bytes:
    return hmac.new(key, ENC_LABEL, hashlib.sha256).digest()


def seal(key: bytes, kind: str, obj) -> str:
    """JSON -> zlib -> AES-256-GCM (the kind is authenticated, so a summary can't pass for a command) -> base64url."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    nonce = secrets.token_bytes(12)
    data = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)
    return base64.urlsafe_b64encode(nonce + AESGCM(_enc_key(key)).encrypt(nonce, data, kind.encode())).decode()


def unseal(key: bytes, kind: str, text: str):
    """The object sealed by seal(), or None when it isn't one of ours (wrong key, kind, or tampered)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    try:
        raw = base64.urlsafe_b64decode(text.strip() + "=" * (-len(text.strip()) % 4))
        return json.loads(zlib.decompress(AESGCM(_enc_key(key)).decrypt(raw[:12], raw[12:], kind.encode())))
    except Exception:
        return None


def messages(kind: str, sealed: str) -> list[str]:
    """A sealed text as ntfy message bodies: "AT1 <kind> <id> <part> <parts> <text>"."""
    mid = secrets.token_hex(4)
    parts = [sealed[i:i + MAX_PART] for i in range(0, len(sealed), MAX_PART)] or [""]
    return [f"{PREFIX} {kind} {mid} {n + 1} {len(parts)} {part}" for n, part in enumerate(parts)]


def parse(body: str) -> tuple[str, str, int, int, str] | None:
    bits = (body or "").split(" ", 5)
    if len(bits) != 6 or bits[0] != PREFIX:
        return None
    try:
        return bits[1], bits[2], int(bits[3]), int(bits[4]), bits[5]
    except ValueError:
        return None


def ui_bundle() -> tuple[str, str] | None:
    """The app's screens and their version (a hash of the file)."""
    try:
        html = UI_FILE.read_text(encoding="utf-8")
    except OSError:
        return None
    return hashlib.sha256(html.encode("utf-8")).hexdigest()[:12], html


# ---------------------------------------------------------------- the summary the phone shows

def _short(text, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[:n - 1] + "…"


def _local(ts: str | None) -> str | None:
    """A naive local time from the database as ISO with this PC's UTC offset (phones may be in another zone)."""
    if not ts:
        return None
    try:
        when = dt.datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return str(ts)
    if when.tzinfo is None:
        when = when.astimezone()
    return when.isoformat(timespec="seconds")


def _live(m: dict | None) -> dict | None:
    if not m:
        return None
    steps = {name: [s.get("state"), _short(s.get("note"), 90)] for name, s in (m.get("steps") or {}).items()}
    return {"vid": m.get("vid"), "f": m.get("format"), "s": m.get("status"), "msg": _short(m.get("message"), 80),
            "p": round(float(m.get("progress") or 0), 3), "t": _short(m.get("title") or m.get("topic"), 120),
            "st": _local(m.get("started")), "up": _local(m.get("updated")), "fin": _local(m.get("finished")),
            "err": _short(m.get("error"), 300), "steps": steps, "o": m.get("origin")}


def _videos(views: dict) -> list[dict]:
    from . import history

    out = []
    for row in history.recent(VIDEOS * 3):
        if row.get("status") == "failed":  # failed tries aren't videos (their topics go back to Coming up)
            continue
        yid = row.get("youtube_id")
        out.append({"id": row["id"], "f": row.get("format"), "t": _short(row.get("title") or row.get("topic"), 110),
                    "s": row.get("status"), "y": yid, "p": _local(row.get("publish_at")),
                    "e": _short(row.get("error"), 260), "c": _local(row.get("created_at")),
                    **({"v": views[yid]} if yid and yid in views else {})})
        if len(out) >= VIDEOS:
            break
    return out


def snapshot(cfg: dict, stats: dict | None = None, acks: list | None = None, ui: str | None = None,
             sent: int = 0) -> dict:
    """Everything the app shows, kept small (one ntfy message when possible)."""
    from . import computers, making, pause, updates
    from .autopilot import coming_up

    now = dt.datetime.now()
    queued, research, runs = coming_up(cfg, now)
    topics = [{"f": q.get("format"), "t": _short(q.get("topic"), 140), "a": _short(q.get("angle"), 160),
               "w": _local(q.get("when")), "sl": q.get("slot"), "r": bool(q.get("retry"))} for q in queued[:TOPICS]]
    stats = stats or {}
    return {
        "pc": {"name": computers.computer_name(), "v": updates.VERSION, "at": now.astimezone().isoformat(
            timespec="seconds"), "ui": ui},
        "paused": pause.paused_since() if pause.is_paused() else None,
        "live": _live(making.current()),
        "videos": _videos(stats.get("per") or {}),
        "topics": topics, "queued": len(queued), "research": research,
        "runs": [[_local(when.isoformat(timespec="minutes")), fmt, bool(retry)] for when, fmt, retry in runs[:12]],
        "schedule": [{k: v for k, v in item.items() if k in ("time", "format", "days")}
                     for item in computers.my_schedule(cfg)],
        "channel": {k: v for k, v in stats.items() if k != "per"},
        "acks": list(acks or [])[-12:],
        "sent": sent, "budget": DAILY_BUDGET,
    }


def _signature(snap: dict) -> str:
    """What counts as a change worth sending: not the clock, the message count or progress-only moves."""
    live = dict(snap.get("live") or {})
    for k in ("msg", "p", "up"):
        live.pop(k, None)
    keep = {k: v for k, v in snap.items() if k not in ("pc", "sent", "live")}
    keep["ui"] = (snap.get("pc") or {}).get("ui")  # new screens for the app
    return hashlib.sha1(json.dumps([keep, live], sort_keys=True, default=str).encode()).hexdigest()


def channel_numbers(youtube_ids: list[str]) -> dict:
    """Subscribers, views and videos, plus each listed video's views (2 YouTube quota units)."""
    from . import uploader

    if not uploader.is_authorized():
        return {}
    yt = uploader.client()
    st = yt.channels().list(part="statistics", mine=True).execute()["items"][0]["statistics"]
    out = {"subs": int(st.get("subscriberCount", 0)), "views": int(st.get("viewCount", 0)),
           "videos": int(st.get("videoCount", 0)), "at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "per": {}}
    if youtube_ids:
        for it in yt.videos().list(part="statistics", id=",".join(youtube_ids[:50])).execute().get("items", []):
            out["per"][it["id"]] = int(it.get("statistics", {}).get("viewCount", 0))
    return out


# ---------------------------------------------------------------- the phone's commands

def _clean(text, n: int) -> str:
    return " ".join(str(text or "").replace("||", "|").split())[:n]


def _line(fmt: str | None, topic: str, angle: str) -> str:
    from .pipeline import queue_line

    line = queue_line(fmt or "short", topic, angle)
    return line if fmt else line.split(": ", 1)[1]  # no "short:"/"long:" = either format


def _same(parsed, fmt: str | None, topic: str) -> bool:
    have, want = parsed[1].casefold(), topic.casefold()
    hit = have == want or (want.endswith("…") and have.startswith(want[:-1]))  # the app shows long topics cut short
    return hit and (fmt is None or parsed[0] in (None, fmt))


def _take_out(fmt: str | None, topic: str) -> str | None:
    """Remove a queued topic from topics.txt; its line, or None when it isn't queued (any more)."""
    from . import pipeline

    try:
        lines = pipeline.TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        return None
    for i, text in enumerate(lines):
        parsed = pipeline.parse_queue_line(text)
        if parsed and _same(parsed, fmt, topic):
            del lines[i]
            pipeline.TOPICS_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
            return text.strip()
    return None


def add_topic(topic: str, angle: str = "", fmt: str | None = None, first: bool = True) -> tuple[bool, str]:
    from . import pipeline

    topic, angle = _clean(topic, 200), _clean(angle, 800)
    if not topic:
        return False, "The topic is empty"
    fmt = fmt if fmt in ("short", "long") else None
    line = _line(fmt, topic, angle)
    if first:
        return (True, "Added: it's made next") if pipeline.put_back(line) else (False, "It's already in Coming up")
    try:
        lines = pipeline.TOPICS_FILE.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    if any(p and _same(p, fmt, topic) for p in map(pipeline.parse_queue_line, lines)):
        return False, "It's already in Coming up"
    pipeline.TOPICS_FILE.write_text("\n".join(lines + [line]) + "\n", encoding="utf-8")
    return True, "Added at the end of Coming up"


class Sync:
    """Posts the summary when something changes and runs the phone's commands. Use start() in the autopilot."""

    def __init__(self, load_cfg: Callable[[], dict], post: Callable[[str, str, str], str] | None = None,
                 numbers: Callable[[list[str]], dict] | None = None, clock: Callable[[], float] = time.time):
        self.load_cfg = load_cfg
        self.post = post or self._post
        self.numbers = numbers or channel_numbers
        self.clock = clock
        self.wake = threading.Event()
        self.lock = threading.Lock()
        self.state = _read_json(self._state_file())
        self.acks: list[dict] = list(self.state.get("acks") or [])
        self.stats: dict = {}
        self.stats_at = 0.0
        self.sent_sig = ""
        self.pending_sig, self.pending_since = "", 0.0
        self.last_sent = 0.0
        self.last_progress = -1.0
        self.force = False
        self.ui_checked = 0.0
        self.ui_seen: tuple[str, float] = ("", 0.0)  # the screens' version on disk, and since when
        self.parts: dict[str, dict] = {}
        self.uploading: set[int] = set()
        self.paused_until = 0.0  # after ntfy said "too many messages"
        try:
            from . import history
            history.init()  # the video library (made by the first video; a new PC may not have it yet)
        except Exception as exc:
            log.debug("Phone app: no video library yet: %s", exc)
        self.retry_at, self.backoff = 0.0, 30.0  # after a message couldn't be sent (no internet)

    # -- bookkeeping
    @staticmethod
    def _state_file() -> Path:
        return data_home() / "phonesync.json"

    def _save(self) -> None:
        self.state["acks"] = self.acks[-12:]
        try:
            self._state_file().write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        except OSError as exc:
            log.debug("Couldn't save the phone sync state: %s", exc)

    def sent_today(self) -> int:
        today = dt.date.today().isoformat()
        if self.state.get("day") != today:
            self.state.update(day=today, sent=0)
        return int(self.state.get("sent", 0))

    def _spend(self, n: int, reply: bool = False) -> bool:
        with self.lock:
            if self.clock() < self.paused_until:
                return False
            if self.sent_today() + n > (REPLY_BUDGET if reply else DAILY_BUDGET):
                return False
            self.state["sent"] = self.sent_today() + n
            self._save()
            return True

    def _post(self, srv: str, topic: str, body: str) -> str:
        req = urllib.request.Request(f"{srv}/{topic}", data=body.encode("utf-8"), method="POST",
                                     headers={"Content-Type": "text/plain; charset=utf-8"})
        with urllib.request.urlopen(req, timeout=20) as resp:
            return str(json.loads(resp.read() or b"{}").get("id", ""))

    def _send(self, cfg: dict, s: dict, topic: str, kind: str, obj, reply: bool = False) -> bool:
        if self.clock() < self.retry_at:
            return False
        bodies = messages(kind, seal(s["key"], kind, obj))
        if not self._spend(len(bodies), reply):
            log.debug("Phone app: no messages left for today (%s not sent)", kind)
            return False
        done = 0
        try:
            for body in bodies:
                self.post(server(cfg), topic, body)
                done += 1
            self.backoff = 30.0
            return True
        except Exception as exc:
            with self.lock:  # unsent messages don't count
                self.state["sent"] = max(0, self.sent_today() - (len(bodies) - done))
                self._save()
            if "429" in str(exc):  # ntfy's daily limit for this connection: wait an hour
                self.paused_until = self.clock() + 3600
            self.retry_at = self.clock() + self.backoff  # no internet: try again in 30 s, 1 min, ... 15 min
            self.backoff = min(self.backoff * 2, 900)
            log.info("Couldn't update the phone app: %s", exc)
            return False

    def ack(self, cid: str, ok: bool | None, note: str) -> None:
        with self.lock:
            self.acks = [a for a in self.acks if a.get("id") != cid] + [
                {"id": cid, "ok": ok, "note": _short(note, 200), "at": dt.datetime.now().astimezone().isoformat(
                    timespec="seconds")}]
            self._save()
        self.force = True
        self.wake.set()

    # -- the summary
    def tick(self) -> bool:
        """Send the summary if it's due. True when something was sent."""
        cfg = self.load_cfg()
        if not enabled(cfg):
            return False
        s = settings()
        now = self.clock()
        if now - self.ui_checked >= 60:  # the app's screens changed: send them (the app installs them itself)
            self.ui_checked = now
            self.send_ui(cfg, s)
        if now - self.stats_at >= STATS_EVERY:
            self.stats_at = now
            try:
                from . import history
                ids = [r["youtube_id"] for r in history.recent(VIDEOS * 3) if r.get("youtube_id")][:VIDEOS]
                self.stats = self.numbers(ids) or self.stats
            except Exception as exc:
                log.debug("Phone app: couldn't read the channel's numbers: %s", exc)
        bundle = ui_bundle()
        snap = snapshot(cfg, self.stats, self.acks, bundle[0] if bundle else None, self.sent_today())
        sig = _signature(snap)
        live = snap.get("live") or {}
        running = live.get("s") == "running"
        if sig != self.pending_sig:
            self.pending_sig, self.pending_since = sig, now
        due, reply = False, False
        if self.force:
            due, reply = True, True
        elif sig != self.sent_sig:
            due = now - self.last_sent >= STEP_GAP if running else now - self.pending_since >= SETTLE
        elif running and abs(float(live.get("p") or 0) - self.last_progress) >= 0.02:
            gap = PROGRESS_GAP if self.sent_today() < LOW_BUDGET else PROGRESS_GAP * 10 / 3
            due = now - self.last_sent >= gap
        if not due and now - self.last_sent >= HEARTBEAT:
            due = True
        if not due:
            return False
        if not self._send(cfg, s, s["out"], "state", snap, reply):
            return False
        self.force = False
        self.sent_sig, self.last_sent, self.last_progress = sig, now, float(live.get("p") or 0)
        return True

    def send_ui(self, cfg: dict, s: dict, again: bool = False) -> bool:
        bundle = ui_bundle()
        if not bundle:
            return False
        version, html = bundle
        if not again:
            if self.state.get("ui") == version:
                return False
            if self.ui_seen[0] != version:
                self.ui_seen = (version, self.clock())
            if self.clock() - self.ui_seen[1] < UI_SETTLE:
                return False
        if again and self.clock() - float(self.state.get("ui_at", 0)) < UI_RESEND:
            return False
        if self._send(cfg, s, s["ui"], "ui", {"v": version, "html": html}, reply=again):
            with self.lock:
                self.state.update(ui=version, ui_at=self.clock())
                self._save()
            log.info("Phone app: sent its new screens (%s)", version)
            return True
        return False

    # -- commands
    def handle(self, body: str, msg_id: str = "") -> None:
        """One message from the command topic (the phone's commands; anything else is ignored)."""
        s = settings()
        got = parse(body)
        if not s or not got or got[0] != "cmd":
            return
        _, mid, part, total, text = got
        if total > 1:  # a long command comes in parts
            parts = self.parts.setdefault(mid, {})
            parts[part] = text
            if len(parts) < total:
                return
            text = "".join(parts[i] for i in range(1, total + 1))
            self.parts.pop(mid, None)
        cmd = unseal(s["key"], "cmd", text)
        if not isinstance(cmd, dict) or not cmd.get("id"):
            log.debug("Phone app: ignored a message that isn't from your phone")
            return
        cid = str(cmd["id"])[:40]
        with self.lock:
            done = list(self.state.get("done") or [])
            if cid in done:
                return
            self.state["done"] = (done + [cid])[-200:]
            if msg_id:
                self.state["cmd_since"] = msg_id
            self._save()
        age = time.time() - float(cmd.get("at") or 0) / 1000
        if age > CMD_MAX_AGE:
            self.ack(cid, False, "Not done: it was sent more than 12 hours ago, while the PC was off")
            return
        try:
            ok, note = self.run(cmd)
        except Exception as exc:
            log.warning("Phone app: the command %s failed: %s", cmd.get("op"), exc)
            ok, note = False, f"It failed: {exc}"
        log.info("Phone app: %s -> %s", cmd.get("op"), note)
        self.ack(cid, ok, note)  # ok None: still running (an upload), another ack follows

    def run(self, cmd: dict) -> tuple[bool | None, str]:
        from . import pause

        op = cmd.get("op")
        if op == "ping":
            return True, "PC is on"
        if op == "pause":
            pause.set_paused(True)
            return True, "Paused: the video being made stops at the next safe point"
        if op == "resume":
            pause.set_paused(False)
            return True, "Resumed"
        if op == "add_topic":
            return add_topic(cmd.get("topic", ""), cmd.get("angle", ""), cmd.get("format"), bool(cmd.get("first", True)))
        if op in ("remove_topic", "move_top"):
            fmt = cmd.get("format") if cmd.get("format") in ("short", "long") else None
            line = _take_out(fmt, _clean(cmd.get("topic"), 200))
            if not line:
                return False, "It isn't in Coming up any more (maybe it's being made)"
            if op == "remove_topic":
                return True, "Removed from Coming up"
            from .pipeline import put_back
            put_back(line)
            return True, "Moved to the top: it's made next"
        if op == "upload":
            return self.upload(cmd)
        if op == "send_ui":
            cfg = self.load_cfg()
            sent = self.send_ui(cfg, settings(), again=True)
            return True, "Sent the app's screens" if sent else "The app's screens were sent recently"
        return False, f"Unknown command: {op}"

    def upload(self, cmd: dict) -> tuple[bool | None, str]:
        """Upload a rendered video (held back for review, or its upload failed): as a private draft, or scheduled for
        the next free publish time. Runs in the background; the phone hears when it's done."""
        from . import history

        try:
            vid = int(cmd.get("vid"))
        except (TypeError, ValueError):
            return False, "Which video?"
        row = history.get(vid) or {}
        if row.get("status") == "uploaded":
            return False, "It's already on YouTube"
        if row.get("status") != "rendered" or not row.get("video_path") or not Path(row["video_path"]).exists():
            return False, "That video has no finished file on the PC"
        with self.lock:
            if vid in self.uploading:
                return False, "It's already uploading"
            self.uploading.add(vid)
        cid, schedule = str(cmd["id"])[:40], cmd.get("mode") == "schedule"

        def work():
            from .pipeline import Pipeline
            try:
                pipe = Pipeline(self.load_cfg())
                publish_at = pipe.short_publish_at(row.get("format") or "short") if schedule else None
                pipe.upload_existing(vid, privacy="private", publish_at=publish_at)
                when = ""
                if publish_at:
                    local = dt.datetime.fromisoformat(publish_at.replace("Z", "+00:00")).astimezone()
                    when = local.strftime(" It goes public %a %d %b at %H:%M.")
                self.ack(cid, True, ("Uploaded." + when) if publish_at else
                         "Uploaded as a private draft: watch it in the YouTube Studio app, then make it public there.")
            except Exception as exc:
                log.warning("Phone app: uploading video %d failed: %s", vid, exc)
                self.ack(cid, False, f"The upload failed: {exc}")
            finally:
                with self.lock:
                    self.uploading.discard(vid)

        threading.Thread(target=work, daemon=True, name=f"phone-upload-{vid}").start()
        from . import pause
        if pause.is_paused():
            return None, "Waiting: video making is paused, so it uploads when you resume"
        return None, "Uploading to YouTube…"

    def listen(self, stop: threading.Event) -> None:
        """Follow the command topic (one long-lived connection; ntfy sends a keepalive every 45 seconds)."""
        backoff = 5
        while not stop.is_set():
            cfg = self.load_cfg()
            s = settings() if enabled(cfg) else None
            if not s:
                stop.wait(60)
                continue
            since = self.state.get("cmd_since") or "12h"
            try:
                with urllib.request.urlopen(f"{server(cfg)}/{s['cmd']}/json?since={since}", timeout=120) as resp:
                    backoff = 5
                    for raw in resp:
                        if stop.is_set():
                            return
                        try:
                            event = json.loads(raw)
                        except ValueError:
                            continue
                        if event.get("event") == "message":
                            self.handle(event.get("message", ""), event.get("id", ""))
            except Exception as exc:
                log.debug("Phone app: command connection closed (%s); reconnecting", exc)
            stop.wait(backoff)
            backoff = min(backoff * 2, 300)

    def loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.tick()
            except Exception as exc:
                log.debug("Phone app: couldn't update: %s", exc)
            self.wake.wait(CHECK)
            self.wake.clear()


def start(stop: threading.Event, load_cfg: Callable[[], dict]) -> Sync:
    """Run the phone app's sync while the autopilot runs (two background threads)."""
    sync = Sync(load_cfg)
    threading.Thread(target=sync.loop, args=(stop,), daemon=True, name="phone-sync").start()
    threading.Thread(target=sync.listen, args=(stop,), daemon=True, name="phone-commands").start()
    return sync


def status() -> dict:
    """For AutoTube Studio: is the phone app set up, and how many messages went today."""
    st = _read_json(data_home() / "phonesync.json")
    return {"set_up": settings() is not None, "sent_today": int(st.get("sent", 0)) if st.get("day") ==
            dt.date.today().isoformat() else 0, "budget": DAILY_BUDGET}
