"""AutoTube updates itself from GitHub, between videos.

Every few hours (updates.check_hours) the autopilot asks GitHub for the newest version of AutoTube. When there is
one, and no video is being made, it:
  1. downloads it and checks that it loads on this PC, in a separate Python (installing a new package first if
     it needs one); a version that doesn't load is skipped, and tried again only once a newer one comes out;
  2. copies the new files over this folder, the same files Update AutoTube.bat copies, never config.yaml, .env,
     the YouTube sign-in, music or videos;
  3. leaves the rest to updates.py: the running autopilot and AutoTube Studio see the new code and restart to load
     it, between videos.
It never overwrites a change made on this PC: if a file AutoTube installed was edited here since, the update is
skipped and the log says which file (Update AutoTube.bat still replaces it). A folder that is a git clone is left
to git. Turn it off with `updates: from_github: false` in config.yaml."""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import zipfile
from pathlib import Path

from .utils import ROOT, data_home, log

MANIFEST = ".github_version.json"  # in the app folder (shared by the computers): the version installed, and its files
KEEP = {"config.yaml", ".env", MANIFEST}  # never written by an update
KEEP_DIRS = ("assets/music/",)  # licensed tracks you add yourself
TIMEOUT = 60


def settings(cfg: dict) -> dict:
    out = {"from_github": True, "check_hours": 6, "repo": "yashvasin1970/AutoTube-Studio", "branch": "main"}
    out.update(cfg.get("updates") or {})
    return out


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def _state_path() -> Path:
    return data_home() / "github_update.json"  # this PC's own: when it last asked, and versions that didn't load


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _get(url: str, accept: str | None = None) -> bytes:
    import requests

    headers = {"User-Agent": "AutoTube-updater"}
    if accept:
        headers["Accept"] = accept
    res = requests.get(url, headers=headers, timeout=TIMEOUT)
    res.raise_for_status()
    return res.content


def latest_version(cfg: dict) -> str:
    """The newest commit on GitHub (its full id)."""
    s = settings(cfg)
    sha = _get(f"https://api.github.com/repos/{s['repo']}/commits/{s['branch']}",
               accept="application/vnd.github.sha").decode().strip()
    if len(sha) != 40:
        raise ValueError(f"GitHub answered something unexpected: {sha[:60]!r}")
    return sha


def download(cfg: dict, sha: str) -> dict[str, bytes]:
    """That version's files: path in the app folder -> contents."""
    s = settings(cfg)
    data = _get(f"https://codeload.github.com/{s['repo']}/zip/{sha}")
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            parts = info.filename.split("/", 1)  # "AutoTube-Studio-<sha>/autotube/x.py"
            if len(parts) < 2 or not parts[1]:
                continue
            rel = parts[1]
            if ".." in rel.split("/") or rel.startswith("/"):
                continue
            files[rel] = z.read(info)
    if "main.py" not in files or not any(p.startswith("autotube/") for p in files):
        raise ValueError("the download doesn't look like AutoTube")
    return files


def managed(rel: str) -> bool:
    """Is this a file an update writes? (Not your settings, sign-in, music or videos.)"""
    return rel not in KEEP and not any(rel.startswith(d) and not rel.endswith(".gitkeep") for d in KEEP_DIRS)


def local_edits(root: Path, manifest: dict) -> list[str]:
    """Files AutoTube installed that were changed on this PC since (so an update would lose the change)."""
    changed = []
    for rel, digest in (manifest.get("files") or {}).items():
        path = root / rel
        if path.is_file():
            try:
                if _sha1(path.read_bytes()) != digest:
                    changed.append(rel)
            except OSError:
                pass
    return sorted(changed)


def _loads(files: dict[str, bytes], root: Path) -> tuple[bool, str]:
    """Does the new version load on this PC? Checked in a copy, with the packages it asks for."""
    from . import updates

    stage = data_home() / "update_check"
    shutil.rmtree(stage, ignore_errors=True)
    for rel, data in files.items():
        if rel.endswith(".py") or rel in ("requirements.txt", "config.yaml") or rel.startswith("autotube/"):
            path = stage / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
    try:
        ok, why = updates.loads_ok(stage)
        if not ok and "No module named" in why and updates.self_heal_on():
            from . import selfheal

            log.info("The new version of AutoTube needs a package this PC doesn't have (%s); installing it", why)
            if selfheal.install_requirements(stage, force=True):
                ok, why = updates.loads_ok(stage)
        return ok, why
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def install(files: dict[str, bytes], root: Path, old: dict) -> int:
    """Write the new files (only those that changed) and take out ones the new version dropped. Returns how many
    files changed."""
    changed = 0
    for rel, data in files.items():
        if not managed(rel):
            continue
        path = root / rel
        try:
            if path.is_file() and path.read_bytes() == data:
                continue
        except OSError:
            pass
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".autotube-new")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        changed += 1
    for rel, digest in (old.get("files") or {}).items():  # dropped upstream, and not edited here: remove it
        path = root / rel
        if rel not in files and managed(rel) and path.is_file():
            try:
                if _sha1(path.read_bytes()) == digest:
                    path.unlink()
                    changed += 1
            except OSError:
                pass
    return changed


def check(cfg: dict, root: Path | None = None, force: bool = False, now: dt.datetime | None = None) -> str:
    """Look for a new version on GitHub and install it. Call between videos only. Returns what happened, in a few
    words: "off", "not yet", "up to date", "installed <id>", "skipped: ..." or "failed: ...". Never raises."""
    if root is None and os.environ.get("PYTEST_CURRENT_TEST"):
        return "off: tests"  # a test run never updates the real app folder
    root = root or ROOT
    s = settings(cfg)
    if not s["from_github"]:
        return "off"
    if (root / ".git").exists():
        return "off: this folder is a git clone"
    now = now or dt.datetime.now()
    state = _read_json(_state_path())
    last = state.get("last_check")
    if not force and last:
        try:
            if now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=float(s["check_hours"])):
                return "not yet"
        except ValueError:
            pass
    state["last_check"] = now.isoformat(timespec="seconds")
    try:
        _write_json(_state_path(), state)
    except OSError:
        pass
    try:
        sha = latest_version(cfg)
    except Exception as exc:  # noqa: BLE001 - offline, GitHub busy: try again next time
        log.info("Couldn't ask GitHub for a new version of AutoTube: %s", exc)
        return f"failed: {exc}"
    manifest = _read_json(root / MANIFEST)
    if manifest.get("sha") == sha:
        return "up to date"
    if sha in (state.get("bad") or []):
        return "skipped: this version doesn't load on this PC"
    edits = local_edits(root, manifest)
    if edits:
        shown = ", ".join(edits[:5]) + (" ..." if len(edits) > 5 else "")
        log.warning("A new version of AutoTube is on GitHub, but %d file(s) were changed on this PC (%s); not "
                    "updating, so those changes aren't lost. Update AutoTube.bat replaces them.", len(edits), shown)
        return f"skipped: changed on this PC: {shown}"
    try:
        files = download(cfg, sha)
    except Exception as exc:  # noqa: BLE001
        log.info("Couldn't download the new version of AutoTube: %s", exc)
        return f"failed: {exc}"
    if manifest.get("sha") is None and all(
            not managed(rel) or ((root / rel).is_file() and (root / rel).read_bytes() == data)
            for rel, data in files.items()):
        changed = 0  # first look: this folder already is that version (e.g. Update AutoTube.bat just ran)
    else:
        ok, why = _loads(files, root)
        if not ok:
            state.setdefault("bad", []).append(sha)
            state["bad"] = state["bad"][-5:]
            _write_json(_state_path(), state)
            log.warning("A new version of AutoTube is on GitHub, but it doesn't load on this PC (%s); keeping "
                        "this one", why)
            return f"skipped: doesn't load ({why})"
        try:
            changed = install(files, root, manifest)
        except OSError as exc:
            log.warning("Couldn't finish copying the new version of AutoTube: %s; trying again next time", exc)
            return f"failed: {exc}"
    _write_json(root / MANIFEST, {
        "sha": sha, "installed": now.isoformat(timespec="seconds"),
        "files": {rel: _sha1(data) for rel, data in files.items() if managed(rel)},
    })
    if changed:
        log.info("Installed the newest version of AutoTube from GitHub (%s, %d files changed); it loads "
                 "between videos", sha[:7], changed)
    return f"installed {sha[:7]}" if changed else "up to date"
