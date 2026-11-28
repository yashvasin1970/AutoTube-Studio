"""Stock footage search and download (NASA, Wikimedia Commons, Pixabay, Pexels) with a local cache.

Wikimedia Commons adds real footage and photos of the exact subject (Tejas, BrahMos, INS Vikrant, PSLV...), which
the stock sites don't have: most of it is the Indian government's own media under its open licence (GODL-India).
Photos become moving shots in render.py (a slow camera move; a blurred backdrop in vertical videos)."""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import requests

from .utils import data_home, log, media_duration, media_size

KEY_ENV = {"pexels": "PEXELS_API_KEY", "pixabay": "PIXABAY_API_KEY"}
NO_KEY_PROVIDERS = {"nasa", "commons"}  # NASA's library and Wikimedia Commons need no key
IMAGE_SECONDS = 3600.0  # a photo can fill a shot of any length
SHARP_CROP_SIDE = 1440  # pixels a clip needs on its short side when it's cropped the other way round
COMMONS_MAX_BYTES = 150 * 1024 ** 2  # bigger Commons videos are left out (streaming them breaks when Wikimedia throttles)
COMMONS_REST_MIN = 600  # after "too many requests", leave Commons alone at least this long (seconds)
COMMONS_GAP = 0.5       # seconds between requests to Wikimedia: one at a time, never in bursts
# Pixabay tags fireworks "rocket" and "launch": they kept turning up in missile and rocket videos (24 Nov 2026).
DECOY_TAGS = {"firework", "fireworks", "pyrotechnic", "pyrotechnics", "sparkler", "sparklers", "new year", "diwali"}
_COMMONS_API_LOCK = threading.Lock()
_COMMONS_LAST = [0.0]
SEARCH_TTL = 7 * 24 * 3600

# NASA's library mixes great B-roll with press conferences; skip the talking-head kinds.
NASA_TALK = re.compile(r"\b(conference|briefing|interview|town ?hall|q ?& ?a|podcast|live|panel|remarks|speech|"
                       r"teleconference|lecture|webinar|hangout|chat|discussion|forum|meeting|symposium|hearing|"
                       r"ceremony|award|keynote|talk|recap|this week|news|update|explains|explained)\b", re.I)
NASA_BROLL = re.compile(r"\b(b-?roll|animation|visuali[sz]ation|launch|liftoff|footage|time-?lapse|beauty|"
                        r"flyover|fly-?through|render|landing|rollout|test fire|hot fire|imagery)\b", re.I)
# Commons files that aren't footage of the thing itself: maps, logos, diagrams, models, VIPs posing, events.
COMMONS_SKIP = re.compile(r"\b(maps?|logo|diagram|chart|graph|plot|flag|emblem|insignia|badge|seal|coat of arms|"
                          r"stamp|drawing|sketch|schematic|screenshot|poster|infographic|signature|banner|cartoon|"
                          r"illustration|icon|models?|replica|toy|minister|visits?|meeting|ceremony|inaugurat\w*|"
                          r"address\w*|felicitat\w*|award\w*|delegation|calls on|sorties|selfie|portrait|"
                          r"exhibition|stall|bell|plaque|patch|uniform)\b", re.I)
COMMONS_LICENCES = re.compile(r"godl|cc0|cc[- ]by|public domain|attribution", re.I)


@dataclass
class Clip:
    provider: str
    id: str
    url: str
    width: int
    height: int
    duration: float
    page_url: str = ""
    author: str = ""
    tags: str = ""          # words describing the clip (Pixabay tags / Pexels page slug)
    path: Path | None = None
    kind: str = "video"     # video | image (a photo, animated when rendered)
    license: str = ""       # e.g. "GODL-India", "CC BY-SA 4.0" (Commons; shown in the credits)
    size: int = 0           # bytes of a Commons video (very big ones are streamed)

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.id}"

    @property
    def portrait(self) -> bool:
        return self.height > self.width


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


_STOPWORDS = set("""the and for are but not you all any can had her was one our out has his how its may new now
old see two who did get him let say she too use that with have this will your from they know want been good much
some time very when come here just like long make many more only over such take than them well were what into
year also back most even then there these their those which while about after again could would should where
other being under very just first three four five said each look down from because does doing over across""".split())


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def context_vocab(text: str) -> set[str]:
    """Meaningful words of the whole video's visual queries, used to judge whether a clip is on-theme."""
    return {_stem(w) for w in _words(text) if len(w) > 2 and w not in _STOPWORDS}


def context_fit(query: str, clip: Clip, vocab: set[str]) -> int:
    """How many of the clip's *other* tags fit the video. An underwater octopus tagged "ocean, sea"
    fits an ocean-facts video; an "octopus" carnival ride tagged "fairground" does not."""
    query_words = {_stem(w) for w in _words(query)}
    tags = {_stem(w) for w in _words(clip.tags)} - query_words
    return len(tags & vocab)


def relevance(query: str, clip: Clip) -> tuple[int, int]:
    """(how many query words appear in the clip's tags, whether the first word - usually the
    subject - does). Stops "octopus eye" from picking a human eye just because "eye" matched."""
    words = [w for w in _words(query) if len(w) > 2 or w.isdigit()]
    tags = set(_words(clip.tags))

    def has(w: str) -> bool:
        return bool({w, w + "s", w + "es", w[:-1] if w.endswith("s") else w} & tags)

    hits = [has(w) for w in words]
    return sum(hits), int(bool(hits and hits[0]))


def good_match(query: str, clip: Clip) -> bool:
    """Every query word matched, or at least the subject (first word)."""
    total, subject = relevance(query, clip)
    n = len([w for w in _words(query) if len(w) > 2 or w.isdigit()])
    return n == 0 or total == n or subject == 1


@dataclass
class ShotRequest:
    queries: list[str]                      # specific to this shot's narration, best first
    seconds: float
    fallback: list[str] = field(default_factory=list)  # generic pillar visuals
    clip: Clip | None = None
    quality: str = "none"                   # strong | subject | weak | generic | none (how well it matched)
    subject_expected: bool = False          # the shot's search names the video's main subject
    shows_subject: bool = False             # ...and the chosen clip is tagged with it


class StockFootage:
    def __init__(self, cfg: dict):
        wanted = cfg["visuals"].get("providers") or []
        self.providers = [p for p in wanted
                          if p in NO_KEY_PROVIDERS or os.environ.get(KEY_ENV.get(p, ""), "").strip()]
        self.cache = data_home() / "cache"
        (self.cache / "clips").mkdir(parents=True, exist_ok=True)
        (self.cache / "search").mkdir(parents=True, exist_ok=True)
        self.http = requests.Session()
        # Wikimedia asks for a descriptive User-Agent and throttles generic ones
        self.http.headers["User-Agent"] = "AutoTubeStudio/1.0 (personal low-volume video maker) python-requests"
        self._commons_lock = threading.Lock()  # Wikimedia throttles parallel downloads: one at a time

    @property
    def enabled(self) -> bool:
        return bool(self.providers)

    # -- search -----------------------------------------------------------

    def search(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        clips: list[Clip] = []
        for provider in self.providers:  # ask every source; ranking below picks the best
            if provider == "commons" and self.commons_resting():
                continue
            try:
                clips += self._search_cached(provider, query, orientation, min_side)
            except Exception as exc:
                log.warning("%s search failed for %r: %s", provider, query, exc)
        # Leave out decoys (fireworks for a "rocket launch") unless the search asks for them, and Commons videos
        # too big to download.
        asked = query.lower()
        clips = [c for c in clips
                 if not any(t in c.tags.lower() and t not in asked for t in DECOY_TAGS)
                 and not (c.provider == "commons" and c.kind == "video" and c.size > COMMONS_MAX_BYTES)]
        want_portrait = orientation == "portrait"
        order = {p: i for i, p in enumerate(self.providers)}
        # Most relevant first (cropping a great clip beats a vertical irrelevant one), then moving footage
        # before photos, then matching orientation, then preferred source, then sharper footage.
        scores = {c.key: relevance(query, c) for c in clips}
        clips.sort(key=lambda c: (-scores[c.key][0], -scores[c.key][1], c.kind == "image",
                                  c.portrait != want_portrait, order.get(c.provider, 9), -min(c.width, c.height)))
        return clips

    def _search_cached(self, provider: str, query: str, orientation: str, min_side: int) -> list[Clip]:
        key = hashlib.sha1(f"v3|{provider}|{query.lower()}|{orientation}|{min_side}".encode()).hexdigest()
        cache_file = self.cache / "search" / f"{key}.json"
        if cache_file.exists() and time.time() - cache_file.stat().st_mtime < SEARCH_TTL:
            try:
                return [Clip(**c) for c in json.loads(cache_file.read_text(encoding="utf-8"))]
            except Exception:
                pass
        search = {"pexels": self._pexels, "pixabay": self._pixabay, "nasa": self._nasa,
                  "commons": self._commons}[provider]
        clips = search(query, orientation, min_side)
        cache_file.write_text(json.dumps([{k: v for k, v in c.__dict__.items() if k != "path"} for c in clips]),
                              encoding="utf-8")
        return clips

    @staticmethod
    def _pick_file(files: list[dict], min_side: int, portrait: bool | None = None) -> dict | None:
        """Smallest file that is still sharp enough; otherwise the sharpest available.
        A wide clip in a vertical video (or a tall one in a wide video) is cropped to about a third of its width,
        so it needs more pixels: then the smallest file of at least 1440p is taken, up to 4K (a 1080p clip cropped
        to vertical is enlarged about 2x and looks blurry; most stock sites offer 1080p or 4K, nothing between)."""
        files = [f for f in files if f.get("url") and f.get("width") and f.get("height")]
        if not files:
            return None
        if portrait is not None:
            sharper = [f for f in files if (f["height"] > f["width"]) != portrait
                       and min(f["width"], f["height"]) >= SHARP_CROP_SIDE and max(f["width"], f["height"]) <= 4096]
            if sharper:
                return min(sharper, key=lambda f: f["width"] * f["height"])
        good = [f for f in files if min(f["width"], f["height"]) >= min_side]
        if good:
            return min(good, key=lambda f: f["width"] * f["height"])
        return max(files, key=lambda f: f["width"] * f["height"])

    def _pexels(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        resp = self.http.get(
            "https://api.pexels.com/videos/search",
            params={"query": query, "orientation": orientation, "per_page": 30},
            headers={"Authorization": os.environ["PEXELS_API_KEY"].strip()},
            timeout=25,
        )
        resp.raise_for_status()
        out = []
        for v in resp.json().get("videos", []):
            files = [{"url": f.get("link"), "width": f.get("width"), "height": f.get("height")}
                     for f in v.get("video_files", []) if f.get("file_type") == "video/mp4"]
            best = self._pick_file(files, min_side, orientation == "portrait")
            if not best:
                continue
            page = v.get("url", "")
            # Pexels has no tags field; the page slug ("/video/octopus-on-a-reef-123/") describes the clip.
            slug = re.sub(r"\d+/?$", "", page.rstrip("/").rsplit("/", 1)[-1]).replace("-", " ")
            tags = " ".join([slug] + [str(t) for t in (v.get("tags") or [])])
            out.append(Clip("pexels", str(v["id"]), best["url"], int(best["width"]), int(best["height"]),
                            float(v.get("duration") or 0), page, (v.get("user") or {}).get("name", ""), tags))
        return out

    def _pixabay(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        resp = self.http.get(
            "https://pixabay.com/api/videos/",
            params={"key": os.environ["PIXABAY_API_KEY"].strip(), "q": query[:100], "per_page": 30,
                    "safesearch": "true", "video_type": "film"},
            timeout=25,
        )
        resp.raise_for_status()
        out = []
        for h in resp.json().get("hits", []):
            vids = h.get("videos") or {}
            files = [vids[k] for k in ("large", "medium", "small") if (vids.get(k) or {}).get("url")]
            best = self._pick_file(files, min_side, orientation == "portrait")
            if not best:
                continue
            out.append(Clip("pixabay", str(h["id"]), best["url"], int(best["width"]), int(best["height"]),
                            float(h.get("duration") or 0), h.get("pageURL", ""), h.get("user", ""),
                            h.get("tags", "")))
        return out

    def _nasa(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        """NASA Image and Video Library: public-domain mission footage (no key needed)."""
        resp = self.http.get("https://images-api.nasa.gov/search",
                             params={"q": query, "media_type": "video"}, timeout=25)
        resp.raise_for_status()
        out = []
        for item in resp.json().get("collection", {}).get("items", [])[:50]:
            d = (item.get("data") or [{}])[0]
            title = d.get("title", "") or ""
            if not d.get("nasa_id") or not item.get("href") or NASA_TALK.search(title):
                continue
            words = [title] + [str(k) for k in (d.get("keywords") or [])[:12]] + [(d.get("description") or "")[:160]]
            # Duration and the exact file are resolved only for clips that actually get used.
            out.append(Clip("nasa", d["nasa_id"], item["href"], 1920, 1080, 0.0,
                            f"https://images.nasa.gov/details/{d['nasa_id']}", "NASA", ", ".join(words)))
        out.sort(key=lambda c: not NASA_BROLL.search(c.tags[:200]))  # B-roll and animations first
        return out[:30]

    def commons_resting(self) -> bool:
        """True while Wikimedia has asked us to slow down ("too many requests"): Commons is left out until then."""
        try:
            return time.time() < float((self.cache / "commons_rest_until").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False

    def _commons_rest(self, seconds: float) -> None:
        seconds = min(1800, max(COMMONS_REST_MIN, seconds))
        log.info("Wikimedia asked for a pause; using the other footage sources for the next %d min",
                 max(1, round(seconds / 60)))
        (self.cache / "commons_rest_until").write_text(str(time.time() + seconds), encoding="utf-8")

    def _commons(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        """Wikimedia Commons: real videos and photos of named machines, ships, rockets and places."""
        def ask(kind: str) -> list[dict]:
            with _COMMONS_API_LOCK:  # one request at a time across the whole app, a little apart
                if self.commons_resting():
                    raise RuntimeError("Wikimedia asked for a pause")
                time.sleep(max(0.0, _COMMONS_LAST[0] + COMMONS_GAP - time.time()))
                try:
                    return self._commons_query(query, kind)
                finally:
                    _COMMONS_LAST[0] = time.time()

        def text(meta: dict, key: str, limit: int) -> str:
            raw = str((meta.get(key) or {}).get("value", ""))
            return " ".join(re.sub(r"<[^>]+>", " ", raw).split())[:limit]

        videos, photos = ask("video"), ask("bitmap")
        return self._commons_clips(videos, photos, text)

    def _commons_query(self, query: str, kind: str) -> list[dict]:
        resp = self.http.get("https://commons.wikimedia.org/w/api.php", params={
            "action": "query", "format": "json", "generator": "search", "gsrsearch": f"{query} filetype:{kind}",
            "gsrnamespace": 6, "gsrlimit": 20, "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 1920, "iiextmetadatafilter": "LicenseShortName|Artist|Categories|ImageDescription"},
            timeout=25)
        if resp.status_code == 429:  # too many requests: leave Commons alone for a while
            after = resp.headers.get("Retry-After", "")
            self._commons_rest(int(after) if after.isdigit() else 0)
        resp.raise_for_status()
        pages = (resp.json().get("query") or {}).get("pages", {}).values()
        return sorted(pages, key=lambda p: p.get("index", 0))

    def _commons_clips(self, videos: list[dict], photos: list[dict], text) -> list[Clip]:
        out = []
        for kind, pages in (("video", videos), ("image", photos)):
            for p in pages:
                info = (p.get("imageinfo") or [{}])[0]
                meta = info.get("extmetadata") or {}
                title = re.sub(r"\.[a-z0-9]+$", "", p.get("title", "").removeprefix("File:"), flags=re.I)
                title = title.replace("_", " ")
                w, h = int(info.get("width") or 0), int(info.get("height") or 0)
                licence = text(meta, "LicenseShortName", 40)
                if not w or not h or COMMONS_SKIP.search(title) or NASA_TALK.search(title) \
                        or not COMMONS_LICENCES.search(licence):
                    continue
                size = 0
                if kind == "video":
                    dur = float(info.get("duration") or 0)
                    if dur < 3 or min(w, h) < 720:  # smaller videos look blurry blown up to 1080p
                        continue
                    url, size = info.get("url", ""), int(info.get("size") or 0)
                    if size > COMMONS_MAX_BYTES:
                        continue
                else:
                    if not str(info.get("mime", "")).startswith(("image/jpeg", "image/png", "image/webp")) \
                            or min(w, h) < 600 or max(w, h) < 900:
                        continue
                    dur, url = IMAGE_SECONDS, info.get("thumburl") or info.get("url", "")
                    if info.get("thumbwidth"):  # the 1920-wide copy (or the original if it's smaller)
                        w, h = int(info["thumbwidth"]), int(info.get("thumbheight") or h)
                if not url:
                    continue
                tags = ", ".join([title, text(meta, "Categories", 200).replace("|", ", "),
                                  text(meta, "ImageDescription", 200)])
                out.append(Clip("commons", str(p.get("pageid")), url, w, h, dur, info.get("descriptionurl", ""),
                                text(meta, "Artist", 60) or "Wikimedia Commons", tags, kind=kind, license=licence,
                                size=size))
        return out

    def _nasa_stream(self, clip: Clip) -> str:
        """Pick the sharpest usable MP4 of a NASA item and return its URL; FFmpeg streams just the seconds it
        needs, so the original (usually 1080p or more) costs little more than the 720p "large" copy. The clip's
        real picture size is measured, so the renderer knows how much it has to be enlarged."""
        files = self.http.get(clip.url, timeout=25).json()
        mp4s = [f for f in files if isinstance(f, str) and f.lower().endswith(".mp4")]
        picks = [f for pref in ("~orig.mp4", "~large.mp4", "~medium.mp4") for f in mp4s if f.endswith(pref)]
        if not picks:
            raise RuntimeError("no MP4 version available")
        for pick in picks:
            url = pick.replace("http://", "https://")
            duration = media_duration(url)
            if duration < 3:
                continue
            w, h = media_size(url)
            clip.duration = duration
            if w and h:
                clip.width, clip.height = w, h
            return url
        raise RuntimeError("video too short or unreadable")

    # -- assignment & download -------------------------------------------

    def fill(self, shots: list[ShotRequest], orientation: str, min_side: int, seed: int,
             context: str = "", exclude: set[str] | None = None, reject: set[str] | None = None,
             subject_from: list[ShotRequest] | None = None) -> dict | None:
        """Pick a distinct clip for every shot (where possible) and download them.
        `context` is all of the video's visual queries, used to prefer on-theme clips.
        `exclude`: clip keys already used elsewhere (not picked fresh, but a long one may be reused).
        `reject`: clip keys never to pick again (rejected by the AI visual check).
        `subject_from`: all of the video's shots, for working out its main subject when re-filling a few."""
        if not self.enabled:
            return None
        rng = random.Random(seed)
        vocab = context_vocab(context)
        results: dict[str, list[Clip]] = {}
        rejected: set[str] = set(reject or ())
        used: set[str] = set(exclude or ()) | rejected

        # The video's main subject: words that show up in the searches of many shots ("crow" in a
        # crow video). When a search mentions it, the clip must actually show it - otherwise
        # "city street crows" happily returns an empty street.
        # Counted per scene (shots of one scene share the same searches).
        scenes = {frozenset(s.queries) for s in (subject_from or shots)}
        doc_freq: dict[str, int] = {}
        spelling: dict[str, str] = {}  # stem -> a real word to search with ("octopu" -> "octopus")
        for queries in scenes:
            stems = set()
            for q in queries:
                for w in _words(q):
                    if len(w) > 2 and w not in _STOPWORDS:
                        stems.add(_stem(w))
                        spelling.setdefault(_stem(w), w)
            for w in stems:
                doc_freq[w] = doc_freq.get(w, 0) + 1
        main_subject = {w for w, n in doc_freq.items() if n >= max(2, 0.35 * len(scenes))}
        subject_order = sorted(main_subject, key=lambda w: -doc_freq[w])

        def shows_subject(query: str, clip: Clip) -> bool:
            needed = {_stem(w) for w in _words(query)} & main_subject
            return needed <= {_stem(w) for w in _words(clip.tags)}

        def fresh(query: str) -> list[Clip]:
            q = query.strip().lower()
            if not q:
                return []
            if q not in results:  # searches are lazy and cached, so re-checking is free
                results[q] = self.search(q, orientation, min_side)
            resting = self.commons_resting()
            return [c for c in results[q] if c.key not in used and not (resting and c.provider == "commons")]

        def long_enough(query: str, seconds: float) -> list[Clip]:
            return [c for c in fresh(query)[:8] if c.duration >= seconds]

        def best(query: str, options: list[Clip]) -> list[Clip]:
            """Most relevant options, then the most on-theme among them; randomness only breaks
            exact ties, so it never trades away relevance."""
            if not options:
                return []

            def rank(c: Clip):  # moving footage beats a photo that matches just as well
                return (shows_subject(query, c) or c.provider == "pexels", relevance(query, c), c.kind != "image")

            top = max(rank(c) for c in options)
            tied = [c for c in options if rank(c) == top]
            fit = {c.key: context_fit(query, c, vocab) for c in tied}
            top_fit = max(fit.values())
            return [c for c in tied if fit[c.key] == top_fit]

        def on_theme(query: str, clip: Clip) -> bool:
            # Pexels gives no real tags (only the page slug) but its search is already semantic.
            if not vocab or clip.provider == "pexels":
                return True
            fit = context_fit(query, clip, vocab)
            n_tags = len(set(_words(clip.tags)))
            # One stray tag ("sea" on a 33-tag barbecue clip) is not enough to call a clip on-theme.
            return fit >= 2 or (fit == 1 and n_tags <= 7)

        def strong(query: str, clip: Clip) -> bool:
            """Matches every word of a multi-word query, or matches the subject AND fits the video's
            theme (so an "octopus" carnival ride or grilled octopus doesn't count)."""
            if clip.provider != "pexels" and not shows_subject(query, clip):
                return False
            total, _ = relevance(query, clip)
            n = len([w for w in _words(query) if len(w) > 2 or w.isdigit()])
            if n >= 2 and total == n:
                return True
            return good_match(query, clip) and total > 0 and on_theme(query, clip)

        def strong_pick(query: str, seconds: float) -> Clip | None:
            options = [c for c in long_enough(query, seconds) if strong(query, c)]
            if options:  # plays without looping
                return rng.choice(best(query, options)[:4])
            options = [c for c in fresh(query)[:8] if strong(query, c)]
            return best(query, options)[0] if options else None  # short: it will loop

        def subject_pick(query: str, seconds: float) -> Clip | None:
            """The search mentions the main subject but nothing matched it exactly
            ("city street crows"): show the subject itself rather than an empty street."""
            mentioned = {_stem(w) for w in _words(query)} & main_subject
            for stem in [s for s in subject_order if s in mentioned]:
                term = spelling[stem]
                # All unused results that show the subject in the video's sense of the word
                # (an "octopus" carnival ride or grilled octopus is not an octopus video clip).
                options = [c for c in fresh(term) if shows_subject(term, c) and on_theme(term, c)]
                options = [c for c in options if c.duration >= seconds] or options
                if options:
                    return rng.choice(best(term, options)[:4])
            return None

        use_count: dict[str, int] = {}

        def reuse_pick(query: str, seconds: float) -> Clip | None:
            """Long videos need ~85 clips. When fresh matches run out, reuse a long clip that already
            matched (a different random part of it is shown) instead of dropping to weak footage."""
            q = query.strip().lower()
            options = [c for c in results.get(q, []) if c.key in used and c.key not in rejected
                       and c.kind != "image" and use_count.get(c.key, 0) < 3 and c.duration >= 4 * seconds
                       and strong(query, c)]
            return rng.choice(options) if options else None

        def assign(todo: list[ShotRequest]) -> None:
            """Pick a clip for each of these shots (they keep None if nothing fits)."""
            for shot in todo:
                primary, alternatives = shot.queries[0], shot.queries[1:]
                quality = "strong"
                # 1) this shot's own search (shots of a scene take turns between its searches)
                pick = strong_pick(primary, shot.seconds)
                if not pick:
                    pick, quality = subject_pick(primary, shot.seconds), "subject"
                # 2) the scene's other searches
                for query in alternatives:
                    if pick:
                        break
                    pick, quality = strong_pick(query, shot.seconds), "strong"
                    if not pick:
                        pick, quality = subject_pick(query, shot.seconds), "subject"
                # 3) a different part of a long clip that already matched
                for query in shot.queries:
                    if pick:
                        break
                    pick, quality = reuse_pick(query, shot.seconds), "strong"
                # 4) weaker match on the shot's own queries, but still on-theme
                if not pick:
                    quality = "weak"
                    for query in shot.queries:
                        options = [c for c in fresh(query)[:8] if on_theme(query, c)]
                        options = [c for c in options if c.duration >= shot.seconds] or options
                        if options:
                            pick = rng.choice(best(query, options)[:4])
                            break
                # 5) generic pillar footage
                if not pick:
                    quality = "generic"
                    for query in shot.fallback:
                        options = long_enough(query, shot.seconds) or fresh(query)[:4]
                        if options:
                            pick = rng.choice(options[:4])
                            break
                mentioned = {_stem(w) for q in shot.queries for w in _words(q)} & main_subject
                shot.subject_expected = bool(mentioned)
                if pick:
                    used.add(pick.key)
                    use_count[pick.key] = use_count.get(pick.key, 0) + 1
                    shot.clip = pick
                    shot.quality = quality
                    shot.shows_subject = bool(mentioned) and mentioned <= {_stem(w) for w in _words(pick.tags)}

        assign(shots)
        for attempt in (1, 2):
            unique = {s.clip.key: s.clip for s in shots if s.clip and not s.clip.path}
            log.info("Footage: %d shots, %d unique clips to fetch", len(shots), len(unique))
            with ThreadPoolExecutor(max_workers=4) as pool:
                paths = dict(zip(unique, pool.map(self._download_safe, unique.values())))
            failed = []
            for shot in shots:
                if shot.clip and not shot.clip.path:
                    path = paths.get(shot.clip.key)
                    if path:
                        shot.clip.path = path
                    else:
                        rejected.add(shot.clip.key)
                        used.add(shot.clip.key)
                        shot.clip = None
                        failed.append(shot)
            if not failed or attempt == 2:
                break
            log.info("%d clips couldn't be downloaded; picking other footage for those shots", len(failed))
            assign(failed)
        return footage_summary(shots)

    def _download_safe(self, clip: Clip) -> Path | None:
        try:
            return self._download(clip)
        except Exception as exc:
            log.warning("Download failed for %s: %s", clip.key, exc)
            return None

    def _download(self, clip: Clip) -> Path | str:
        if clip.provider == "nasa":
            return self._nasa_stream(clip)  # often long files: stream instead of downloading
        if clip.provider == "commons":
            if clip.kind == "video" and clip.size > 150 * 1024 ** 2:
                return clip.url  # a very big original: FFmpeg streams just the seconds it needs
            m = re.search(r"\.(jpe?g|png|webp|webm|ogv|ogg|mpe?g|mp4)$", clip.url.split("?")[0], re.I)
            ext = m.group(0).lower() if m else ".bin"
            dest = self.cache / "clips" / f"commons_{clip.id}_{clip.width}x{clip.height}{ext}"
        else:
            dest = self.cache / "clips" / f"{clip.provider}_{clip.id}_{clip.width}x{clip.height}.mp4"
        if dest.exists() and dest.stat().st_size > 50_000:
            os.utime(dest)  # mark as recently used for cache pruning
            return dest
        tmp = dest.with_name(dest.name + ".part")
        if clip.provider != "commons":
            self._fetch(clip.url, tmp)
        else:
            with self._commons_lock:
                if self.commons_resting():
                    raise RuntimeError("Wikimedia asked for a pause")
                try:
                    self._fetch(clip.url, tmp)
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 429:
                        after = exc.response.headers.get("Retry-After", "")
                        self._commons_rest(int(after) if after.isdigit() else 0)
                    raise
                finally:
                    time.sleep(1.0)  # gentle: about one file a second
        tmp.replace(dest)
        return dest

    def _fetch(self, url: str, dest: Path) -> None:
        with self.http.get(url, stream=True, timeout=60) as resp:
            resp.raise_for_status()
            with open(dest, "wb") as fh:
                for chunk in resp.iter_content(1 << 20):
                    fh.write(chunk)

    def prune(self, max_gb: float = 6.0) -> None:
        """Keep the clip cache under max_gb by deleting the least recently used files."""
        files = sorted((p for p in (self.cache / "clips").iterdir() if p.is_file() and not p.name.endswith(".part")),
                       key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        limit = max_gb * 1024 ** 3
        while files and total > limit:
            victim = files.pop(0)
            total -= victim.stat().st_size
            victim.unlink(missing_ok=True)


def footage_summary(shots: list[ShotRequest]) -> dict:
    """How well the footage fits the script. score = the weaker of (share of shots with a strong match)
    and (share of shots showing the main subject when the script names it). Below ~0.6 a viewer will
    notice wrong footage (e.g. a Space Shuttle captioned as a missile)."""
    total = len(shots) or 1
    good = sum(1 for s in shots if s.clip and s.quality in ("strong", "subject"))
    needed = sum(1 for s in shots if s.subject_expected)
    shown = sum(1 for s in shots if s.clip and s.shows_subject)
    score = min(good / total, shown / needed if needed else 1.0)
    return {"shots": len(shots), "good": good, "subject_needed": needed, "subject_shown": shown,
            "missing": sum(1 for s in shots if not s.clip), "score": round(score, 2)}


def subject_score(text: str, clip: Clip) -> int:
    """How many meaningful words of `text` (e.g. the title) appear in the clip's tags."""
    return len(context_vocab(text) & {_stem(w) for w in _words(clip.tags)})


def credits(clips: list[Clip]) -> list[str]:
    """One credit per creator, in order of first appearance."""
    lines: list[str] = []
    for c in clips:
        if c.provider == "anim":  # drawn by AutoTube
            continue
        if c.provider == "nasa":
            line = "NASA (public domain)"
        elif c.provider == "commons":
            line = f"{c.author or 'Unknown'} (Wikimedia Commons, {c.license or 'free licence'})"
        else:
            site = "Pexels" if c.provider == "pexels" else "Pixabay"
            line = f"{c.author or 'Unknown'} ({site})"
        if line not in lines:
            lines.append(line)
    return lines
