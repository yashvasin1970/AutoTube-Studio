"""Stock footage search and download (NASA, Wikimedia Commons, Pixabay, Pexels) with a local cache.

Wikimedia Commons adds real footage and photos of the exact subject (Tejas, BrahMos, INS Vikrant, PSLV...), which
the stock sites don't have: most of it is the Indian government's own media under its open licence (GODL-India).
Photos become moving shots in render.py (a slow camera move; a blurred backdrop in vertical videos).

For each machine the script names ("[shows: Pinaka multi-barrel rocket launcher]") the app first gathers the photos
and videos filed under its Wikipedia article and its Commons category (subject_pool): a handful of cheap lookups that
return pictures of exactly that machine, where a word search per shot returned look-alikes and used up Wikimedia's
per-minute limit (wikimedia.py)."""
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

from . import wikimedia
from .utils import data_home, log, media_duration, media_size

KEY_ENV = {"pexels": "PEXELS_API_KEY", "pixabay": "PIXABAY_API_KEY"}
NO_KEY_PROVIDERS = {"nasa", "commons"}  # NASA's library and Wikimedia Commons need no key
IMAGE_SECONDS = 3600.0  # a photo can fill a shot of any length
SHARP_CROP_SIDE = 1440  # pixels a clip needs on its short side when it's cropped the other way round
COMMONS_MAX_BYTES = 150 * 1024 ** 2  # bigger Commons videos are left out (streaming them breaks when Wikimedia throttles)
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
POOL_ENOUGH = 8         # a named machine with at least this many pictures of its own skips the word search on Commons
POOL_THIN = 15          # fewer pictures than this in its Commons category: also look one level into its subcategories
# Pixabay tags fireworks "rocket" and "launch": they kept turning up in missile and rocket videos (24 Nov 2026).
DECOY_TAGS = {"firework", "fireworks", "pyrotechnic", "pyrotechnics", "sparkler", "sparklers", "new year", "diwali"}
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
                          r"illustration|icon|models?|maquette|mock-?ups?|replica|toy|contract|signing|minister|visits?|meeting|ceremony|inaugurat\w*|"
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
    exact: str = ""                         # the exact machine the line is about ("HAL Tejas Mk1A"): searched first


def exact_tokens(name: str) -> list[str]:
    """The parts of an exact name a clip must mention: its model numbers ("mk1a", "30mki", "225") and its
    longest word ("tejas", "brahmos"). Maker prefixes like HAL or INS may be missing from a photo's title."""
    words = re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z])[\s\-](?=\d)", "", name.lower()))  # "mk 1a" -> "mk1a"
    numbered = [w for w in words if any(ch.isdigit() for ch in w)]
    plain = sorted((w for w in words if w.isalpha() and len(w) >= 4), key=len, reverse=True)[:1]
    return numbered + plain


def shows_exact(name: str, clip: "Clip") -> bool:
    squashed = re.sub(r"[^a-z0-9]", "", clip.tags.lower())
    need = exact_tokens(name)
    return bool(need) and all(t in squashed for t in need)


RECENT_DAYS = 14  # a clip shown in a video isn't picked again for this many days (regular viewers notice repeats)


def _used_file() -> Path:
    return data_home() / "footage_used.json"


def recently_used(days: int = RECENT_DAYS) -> set[str]:
    """Clip keys used in videos of the last `days` days."""
    try:
        data = json.loads(_used_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    cutoff = time.time() - days * 86400
    return {k for k, t in data.items() if t >= cutoff}


def remember_used(keys: set[str] | list[str]) -> None:
    """Note the clips a finished video used (older than 30 days are forgotten)."""
    try:
        data = json.loads(_used_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    now = time.time()
    data = {k: t for k, t in data.items() if t >= now - 30 * 86400}
    for k in keys:
        if k and not k.startswith("anim:"):
            data[k] = now
    _used_file().write_text(json.dumps(data), encoding="utf-8")


class StockFootage:
    def __init__(self, cfg: dict, providers: list[str] | None = None):
        """`providers`: this topic area's own list (a pillar's `providers`), else visuals.providers."""
        wikimedia.configure(cfg)
        wanted = providers or cfg["visuals"].get("providers") or []
        self.providers = [p for p in wanted
                          if p in NO_KEY_PROVIDERS or os.environ.get(KEY_ENV.get(p, ""), "").strip()]
        self.cache = data_home() / "cache"
        (self.cache / "clips").mkdir(parents=True, exist_ok=True)
        (self.cache / "search").mkdir(parents=True, exist_ok=True)
        self.http = requests.Session()
        # Wikimedia gives apps whose User-Agent names a contact 20x the requests of anonymous ones
        self.http.headers["User-Agent"] = wikimedia.user_agent()
        self._commons_lock = threading.Lock()  # Wikimedia throttles parallel downloads: one at a time

    @property
    def enabled(self) -> bool:
        return bool(self.providers)

    # -- search -----------------------------------------------------------

    def search(self, query: str, orientation: str, min_side: int, commons: bool = True) -> list[Clip]:
        """Every source's results for a query, best first. `commons=False` skips the word search on Commons (used
        when the named machine's own pictures were already found)."""
        clips: list[Clip] = []
        for provider in self.providers:  # ask every source; ranking below picks the best
            if provider == "commons" and (not commons or self.commons_resting()):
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

    @staticmethod
    def commons_resting() -> bool:
        """True while Wikimedia has asked the app to slow down its requests: Commons isn't searched until then."""
        return wikimedia.resting("api") > 0

    @staticmethod
    def commons_files_resting() -> bool:
        """True while Wikimedia has asked the app to slow down its picture downloads."""
        return wikimedia.resting("files") > 0

    def _api(self, url: str, params: dict, wait: float = 0.0) -> dict:
        resp = wikimedia.get(url, {"format": "json", **params}, session=self.http, wait=wait)
        resp.raise_for_status()
        return resp.json()

    def _commons(self, query: str, orientation: str, min_side: int) -> list[Clip]:
        """Wikimedia Commons word search: real videos and photos of named machines, ships, rockets and places."""
        videos, photos = self._commons_query(query, "video"), self._commons_query(query, "bitmap")
        return self._commons_clips(videos, photos)

    def _commons_query(self, query: str, kind: str) -> list[dict]:
        data = self._api(COMMONS_API, {
            "action": "query", "generator": "search", "gsrsearch": f"{query} filetype:{kind}",
            "gsrnamespace": 6, "gsrlimit": 20, **self._FILE_INFO})
        pages = (data.get("query") or {}).get("pages", {}).values()
        return sorted(pages, key=lambda p: p.get("index", 0))

    _FILE_INFO = {"prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1920,
                  "iiextmetadatafilter": "LicenseShortName|Artist|Categories|ImageDescription"}

    # -- the named machine's own pictures ---------------------------------

    def subject_pool(self, name: str) -> list[Clip]:
        """Photos and videos of one named machine ("INS Visakhapatnam", "Pinaka multi-barrel rocket launcher"): the
        ones used in its English Wikipedia article and the ones filed in its Commons category (plus, for a thin
        category, one level of its subcategories). Free licences only, the same filters as the word search. About
        4-7 requests, remembered for a week; empty when Wikipedia has no article for the name."""
        name = " ".join(str(name or "").split())
        if not name or "commons" not in self.providers:
            return []
        cache_file = self.cache / "search" / (hashlib.sha1(f"pool1|{name.lower()}".encode()).hexdigest() + ".json")
        if cache_file.exists() and time.time() - cache_file.stat().st_mtime < SEARCH_TTL:
            try:
                return [Clip(**c) for c in json.loads(cache_file.read_text(encoding="utf-8"))]
            except Exception:
                pass
        try:
            title, qid = self._wiki_article(name)
            if not title:
                clips: list[Clip] = []
            else:
                category = self._commons_category(qid) if qid else ""
                pages: dict[str, dict] = {}
                for p in self._article_files(title) + (self._category_files(category) if category else []):
                    pages.setdefault(p.get("title", ""), p)
                videos = [p for p in pages.values() if self._mime(p).startswith(("video/", "application/ogg"))]
                photos = [p for p in pages.values() if self._mime(p).startswith("image/")]
                extra = ", ".join(dict.fromkeys(x for x in (name, title, category) if x))  # no repeats
                clips = self._commons_clips(videos, photos, extra)
                log.info("Pictures of %s: %d from its Wikipedia article%s", name, len(clips),
                         f" and Commons category \"{category}\"" if category else "")
        except (wikimedia.Busy, requests.RequestException, ValueError, KeyError) as exc:
            log.info("Couldn't look up the pictures of %s right now (%s)", name, str(exc)[:80])
            return []  # not cached: tried again next time
        cache_file.write_text(json.dumps([{k: v for k, v in c.__dict__.items() if k != "path"} for c in clips]),
                              encoding="utf-8")
        return clips

    @staticmethod
    def _mime(page: dict) -> str:
        return str(((page.get("imageinfo") or [{}])[0]).get("mime", ""))

    @staticmethod
    def _title_tries(name: str) -> list[str]:
        """The name and its shorter starts, each as written and in Wikipedia's sentence case ("Pinaka Multi-Barrel
        Rocket Launcher" -> "Pinaka multi-barrel rocket launcher"); model codes and acronyms keep their capitals."""
        words = name.split()
        tries: list[str] = []
        for n in range(len(words), 0, -1):
            part = words[:n]
            lower = part[:1] + [w if any(ch.isdigit() for ch in w) or (w.isupper() and len(w) > 1) else w.lower()
                                for w in part[1:]]
            for t in (" ".join(part), " ".join(lower)):
                if t not in tries:
                    tries.append(t)
        return tries[:50]

    def _wiki_article(self, name: str) -> tuple[str, str]:
        """(article title, Wikidata id) for a name: an exact title or redirect first (cheap), then one search."""
        tries = self._title_tries(name)
        data = self._api(WIKI_API, {"action": "query", "redirects": 1, "titles": "|".join(tries),
                                    "prop": "pageprops", "ppprop": "wikibase_item|disambiguation"}, wait=40)
        q = data.get("query") or {}
        moved = {n["from"]: n["to"] for n in q.get("normalized", []) + q.get("redirects", [])}
        pages = {p["title"]: p for p in (q.get("pages") or {}).values() if "missing" not in p and "invalid" not in p}

        def final(t: str) -> str:
            for _ in range(3):
                t = moved.get(t, t)
            return t

        def usable(p: dict | None) -> bool:
            return bool(p) and "disambiguation" not in (p.get("pageprops") or {})

        def answer(p: dict) -> tuple[str, str]:
            return p["title"], (p.get("pageprops") or {}).get("wikibase_item", "")

        n_words = len(name.split())
        for t in [t for t in tries if len(t.split()) == n_words]:  # the full name, as written or in sentence case
            if usable(pages.get(final(t))):
                return answer(pages[final(t)])
        data = self._api(WIKI_API, {"action": "query", "generator": "search", "gsrsearch": name, "gsrlimit": 3,
                                    "gsrnamespace": 0, "prop": "pageprops", "ppprop": "wikibase_item|disambiguation"},
                         wait=40)
        found = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 9))
        for p in found:
            if usable(p) and self._names_it(name, p.get("title", "")):
                return answer(p)
        for t in [t for t in tries if 1 < len(t.split()) < n_words]:  # a shorter start of two words or more
            p = pages.get(final(t))
            if usable(p) and self._names_it(name, p["title"]):
                return answer(p)
        return "", ""

    @staticmethod
    def _names_it(name: str, title: str) -> bool:
        """An article title that is about this name: it has the name's model number and its longest word, and its
        first word too when that is a real name ("Pinaka", "Sukhoi"; not a 3-letter prefix like "INS" or "HAL")."""
        squashed = re.sub(r"[^a-z0-9]", "", title.lower())
        need = exact_tokens(name)
        first = re.sub(r"[^a-z0-9]", "", (name.split() or [""])[0].lower())
        if len(first) >= 4:
            need = need + [first]
        return bool(need) and all(t in squashed for t in need)

    def _commons_category(self, qid: str) -> str:
        """The article's Commons category (Wikidata property P373), e.g. "INS Visakhapatnam (D66)"."""
        data = self._api(WIKIDATA_API, {"action": "wbgetentities", "ids": qid, "props": "claims"}, wait=40)
        claims = ((data.get("entities") or {}).get(qid) or {}).get("claims") or {}
        for c in claims.get("P373") or []:
            value = ((c.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    def _article_files(self, title: str) -> list[dict]:
        """The pictures an English Wikipedia article uses, read from Commons (local non-free files aren't there)."""
        data = self._api(WIKI_API, {"action": "query", "prop": "images", "titles": title, "imlimit": 50}, wait=40)
        names = [i["title"] for p in (data.get("query") or {}).get("pages", {}).values() for i in p.get("images", [])
                 if re.search(r"\.(jpe?g|png|webp|webm|ogv)$", i.get("title", ""), re.I)]
        if not names:
            return []
        data = self._api(COMMONS_API, {"action": "query", "titles": "|".join(names[:50]), **self._FILE_INFO}, wait=40)
        return [p for p in (data.get("query") or {}).get("pages", {}).values() if "missing" not in p]

    def _category_files(self, category: str) -> list[dict]:
        def files_in(cat: str, limit: int) -> list[dict]:
            data = self._api(COMMONS_API, {"action": "query", "generator": "categorymembers",
                                           "gcmtitle": f"Category:{cat}", "gcmtype": "file", "gcmlimit": limit,
                                           **self._FILE_INFO}, wait=40)
            return list((data.get("query") or {}).get("pages", {}).values())

        pages = files_in(category, 60)
        if len(pages) < POOL_THIN:
            data = self._api(COMMONS_API, {"action": "query", "list": "categorymembers", "cmtitle": f"Category:{category}",
                                           "cmtype": "subcat", "cmlimit": 10}, wait=40)
            subs = [m["title"].removeprefix("Category:")
                    for m in (data.get("query") or {}).get("categorymembers", [])]
            for sub in [c for c in subs if not COMMONS_SKIP.search(c)][:2]:
                pages += files_in(sub, 30)
        return pages

    @staticmethod
    def _meta_text(meta: dict, key: str, limit: int) -> str:
        raw = str((meta.get(key) or {}).get("value", ""))
        return " ".join(re.sub(r"<[^>]+>", " ", raw).split())[:limit]

    def _commons_clips(self, videos: list[dict], photos: list[dict], extra: str = "") -> list[Clip]:
        """Usable files as clips. `extra`: words added to every clip's tags (the machine a pool was gathered for)."""
        text = self._meta_text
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
                tags = ", ".join(x for x in [extra, title, text(meta, "Categories", 200).replace("|", ", "),
                                             text(meta, "ImageDescription", 200)] if x)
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
        # Clips earlier videos showed in the last 2 weeks: skipped, so regular viewers don't see repeats (used
        # only as a last resort before generic footage)
        recent = recently_used() - set(exclude or ())
        used: set[str] = set(exclude or ()) | rejected | recent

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

        used_urls: set[str] = set()  # the same file can come back under two keys (article list vs word search)

        def fresh(query: str) -> list[Clip]:
            q = query.strip().lower()
            if not q:
                return []
            if q not in results:  # searches are lazy and cached, so re-checking is free
                results[q] = self.search(q, orientation, min_side)
            resting = self.commons_files_resting()
            return [c for c in results[q] if c.key not in used and c.url not in used_urls
                    and not (resting and c.provider == "commons")]

        def exact_results(name: str) -> None:
            """A named machine's own pictures (its article and Commons category) first, then the word searches;
            with enough of its own, Commons isn't word-searched for it at all (saves Wikimedia requests)."""
            q = name.strip().lower()
            if q and q not in results:
                pool = self.subject_pool(name)
                seen = {c.key for c in pool}
                found = (self.search(q, orientation, min_side, commons=False) if len(pool) >= POOL_ENOUGH
                         else self.search(q, orientation, min_side))
                results[q] = pool + [c for c in found if c.key not in seen]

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
                       and c.key not in recent and c.kind != "image" and use_count.get(c.key, 0) < 3
                       and c.duration >= 4 * seconds and strong(query, c)]
            return rng.choice(options) if options else None

        def exact_pick(name: str, seconds: float) -> Clip | None:
            """The exact machine ("HAL Tejas Mk1A") from Wikimedia Commons or NASA, whose titles name it precisely;
            a clip only counts if it names the model ("Tejas" and "Mk1A"), not just any jet."""
            exact_results(name)
            options = [c for c in fresh(name) if c.provider in ("commons", "nasa") and shows_exact(name, c)]
            options = [c for c in options if c.kind != "image" and c.duration >= seconds] or options
            return rng.choice(best(name, options)[:3]) if options else None

        def exact_recent_pick(name: str) -> Clip | None:
            """A real picture of the named machine that an earlier video showed in the last 2 weeks: better than a
            weak or look-alike match (a channel that covers BrahMos often runs out of fresh BrahMos pictures)."""
            exact_results(name)
            options = [c for c in results.get(name.strip().lower(), []) if c.key in recent and c.key not in rejected
                       and c.url not in used_urls and use_count.get(c.key, 0) == 0 and shows_exact(name, c)
                       and not (c.provider == "commons" and self.commons_files_resting())]
            return rng.choice(options[:4]) if options else None

        def recent_pick(queries: list[str]) -> Clip | None:
            """Last resort before generic footage: a strong match that an earlier video showed recently."""
            for query in queries:
                q = query.strip().lower()
                fresh(query)  # make sure it was searched
                options = [c for c in results.get(q, []) if c.key in recent and c.key not in rejected
                           and use_count.get(c.key, 0) == 0 and strong(query, c)]
                if options:
                    return options[0]
            return None

        def assign(todo: list[ShotRequest]) -> None:
            """Pick a clip for each of these shots (they keep None if nothing fits)."""
            for shot in todo:
                primary, alternatives = shot.queries[0], shot.queries[1:]
                quality = "strong"
                # 0) the exact machine the line is about, when the script named one
                pick = exact_pick(shot.exact, shot.seconds) if shot.exact else None
                # 1) this shot's own search (shots of a scene take turns between its searches)
                if not pick:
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
                # 3b) the named machine itself, from a picture an earlier video showed recently
                if not pick and shot.exact:
                    pick, quality = exact_recent_pick(shot.exact), "strong"
                # 4) weaker match on the shot's own queries, but still on-theme
                if not pick:
                    quality = "weak"
                    for query in shot.queries:
                        options = [c for c in fresh(query)[:8] if on_theme(query, c)]
                        options = [c for c in options if c.duration >= shot.seconds] or options
                        if options:
                            pick = rng.choice(best(query, options)[:4])
                            break
                # 5) a strong match an earlier video used recently beats generic footage
                if not pick:
                    pick, quality = recent_pick(shot.queries), "strong"
                # 6) generic pillar footage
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
                    used_urls.add(pick.url)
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
                if self.commons_files_resting():
                    raise RuntimeError("Wikimedia asked for a pause in picture downloads")
                try:
                    self._fetch(clip.url, tmp)
                    wikimedia.file_ok()
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 429:
                        wikimedia.pause("files", exc.response.headers.get("Retry-After"))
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
