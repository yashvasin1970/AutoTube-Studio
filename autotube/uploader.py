"""YouTube upload through the official YouTube Data API v3 (OAuth 2.0)."""
from __future__ import annotations

import json
import random
import time
from pathlib import Path

from .utils import CREDENTIALS_DIR, log

ANALYTICS_SCOPE = "https://www.googleapis.com/auth/yt-analytics.readonly"  # watch time, % viewed (read-only)
MANAGE_SCOPE = "https://www.googleapis.com/auth/youtube.force-ssl"  # change a video's settings (e.g. schedule it)
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
    ANALYTICS_SCOPE,
    MANAGE_SCOPE,
]
BASE_SCOPES = SCOPES[:2]  # what logins made before analytics was added hold
CLIENT_SECRET = CREDENTIALS_DIR / "client_secret.json"
TOKEN_FILE = CREDENTIALS_DIR / "token.json"
CHANNEL_FILE = CREDENTIALS_DIR / "channel.txt"
CHANNEL_ID_FILE = CREDENTIALS_DIR / "channel_id.txt"
RETRYABLE_STATUS = {500, 502, 503, 504}
EXPIRED_HINT = ("YouTube login expired. Google ends logins after 7 days while the app's sign-in screen is in "
                "Testing mode. Click 'Connect YouTube' in the dashboard (or run: autotube auth) to sign in again.")


def is_authorized() -> bool:
    return TOKEN_FILE.exists()


def has_client_file() -> bool:
    return CLIENT_SECRET.exists()


def channel_name() -> str | None:
    try:
        return CHANNEL_FILE.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def channel_id() -> str | None:
    """The connected channel's ID, looked up once (a read-only request) and then remembered."""
    try:
        cached = CHANNEL_ID_FILE.read_text(encoding="utf-8").strip()
        if cached:
            return cached
    except OSError:
        pass
    if not is_authorized():
        return None
    try:
        items = client().channels().list(part="id", mine=True).execute().get("items", [])
    except Exception as exc:  # offline or login expired: the caller falls back to YouTube Studio
        log.debug("Couldn't look up the channel ID: %s", exc)
        return None
    if not items:
        return None
    CHANNEL_ID_FILE.write_text(items[0]["id"], encoding="utf-8")
    return items[0]["id"]


def posts_url() -> str:
    """Where the user creates a channel post: their channel's Posts tab (signed in, it has a "Create post" box)."""
    cid = channel_id()
    return f"https://www.youtube.com/channel/{cid}/posts" if cid else "https://studio.youtube.com/"


def _credentials(interactive: bool):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    creds = None
    if TOKEN_FILE.exists():
        # Use the permissions this login was actually given: asking a refresh for more (e.g. analytics, added later)
        # would fail, and stop uploads until the user reconnects.
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), _granted_scopes() or BASE_SCOPES)
    if creds and creds.valid:
        return creds
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
            return creds
        except Exception as exc:
            if "invalid_grant" in str(exc) or "expired" in str(exc).lower() or "revoked" in str(exc).lower():
                TOKEN_FILE.unlink(missing_ok=True)  # useless now; the dashboard shows "Connect YouTube"
            if not interactive:
                raise RuntimeError(EXPIRED_HINT) from exc
    if not interactive:
        raise RuntimeError("YouTube is not connected yet. Click 'Connect YouTube' in the dashboard "
                           "(or run: autotube auth).")
    if not CLIENT_SECRET.exists():
        raise FileNotFoundError(
            f"OAuth client file not found at {CLIENT_SECRET}. Follow 'Connect YouTube' in README.md."
        )
    from google_auth_oauthlib.flow import InstalledAppFlow

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    # Give up after 5 minutes if the browser sign-in is abandoned (or Google shows an error page),
    # instead of waiting forever.
    try:
        creds = flow.run_local_server(port=0, prompt="consent", access_type="offline", timeout_seconds=300)
    except Exception as exc:
        if "timeout" in type(exc).__name__.lower():
            raise RuntimeError("The Google sign-in wasn't finished within 5 minutes. If Google showed "
                               "'Error 403: access_denied', add your Gmail as a test user (see README), "
                               "then try again.") from exc
        raise
    CREDENTIALS_DIR.mkdir(exist_ok=True)
    TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


def client(interactive: bool = False):
    from googleapiclient.discovery import build

    return build("youtube", "v3", credentials=_credentials(interactive), cache_discovery=False)


def _granted_scopes() -> list[str]:
    try:
        scopes = json.loads(TOKEN_FILE.read_text(encoding="utf-8")).get("scopes") or []
    except (OSError, ValueError):
        return []
    return scopes.split() if isinstance(scopes, str) else list(scopes)


def has_analytics() -> bool:
    """Was the current YouTube login given permission to read analytics (logins from before 22 Nov 2026 weren't;
    clicking Reconnect YouTube adds it)?"""
    return ANALYTICS_SCOPE in _granted_scopes()


def can_manage() -> bool:
    """Was the current login allowed to change video settings (added 22 Nov 2026; Reconnect YouTube adds it)?"""
    return MANAGE_SCOPE in _granted_scopes()


def reschedule(video_id: str, publish_at: str) -> bool:
    """Move a waiting video's go-public time (it must still be private on YouTube). False if it's already public."""
    yt = client()
    items = yt.videos().list(part="status", id=video_id).execute().get("items", [])
    if not items or items[0]["status"].get("privacyStatus") != "private":
        return False
    st = items[0]["status"]
    body = {k: st[k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids",
                               "containsSyntheticMedia") if k in st}
    body.update(privacyStatus="private", publishAt=publish_at)
    yt.videos().update(part="status", body={"id": video_id, "status": body}).execute()
    return True


def schedule(video_id: str, publish_at: str) -> bool:
    """Make a private video go public at publish_at (RFC 3339 UTC), keeping its other settings. False if it isn't
    a private, unscheduled video any more (the user published or scheduled it themselves)."""
    yt = client()
    items = yt.videos().list(part="status", id=video_id).execute().get("items", [])
    if not items:
        return False
    st = items[0]["status"]
    if st.get("privacyStatus") != "private" or st.get("publishAt"):
        return False
    body = {k: st[k] for k in ("embeddable", "license", "publicStatsViewable", "selfDeclaredMadeForKids",
                               "containsSyntheticMedia") if k in st}
    body.update(privacyStatus="private", publishAt=publish_at)
    yt.videos().update(part="status", body={"id": video_id, "status": body}).execute()
    return True


def public_ids(video_ids: list[str]) -> set[str]:
    """Which of these videos are public now (scheduled ones go public by themselves)."""
    yt, out = client(), set()
    for i in range(0, len(video_ids), 50):
        for v in yt.videos().list(part="status", id=",".join(video_ids[i:i + 50])).execute().get("items", []):
            if v["status"].get("privacyStatus") == "public":
                out.add(v["id"])
    return out


HANDLE_FILE = CREDENTIALS_DIR / "channel_handle.txt"
PLAYLISTS_FILE = CREDENTIALS_DIR / "playlists.json"


def subscribe_url() -> str | None:
    """https://www.youtube.com/@handle?sub_confirmation=1 (opens the channel with the subscribe box showing).
    The handle is looked up once and remembered."""
    try:
        handle = HANDLE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        handle = ""
    if not handle:
        if not is_authorized():
            return None
        items = client().channels().list(part="snippet", mine=True).execute().get("items", [])
        handle = (items[0]["snippet"].get("customUrl") or "").strip() if items else ""
        if not handle:
            return None
        HANDLE_FILE.write_text(handle, encoding="utf-8")
    handle = handle if handle.startswith("@") else "@" + handle
    return f"https://www.youtube.com/{handle}?sub_confirmation=1"


def add_to_playlist(video_id: str, title: str, description: str = "") -> str:
    """Put a video in the channel's public playlist called `title`, making the playlist the first time (needs
    the manage permission). Returns the playlist id."""
    import json as _json

    try:
        known = _json.loads(PLAYLISTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    yt = client()
    pid = known.get(title)
    if not pid:  # one the channel already has with this name, or a new one
        resp = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
        pid = next((p["id"] for p in resp.get("items", []) if p["snippet"]["title"] == title), None)
        if not pid:
            body = {"snippet": {"title": title[:150], "description": description[:5000]},
                    "status": {"privacyStatus": "public"}}
            pid = yt.playlists().insert(part="snippet,status", body=body).execute()["id"]
        known[title] = pid
        PLAYLISTS_FILE.write_text(_json.dumps(known, indent=1), encoding="utf-8")
    yt.playlistItems().insert(part="snippet", body={"snippet": {
        "playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()
    return pid


def post_comment(video_id: str, text: str) -> str:
    """Post a comment as the channel on its own video (needs the manage permission). Returns the comment's id."""
    body = {"snippet": {"videoId": video_id, "topLevelComment": {"snippet": {"textOriginal": text}}}}
    return client().commentThreads().insert(part="snippet", body=body).execute()["id"]


def analytics_client():
    from googleapiclient.discovery import build

    if not has_analytics():
        raise RuntimeError("YouTube analytics isn't allowed for this login yet: click Reconnect YouTube.")
    return build("youtubeAnalytics", "v2", credentials=_credentials(False), cache_discovery=False)


def authorize(fresh: bool = False) -> str:
    """Interactive OAuth login in the browser. Returns the connected channel's title.
    fresh=True forgets the old login first (used by the dashboard's Connect button)."""
    if fresh:
        TOKEN_FILE.unlink(missing_ok=True)
    yt = client(interactive=True)
    items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
    title = items[0]["snippet"]["title"] if items else "(this Google account has no YouTube channel yet)"
    CHANNEL_FILE.write_text(title, encoding="utf-8")
    if items:  # a different Google account may mean a different channel
        CHANNEL_ID_FILE.write_text(items[0]["id"], encoding="utf-8")
    else:
        CHANNEL_ID_FILE.unlink(missing_ok=True)
    return title


def _clean_text(s: str) -> str:
    return s.replace("<", "").replace(">", "")


def fit_tags(tags: list[str], limit: int = 460) -> list[str]:
    """YouTube caps tags at 500 characters (tags with spaces count their quotes)."""
    out, used = [], 0
    for t in tags:
        t = _clean_text(t).strip()[:60]
        cost = len(t) + (2 if " " in t else 0) + 1
        if t and used + cost <= limit:
            out.append(t)
            used += cost
    return out


def _explain(err) -> str:
    try:
        data = json.loads(err.content.decode("utf-8"))
        reason = data["error"]["errors"][0].get("reason", "")
        message = data["error"].get("message", "")
    except Exception:
        reason, message = "", str(err)
    hints = {
        "quotaExceeded": "Daily YouTube API quota used up. Uploads resume after the quota resets (midnight Pacific).",
        "uploadLimitExceeded": "YouTube's daily upload limit for this channel was reached.",
        "forbidden": "The connected account cannot upload to this channel.",
    }
    return f"YouTube API error: {message} {hints.get(reason, '')}".strip()


def upload(video: Path, *, title: str, description: str, tags: list[str], category_id: int | str,
           privacy: str = "private", made_for_kids: bool = False, notify: bool = True,
           synthetic: bool = False, language: str = "en", publish_at: str | None = None,
           thumbnail: Path | None = None, on_progress=None) -> str:
    from googleapiclient.errors import HttpError
    from googleapiclient.http import MediaFileUpload

    yt = client()
    status: dict = {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(made_for_kids), "embeddable": True}
    if synthetic:
        status["containsSyntheticMedia"] = True
    if publish_at:  # scheduled publishing requires private until the publish time
        status["privacyStatus"] = "private"
        status["publishAt"] = publish_at
    body = {
        "snippet": {
            "title": _clean_text(title)[:100],
            "description": _clean_text(description)[:4900],
            "tags": fit_tags(tags),
            "categoryId": str(category_id),
            "defaultLanguage": language,
            "defaultAudioLanguage": language,
        },
        "status": status,
    }
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
    request = yt.videos().insert(part="snippet,status", body=body, media_body=media,
                                 notifySubscribers=bool(notify))
    response, retries = None, 0
    while response is None:
        try:
            state, response = request.next_chunk()
            if state and on_progress:
                on_progress(state.progress())
        except HttpError as err:
            if err.resp.status in RETRYABLE_STATUS and retries < 8:
                retries += 1
                time.sleep(min(60, 2 ** retries + random.random()))
                continue
            raise RuntimeError(_explain(err)) from err
        except (ConnectionError, TimeoutError, OSError) as err:
            if retries < 8:
                retries += 1
                time.sleep(min(60, 2 ** retries + random.random()))
                continue
            raise
    video_id = response["id"]
    log.info("Uploaded: https://youtu.be/%s (%s)", video_id, status["privacyStatus"])
    if thumbnail and Path(thumbnail).exists():
        try:
            yt.thumbnails().set(videoId=video_id,
                                media_body=MediaFileUpload(str(thumbnail), mimetype="image/jpeg")).execute()
        except HttpError as err:
            log.warning("Custom thumbnail not set (%s). Custom thumbnails need a phone-verified channel.",
                        _explain(err))
    return video_id
