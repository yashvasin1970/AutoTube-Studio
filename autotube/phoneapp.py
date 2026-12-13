"""Builds the AutoTube phone app (an Android APK) on this PC, with the Android SDK's command-line tools and Java
(no Android Studio or Gradle needed): `autotube phone-app`.

The app is a small Java shell (autotube/phone/android) around the app's screens (autotube/phone/app/index.html).
It carries this PC's phone key (made on the first build, see phonesync.py), so keep the APK to yourself. Later
changes to the screens reach the app by themselves; rebuild only when the Java side changes. Builds are signed with
the same key every time (<data home>/phone/), so a new build installs over the old one and keeps its data."""
from __future__ import annotations

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import zipfile
from pathlib import Path

from .utils import data_home, log

APP = Path(__file__).resolve().parent / "phone"
MIN_SDK, TARGET_SDK = 26, 34
ICON_SIZES = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def sdk_dir() -> Path:
    for name in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        if os.environ.get(name) and Path(os.environ[name]).is_dir():
            return Path(os.environ[name])
    path = Path(os.environ.get("LOCALAPPDATA", "")) / "Android" / "Sdk"
    if path.is_dir():
        return path
    raise RuntimeError("The Android SDK isn't installed (set ANDROID_HOME, or install Android's command-line tools).")


def _version_key(p: Path) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", p.name.replace("android-", "")))


def tools() -> dict[str, Path]:
    sdk = sdk_dir()
    builds = sorted((p for p in (sdk / "build-tools").iterdir() if p.is_dir()), key=_version_key)
    platforms = sorted((p for p in (sdk / "platforms").iterdir() if (p / "android.jar").exists()), key=_version_key)
    if not builds or not platforms:
        raise RuntimeError("The Android SDK has no build-tools or platform (run sdkmanager to add them).")
    bt = builds[-1]
    exe = ".exe" if os.name == "nt" else ""
    out = {"aapt2": bt / f"aapt2{exe}", "zipalign": bt / f"zipalign{exe}",
           "d8_jar": bt / "lib" / "d8.jar", "apksigner_jar": bt / "lib" / "apksigner.jar",  # run with Java directly
           "android_jar": platforms[-1] / "android.jar",
           "lambda_stubs": bt / "core-lambda-stubs.jar"}  # lets javac compile lambdas against android.jar
    for tool in ("java", "javac", "keytool"):
        found = shutil.which(tool)
        if not found:
            raise RuntimeError(f"Java isn't installed ({tool} not found): install a JDK 17.")
        out[tool] = Path(found)
    return out


def _run(cmd: list, env: dict | None = None) -> None:
    cmd = [str(c) for c in cmd]
    res = subprocess.run(cmd, capture_output=True, text=True, env=env, creationflags=_NO_WINDOW)
    if res.returncode:
        what = Path(cmd[2] if cmd[1] in ("-cp", "-jar") else cmd[0]).name
        raise RuntimeError(f"{what} failed: {(res.stderr or res.stdout)[-1500:]}")


def _icons(res: Path) -> None:
    """The launcher icon: a play button inside an 'automatic' ring arrow, on a red gradient (drawn here)."""
    from PIL import Image, ImageDraw

    def foreground(px: int) -> Image.Image:
        s = 4 * px  # drawn big, then shrunk smoothly
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        c, r, w = s / 2, s * 0.235, s * 0.045  # the ring sits inside the 66/108 safe zone
        start, stop = -35.0, 205.0  # drawn clockwise; the gap at the top-left holds the arrowhead
        d.arc([c - r, c - r, c + r, c + r], start=start, end=stop, fill="white", width=int(w))
        import math
        a = math.radians(stop)  # arrowhead at the end of the arc, pointing on clockwise into the gap
        ex, ey = c + (r - w / 2) * math.cos(a), c + (r - w / 2) * math.sin(a)
        tx, ty = -math.sin(a), math.cos(a)  # clockwise tangent
        nx, ny = math.cos(a), math.sin(a)  # outward
        length, half = w * 2.6, w * 1.7
        d.polygon([(ex + tx * length, ey + ty * length), (ex - nx * half, ey - ny * half),
                   (ex + nx * half, ey + ny * half)], fill="white")
        p = r * 0.62  # the play triangle
        d.polygon([(c - p * 0.45, c - p * 0.62), (c - p * 0.45, c + p * 0.62), (c + p * 0.62, c)], fill="white")
        return img.resize((px, px), Image.LANCZOS)

    def background(px: int) -> Image.Image:
        top, bottom = (229, 83, 61), (150, 40, 30)
        img = Image.new("RGB", (px, px))
        d = ImageDraw.Draw(img)
        for y in range(px):
            f = y / max(px - 1, 1)
            d.line([(0, y), (px, y)], fill=tuple(int(a + (b - a) * f) for a, b in zip(top, bottom)))
        return img

    for name, scale in ICON_SIZES.items():
        folder = res / f"mipmap-{name}"
        folder.mkdir(parents=True, exist_ok=True)
        size = int(108 * scale)
        foreground(size).save(folder / "ic_launcher_fg.png")
        background(size).save(folder / "ic_launcher_bg.png")


def _keystore(home: Path, env: dict, keytool: Path) -> Path:
    store = home / "signing.p12"
    if not store.exists():
        _run([keytool, "-genkeypair", "-alias", "autotube", "-keyalg", "RSA", "-keysize", "2048", "-validity",
              "10000", "-dname", "CN=AutoTube phone app", "-storetype", "PKCS12", "-keystore", store,
              "-storepass:env", "AUTOTUBE_KS", "-keypass:env", "AUTOTUBE_KS"], env)
    return store


def build(cfg: dict) -> Path:
    """Build and sign the app; returns the APK (<data home>/phone/AutoTube.apk)."""
    from . import phonesync

    t = tools()
    keys = phonesync.settings(create=True)
    bundle = phonesync.ui_bundle()
    if not bundle:
        raise RuntimeError(f"The app's screens are missing ({phonesync.UI_FILE}).")
    home = data_home() / "phone"
    home.mkdir(parents=True, exist_ok=True)
    key_file = data_home() / "phone.json"
    phone = json.loads(key_file.read_text(encoding="utf-8"))
    if not phone.get("keystore"):
        phone["keystore"] = secrets.token_urlsafe(24)
    phone["builds"] = int(phone.get("builds", 0)) + 1
    key_file.write_text(json.dumps(phone, indent=1), encoding="utf-8")
    env = {**os.environ, "AUTOTUBE_KS": phone["keystore"]}  # passwords go by environment, not the command line
    store = _keystore(home, env, t["keytool"])
    code, name = phone["builds"], f"1.{phone['builds']}"

    work = home / "build"
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(APP / "android" / "res", work / "res")
    _icons(work / "res")
    assets = work / "assets"
    assets.mkdir(parents=True)
    shutil.copy(phonesync.UI_FILE, assets / "index.html")
    (assets / "ui_version.txt").write_text(bundle[0], encoding="utf-8")
    (assets / "pair.json").write_text(json.dumps({
        "key": base64.b64encode(keys["key"]).decode(), "server": phonesync.server(cfg),
        "out": keys["out"], "cmd": keys["cmd"], "ui": keys["ui"], "app": name}), encoding="utf-8")

    log.info("Phone app: compiling the screens and resources")
    _run([t["aapt2"], "compile", "--dir", work / "res", "-o", work / "res.zip"])
    _run([t["aapt2"], "link", "-o", work / "base.apk", "-I", t["android_jar"], "--manifest",
          APP / "android" / "AndroidManifest.xml", "-A", assets, "--min-sdk-version", MIN_SDK,
          "--target-sdk-version", TARGET_SDK, "--version-code", code, "--version-name", name, work / "res.zip"])
    log.info("Phone app: compiling the Java side")
    classes = work / "classes"
    classes.mkdir()
    sources = sorted((APP / "android" / "src").rglob("*.java"))
    boot = os.pathsep.join(str(p) for p in (t["android_jar"], t["lambda_stubs"]) if p.exists())
    _run([t["javac"], "-source", "8", "-target", "8", "-bootclasspath", boot, "-nowarn",
          "-Xlint:-options", "-encoding", "UTF-8", "-d", classes, *sources])
    _run([t["java"], "-cp", t["d8_jar"], "com.android.tools.r8.D8", "--release", "--min-api", MIN_SDK, "--lib", t["android_jar"], "--output", work,
          *sorted(classes.rglob("*.class"))])
    with zipfile.ZipFile(work / "base.apk", "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(work / "classes.dex", "classes.dex")
    _run([t["zipalign"], "-p", "-f", "4", work / "base.apk", work / "aligned.apk"])
    out = home / "AutoTube.apk"
    log.info("Phone app: signing")
    _run([t["java"], "-jar", t["apksigner_jar"], "sign", "--ks", store, "--ks-pass", "env:AUTOTUBE_KS", "--key-pass", "env:AUTOTUBE_KS",
          "--v4-signing-enabled", "false", "--out", out, work / "aligned.apk"], env)
    _run([t["java"], "-jar", t["apksigner_jar"], "verify", out], env)
    shutil.rmtree(work, ignore_errors=True)
    log.info("Phone app %s built: %s", name, out)
    return out
