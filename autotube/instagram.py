"""Instagram Reels: each Short is also posted to Instagram, through Meta's official Instagram API (the "Instagram
API with Instagram Login": a free Meta developer app and an Instagram professional account, no Facebook Page).

Setup (once): put the access token in .env as INSTAGRAM_ACCESS_TOKEN (README: "Post to Instagram"). The token lasts
60 days; the app renews it by itself about weekly and keeps the new one in credentials/instagram_token.json.

A Short is posted when it goes public on YouTube (its publish time has passed), from the copy in the "Reels ready"
folder with its caption, so both platforms get it at the same time. Instagram's API can't schedule posts."""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path

import requests

from .utils import ROOT, log

GRAPH = "https://graph.instagram.com"
TOKEN_FILE = ROOT / "credentials" / "instagram_token.json"
REFRESH_AFTER_DAYS = 7      # renew the 60-day token this often
PROCESS_WAIT_SECONDS = 600  # how long to wait for Instagram to process an uploaded Reel


class InstagramError(RuntimeError):
    pass


def _version(cfg: dict | None) -> str:
    return str(((cfg or {}).get("instagram") or {}).get("api_version") or "v23.0")


def _saved() -> dict:
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def token() -> str | None:
    """The newest token: the renewed one saved by the app, else the one pasted in .env."""
    env = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    saved = _saved()
    if saved.get("token") and saved.get("from_env") == env[-12:]:
        return saved["token"]
    return env or None


def is_configured() -> bool:
    return bool(token())


def _call(method: str, url: str, **kw) -> dict:
    resp = requests.request(method, url, timeout=kw.pop("timeout", 60), **kw)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400 or "error" in data:
        err = data.get("error") or {}
        msg = err.get("error_user_msg") or err.get("message") or resp.text[:300]
        if err.get("code") == 190:
            msg += " (the Instagram login expired or is invalid: make a new token, see README \"Post to Instagram\")"
        raise InstagramError(f"Instagram: {msg}")
    return data


def account(cfg: dict | None = None) -> dict:
    """{"user_id", "username"} of the connected Instagram account."""
    t = token()
    if not t:
        raise InstagramError("No Instagram token: add INSTAGRAM_ACCESS_TOKEN to .env (README: Post to Instagram).")
    return _call("GET", f"{GRAPH}/{_version(cfg)}/me", params={"fields": "user_id,username", "access_token": t})


def refresh_if_due() -> bool:
    """Renew the 60-day token about once a week (Instagram allows it once it's 24 hours old)."""
    t = token()
    if not t:
        return False
    saved = _saved()
    env = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    last = saved.get("refreshed") if saved.get("from_env") == env[-12:] else None
    if last and time.time() - float(last) < REFRESH_AFTER_DAYS * 86400:
        return False
    try:
        data = _call("GET", f"{GRAPH}/refresh_access_token",
                     params={"grant_type": "ig_refresh_token", "access_token": t})
    except InstagramError as exc:
        log.warning("Couldn't renew the Instagram login yet: %s", exc)
        return False
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps({"token": data["access_token"], "refreshed": time.time(),
                                      "from_env": env[-12:]}), encoding="utf-8")
    log.info("Renewed the Instagram login (good for another %d days).", int(data.get("expires_in", 0)) // 86400)
    return True


def post_reel(video: Path, caption: str, cfg: dict | None = None, share_to_feed: bool = True) -> str:
    """Upload a vertical video as a Reel and publish it. Returns the Instagram media id."""
    t = token()
    if not t:
        raise InstagramError("No Instagram token")
    ver = _version(cfg)
    user = account(cfg)["user_id"]
    created = _call("POST", f"{GRAPH}/{ver}/{user}/media", data={
        "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
        "share_to_feed": "true" if share_to_feed else "false", "access_token": t})
    container = created["id"]
    upload_url = created.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{ver}/{container}"
    data = video.read_bytes()
    _call("POST", upload_url, data=data, timeout=600,
          headers={"Authorization": f"OAuth {t}", "offset": "0", "file_size": str(len(data))})
    deadline = time.time() + PROCESS_WAIT_SECONDS
    while True:  # Instagram processes the video before it can be published
        st = _call("GET", f"{GRAPH}/{ver}/{container}", params={"fields": "status_code,status", "access_token": t})
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise InstagramError(f"Instagram couldn't process the video: {st.get('status') or code}")
        if time.time() > deadline:
            raise InstagramError("Instagram took too long to process the video (it's tried again later)")
        time.sleep(10)
    return _call("POST", f"{GRAPH}/{ver}/{user}/media_publish",
                 data={"creation_id": container, "access_token": t})["id"]


def _went_public(row: dict, now: dt.datetime) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(row.get("publish_at")).replace("Z", "+00:00"))
    except ValueError:  # published by hand ("by-you") or no time: when it was made
        return dt.datetime.fromisoformat(row["created_at"]).astimezone() if row.get("publish_at") == "by-you" else None


def _reel_file(cfg: dict, meta: dict, row: dict) -> Path | None:
    """The Short's copy in the Reels folder: from its metadata, or (Shorts made before that was saved) by title."""
    import re

    from . import growth

    if meta.get("reel") and Path(meta["reel"]).exists():
        return Path(meta["reel"])
    folder = growth.reels_dir(cfg)
    title = meta.get("title") or row.get("title") or ""
    name = re.sub(r'[<>:"/\\|?*#]+', "", title).strip()[:80].rstrip(". ")  # as growth.save_reel names it
    if not folder or not name or not folder.exists():
        return None
    found = sorted(folder.glob(f"* {glob_escape(name)}.mp4"))
    return found[-1] if found else None


def glob_escape(text: str) -> str:
    return "".join(f"[{c}]" if c in "[]*?" else c for c in text)


def post_due(cfg: dict, limit: int = 2, dry_run: bool = False) -> list[tuple[int, str]]:
    """Post the Shorts that went public on YouTube in the last `instagram.catch_up_days` days and aren't on
    Instagram yet (at most `limit` per run, oldest first). Returns (library id, Instagram media id or "dry run")."""
    from . import history

    icfg = cfg.get("instagram") or {}
    if not icfg.get("post_reels", True) or not is_configured():
        return []
    if not dry_run:
        refresh_if_due()
    now = dt.datetime.now(dt.timezone.utc)
    since = now - dt.timedelta(days=float(icfg.get("catch_up_days", 2)))
    due = []
    for row in history.recent(300):
        if row.get("format") != "short" or row.get("status") != "uploaded" or not row.get("folder"):
            continue
        public = _went_public(row, now)
        if not public or not (since <= public <= now):
            continue
        meta_path = Path(row["folder"]) / "metadata.json"
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if meta.get("instagram"):
            continue
        reel = _reel_file(cfg, meta, row)
        if not reel:
            continue
        due.append((public, row, meta, meta_path, reel))
    done = []
    for _, row, meta, meta_path, reel in sorted(due, key=lambda d: d[0])[:limit]:
        caption_file = reel.with_suffix(".txt")
        caption = caption_file.read_text(encoding="utf-8") if caption_file.exists() else meta.get("title", "")
        if dry_run:
            done.append((row["id"], "dry run"))
            continue
        try:
            media = post_reel(reel, caption, cfg, bool(icfg.get("share_to_feed", True)))
        except Exception as exc:
            log.warning("Couldn't post #%d to Instagram (tried again before the next video): %s", row["id"], exc)
            meta["instagram_error"] = str(exc)[:300]
            meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
            continue
        meta.update(instagram=media, instagram_posted=now.isoformat(timespec="seconds"))
        meta.pop("instagram_error", None)
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        log.info("Posted #%d to Instagram as a Reel: %s", row["id"], row.get("title"))
        done.append((row["id"], media))
    return done
