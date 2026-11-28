"""Facts from Wikipedia for the script writer, so scripts don't rest on the AI's memory alone.

Google's free AI usually can't finish its web search (it times out), so before each script the app reads the
Wikipedia articles about the topic's subjects: the infobox (the specs: speed, range, weight, first flight...) and
the start of the article. Free, no key. The notes go to the script writer with the instruction to prefer them.

Requests go through the app's shared Wikimedia queue (wikimedia.py: paced to Wikimedia's per-minute limit, one at a
time); a short "too many requests" pause is waited out (up to 20 s, twice) before using what was found so far.

Also remembers whether the AI's own web search has been working, so a video doesn't wait minutes for a search that
keeps failing: after 3 failures in a row it's skipped for 3 days, then tried again.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse

from . import wikimedia
from .utils import data_home, log

API = "https://en.wikipedia.org/w/api.php"
MAX_ARTICLES = 3
ARTICLE_CHARS = 3500   # the start of the main article; the others give their intro
INFOBOX_LINES = 30
SEARCH_FAILS_TO_PAUSE = 3
SEARCH_PAUSE_DAYS = 3
_STOP = {"why", "how", "what", "which", "who", "when", "where", "is", "are", "was", "were", "does", "do", "did", "can",
         "could", "would", "the", "a", "an", "of", "on", "in", "to", "for", "and", "or", "its", "it", "so", "be",
         "really", "ever", "most", "than", "this", "that", "your", "you", "if", "with", "at", "by", "from", "has",
         "have", "had", "will", "just", "into", "about", "over", "after", "before", "inside", "own", "build",
         "making", "make", "their", "they", "them", "these", "those", "not", "no", "very", "much", "many"}
# A name that stands out even in a Title Case title: BrahMos, IAF, Su-30MKI, S-400, Mk2, Agni-6.
_NAME = re.compile(r"[\w\-]*(?:[a-z][A-Z]|[A-Z]{2,}|[A-Za-z]-?\d|\d-?[A-Za-z])[\w\-]*")


class RateLimited(Exception):
    pass


def _get(params: dict, timeout: float = 15) -> dict:
    """One Wikipedia request through the app's shared, paced Wikimedia queue (wikimedia.py). A short pause that
    Wikimedia asks for (up to 20 s) is waited out, twice at most; then what was found so far is used."""
    for _ in range(3):
        try:
            resp = wikimedia.get(API, {**params, "format": "json", "formatversion": "2"}, timeout=timeout, wait=20)
        except wikimedia.Busy as exc:
            if exc.seconds > 20:
                break
            continue
        resp.raise_for_status()
        return resp.json()
    raise RateLimited("Wikipedia is limiting requests right now")


def _possessive(word: str) -> str:
    return re.sub(r"['’]s$", "", word)


def search_terms(topic: str, angle: str = "") -> list[str]:
    """What to look up: names that stand out ("BrahMos", "Su-30MKI", "S-400"), each with a capitalised neighbour
    when it has one ("Tejas Mk2", "INS Vikrant"), then the topic without question words."""
    out: list[str] = []

    def add(term: str) -> None:
        term = term.strip(" -,.?!:;")
        if len(term) > 1 and term.lower() not in _STOP and term.lower() not in (o.lower() for o in out):
            out.append(term)

    for text in (topic, angle):
        words = [_possessive(w) for w in re.findall(r"[\w\-'’]+", text)]
        for i, w in enumerate(words):
            if w.isdigit() or not _NAME.fullmatch(w):
                continue
            name = [w]
            before = words[i - 1] if i > 0 else ""
            if before[:1].isupper() and before.lower() not in _STOP and before.lower() not in ("india", "indian"):
                name.insert(0, before)
            add(" ".join(name))
    add(" ".join(w for w in (_possessive(x) for x in re.findall(r"[\w\-'’]+", topic)) if w.lower() not in _STOP))
    return out[:4]


def _search(term: str) -> list[dict]:
    """The top 2 articles for a search, each with its intro (one request)."""
    data = _get({"action": "query", "generator": "search", "gsrsearch": term, "gsrlimit": 2, "gsrnamespace": 0,
                 "prop": "extracts|info", "exintro": 1, "explaintext": 1, "exlimit": 2, "inprop": "url",
                 "redirects": 1})
    pages = sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 99))
    return [{"title": p["title"], "url": p.get("fullurl", ""), "intro": (p.get("extract") or "").strip()}
            for p in pages if not p.get("missing")]


# Words too common to show that an article is about the video's subject.
_COMMON = {"also", "been", "being", "both", "called", "came", "come", "during", "each", "even", "every", "first",
           "history", "known", "later", "like", "more", "only", "other", "same", "second", "since", "some", "still",
           "such", "then", "there", "time", "times", "today", "under", "until", "used", "uses", "using", "well",
           "while", "world", "year", "years", "between", "became", "become", "including", "number", "part", "new",
           "without", "against", "where", "around", "through", "because", "people", "always",
           "further", "however", "although", "following", "several", "within", "across", "among", "early", "late",
           "last", "next", "main", "major", "large", "small", "high", "long", "made", "based", "according", "began",
           "released", "january", "february", "march", "april", "june", "july", "august", "september", "october",
           "november", "december", "million", "billion", "total", "type", "series", "name", "named", "often",
           "makes", "least", "three", "four", "five", "shows", "show", "full", "create", "created", "creates",
           "center", "centre", "short", "half", "less", "great", "good", "best", "real", "true", "kind", "different",
           "find", "found", "help", "need", "keep", "take", "takes", "give", "gives", "turn", "turns", "work",
           "works", "back", "down", "away", "here", "fact", "facts", "news", "latest", "verified"}


def _stems(text: str) -> set[str]:
    """The text's telling words, cut to 5 letters so "rockets" matches "rocket" and "satellites" "satellite"."""
    words = {w.lower() for w in re.findall(r"[A-Za-z][\w\-]{3,}", text)}
    return {w[:5] for w in words - _STOP - _COMMON}


def _fits(hit: dict, term: str, context: set[str], need: int = 1) -> bool:
    """Whether an article found for a name is about this video's subject, not something else with that name:
    "PS3" (the PSLV's third stage) finds the PlayStation 3, which shares no words with a rocket failure. The
    article must share `need` telling words with the topic and its notes, apart from the name itself. A bare
    title ("Why Is BrahMos So Hard to Shoot Down?") says too little to judge by, so then anything goes."""
    others = context - _stems(term)
    return len(others) < 6 or len(_stems(hit["title"] + " " + hit["intro"][:2000]) & others) >= need


def find_articles(topic: str, angle: str = "", search=None) -> list[dict]:
    """Up to MAX_ARTICLES articles about the topic's subjects (title, url, intro): the best match per name."""
    found: list[dict] = []
    terms = search_terms(topic, angle)
    context = _stems(f"{topic} {angle}")
    # nothing found for the whole phrase ("Crows Pass Grudges Grandkids"): its main words alone ("Crows")
    words = [w for w in (_possessive(x) for x in re.findall(r"[\w\-'’]+", topic))
             if w.lower() not in _STOP and len(w) > 3 and w.lower() not in ("india", "indian")]
    singular = [w[:-1] if w.lower().endswith("s") and not w.lower().endswith("ss") and len(w) > 4 else w
                for w in words[:3]]  # "Crows" finds a weapon called CROWS; "Crow" finds the bird
    backup = [w for w in singular if w.lower() not in (t.lower() for t in terms)]
    phrase = terms[-1] if terms else ""
    stems = {w.lower()[:5] for w in words if len(w) > 3}
    for term in terms + backup:
        if found and term in backup:
            break
        try:
            hits = (search or _search)(term)
            if term in backup:  # one word is vague: only an article named after it, and about this subject
                hits = [h for h in hits if term.lower() in h["title"].lower() and _fits(h, term, context, need=2)]
            elif term == phrase:  # a whole-title search can drift ("Sumatran rhinoceros" for elephants)
                hits = [h for h in hits if any(s in h["title"].lower() for s in stems)]
            else:  # a name can belong to something else ("PS3": a rocket stage, and a games console)
                hits = [h for h in hits if _fits(h, term, context)]
        except RateLimited:
            log.info("Wikipedia is limiting requests; using the %d articles found so far.", len(found))
            break
        except Exception as exc:
            log.debug("Wikipedia search %r failed: %s", term, exc)
            continue
        for h in hits:
            if "may refer to" in h["intro"][:300].lower() or "(disambiguation)" in h["title"].lower():
                continue  # a page of meanings, not an article
            if h["title"] not in (f["title"] for f in found) and not h["title"].lower().startswith("list of"):
                found.append(h)
                break
        if len(found) >= MAX_ARTICLES:
            break
    return found


def _clean_wikitext(s: str) -> str:
    s = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", s, flags=re.S)
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"<br\s*/?>", ", ", s)
    s = re.sub(r"<[^>]+>", "", s)
    for _ in range(3):  # {{convert|2.8|km|mi}} -> "2.8 km"; list templates -> "a, b"; other templates dropped
        s = re.sub(r"\{\{(?:convert|cvt)\|([^|{}]+)\|([^|{}]+)[^{}]*\}\}", r"\1 \2", s, flags=re.I)
        s = re.sub(r"\{\{(?:nowrap|small|nobr|abbr)\|([^{}|]+)[^{}]*\}\}", r"\1", s, flags=re.I)
        s = re.sub(r"\{\{(?:start date|start date and age|end date)\|(\d{4})\|?(\d{0,2})\|?(\d{0,2})[^{}]*\}\}",
                   lambda m: "-".join(x for x in m.groups() if x), s, flags=re.I)
        s = re.sub(r"\{\{(?:plainlist|ubl|unbulleted list|flatlist|hlist)\|?([^{}]*)\}\}",
                   lambda m: ", ".join(x.strip(" *") for x in re.split(r"\||\n", m.group(1)) if x.strip(" *")),
                   s, flags=re.I)
        s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"\[https?://\S+\s([^\]]+)\]", r"\1", s)
    s = s.replace("'''", "").replace("''", "").replace("&nbsp;", " ")
    return " ".join(s.split()).strip(" ,;*")


_SKIP_KEYS = {"image", "image_size", "caption", "alt", "logo", "website", "url", "map", "coordinates", "imagesize",
              "image_caption", "sign", "module", "embed", "footnotes", "notes", "ref", "refs", "upright"}


def infobox(wikitext: str) -> list[str]:
    """The infobox's facts as "key: value" lines (the specs most scripts need)."""
    start = re.search(r"\{\{\s*Infobox", wikitext, re.I)
    if not start:
        return []
    depth, i = 0, start.start()
    while i < len(wikitext) - 1:
        pair = wikitext[i:i + 2]
        if pair == "{{":
            depth, i = depth + 1, i + 2
        elif pair == "}}":
            depth, i = depth - 1, i + 2
            if depth == 0:
                break
        else:
            i += 1
    body = wikitext[start.start():i]
    lines = []
    for m in re.finditer(r"\n\s*\|\s*([\w ]+?)[ \t]*=[ \t]*(.*?)(?=\n\s*\||\n\}\}|\Z)", body, re.S):
        key = m.group(1).strip().lower()
        if key in _SKIP_KEYS or key.startswith(("image", "caption", "alt")):
            continue
        val = _clean_wikitext(m.group(2))
        if val and len(val) < 300:
            lines.append(f"{key.replace('_', ' ')}: {val}")
    return lines[:INFOBOX_LINES]


def article(found: dict, full_text: bool = False) -> dict:
    """One article's infobox facts and its intro (with full_text, the start of the whole article)."""
    text = found.get("intro", "")
    if full_text:
        try:
            data = _get({"action": "query", "prop": "extracts", "explaintext": 1, "exsectionformat": "plain",
                         "titles": found["title"], "redirects": 1})
            pages = data.get("query", {}).get("pages", [])
            text = (pages[0].get("extract") if pages else "") or text
        except RateLimited:
            pass
    try:
        wt = _get({"action": "parse", "page": found["title"], "prop": "wikitext", "section": 0, "redirects": 1})
        box = infobox(wt.get("parse", {}).get("wikitext", ""))
    except Exception as exc:
        log.debug("Wikipedia infobox of %r: %s", found["title"], exc)
        box = []
    text = re.sub(r"\n{2,}", "\n", text or "").strip()
    if len(text) > ARTICLE_CHARS:
        cut = text.rfind(". ", 0, ARTICLE_CHARS)
        text = text[: cut + 1 if cut > ARTICLE_CHARS // 2 else ARTICLE_CHARS] + " ..."
    url = found.get("url") or "https://en.wikipedia.org/wiki/" + urllib.parse.quote(found["title"].replace(" ", "_"))
    return {"title": found["title"], "url": url, "infobox": box, "text": text}


def wikipedia_notes(topic: str, angle: str = "", search=None, fetch=None) -> tuple[str, list[dict]]:
    """Research notes from Wikipedia for this topic, and the articles as sources. ("", []) when nothing fits."""
    found = find_articles(topic, angle, search)
    parts, sources = [], []
    for i, f in enumerate(found):
        try:
            a = (fetch or article)(f, full_text=i == 0)  # the main subject gets more of its article
        except Exception as exc:
            log.info("Couldn't read the Wikipedia article %r: %s", f["title"], exc)
            a = {"title": f["title"], "url": f.get("url", ""), "infobox": [], "text": f.get("intro", "")}
        if not (a["text"] or a["infobox"]):
            continue
        block = [f"## {a['title']} ({a['url']})"]
        if a["infobox"]:
            block.append("Key facts: " + "; ".join(a["infobox"]))
        if a["text"]:
            block.append(a["text"])
        parts.append("\n".join(block))
        sources.append({"title": f"Wikipedia: {a['title']}", "url": a["url"]})
    if not parts:
        return "", []
    head = (f"Facts from Wikipedia, read {dt.date.today().isoformat()}. Prefer these facts and numbers over memory; "
            "where they don't cover something, only state what you are sure of. Some articles may be about a "
            "different subject than the video: use only what fits. Wikipedia can lag the news by days, so for a "
            "story from the last week say only what the topic and angle above state.")
    return head + "\n\n" + "\n\n".join(parts), sources


# ------------------------------------------------------------------ is the AI's own web search worth waiting for?


def _state_path():
    return data_home() / "research_state.json"


def _state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def web_search_worth_trying(now: dt.datetime | None = None) -> bool:
    until = _state().get("paused_until")
    return not until or (now or dt.datetime.now()) >= dt.datetime.fromisoformat(until)


def web_search_result(ok: bool, now: dt.datetime | None = None) -> None:
    st = _state()
    if ok:
        st = {"fails": 0}
    else:
        st["fails"] = int(st.get("fails", 0)) + 1
        if st["fails"] >= SEARCH_FAILS_TO_PAUSE:
            st["paused_until"] = ((now or dt.datetime.now()) + dt.timedelta(days=SEARCH_PAUSE_DAYS)).isoformat()
            st["fails"] = SEARCH_FAILS_TO_PAUSE - 1  # after the pause, one more failure pauses it again
            log.info("The AI's web search failed %d times in a row; skipping it for %d days (Wikipedia is used).",
                     SEARCH_FAILS_TO_PAUSE, SEARCH_PAUSE_DAYS)
    _state_path().write_text(json.dumps(st), encoding="utf-8")
