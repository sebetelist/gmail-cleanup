"""Look for a new version on GitHub and, if the user agrees, replace the packed app with it."""
import json
import os
import re
import sys
import time
from hashlib import sha256
from pathlib import Path
from subprocess import Popen, TimeoutExpired
from threading import Lock, Thread
from urllib.request import Request, urlopen

VERSION = "1.1.0"  # the tag of a release must be the same, GitHub checks it
REPO = "https://github.com/sebetelist/gmail-cleanup"
LATEST = "https://api.github.com/repos/sebetelist/gmail-cleanup/releases/latest"
FILE = "GmailCleanup.exe"
SIZE_LIMIT = 100_000_000
START_CHECK = 5  # seconds the new version must keep running, otherwise the old one is put back
CAN_INSTALL = sys.platform == "win32" and getattr(sys, "frozen", False)  # otherwise the user gets a link

lock = Lock()
latest = None  # what GitHub said about the newest release, asked once per start
cleaning = installed = False


def download(url, limit):
    with urlopen(Request(url, headers={"User-Agent": "gmail-cleanup"}), timeout=20) as answer:
        data = answer.read(limit + 1)
    if len(data) > limit:
        raise ValueError("The answer is too big")
    return data


def numbers(version):
    found = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", str(version))
    return tuple(map(int, found.groups())) if found else ()


def ask_github():
    try:
        release = json.loads(download(LATEST, 1_000_000))
        if isinstance(release, dict) and isinstance(release.get("tag_name"), str):
            return release
    except Exception:
        pass
    # GitHub answers its API 60 times an hour for one address, and people behind one router share it.
    # The release page has no such limit, but it says nothing about the file, so only a link is offered.
    with urlopen(Request(REPO + "/releases/latest", headers={"User-Agent": "gmail-cleanup"}), timeout=20) as answer:
        return {"tag_name": answer.url.rsplit("/", 1)[-1]}


def packed_app(release):
    """The file to install, if it is fully uploaded and GitHub gave its checksum."""
    for asset in release.get("assets") or ():
        if (isinstance(asset, dict) and asset.get("name") == FILE and asset.get("state") == "uploaded"
                and str(asset.get("digest")).startswith("sha256:")):
            return asset
    return None


def check():
    """What to offer on the page: {} if there is nothing new or GitHub can't be reached."""
    global latest, cleaning
    with lock:
        if CAN_INSTALL and not cleaning:
            cleaning = True
            Thread(target=clean_up, daemon=True).start()
        try:
            latest = latest or ask_github()
        except Exception:
            return {}
        tag = latest["tag_name"]
        if installed or numbers(tag) <= numbers(VERSION):
            return {}
        return {"version": tag.lstrip("v"), "link": f"{REPO}/releases/tag/{tag}",
                "install": bool(CAN_INSTALL and packed_app(latest))}


def install():
    """Download the new app, put it in place of this one and start it. This one quits when its page is closed."""
    global installed
    with lock:
        asset = latest and packed_app(latest)
        if not CAN_INSTALL or installed or not asset or numbers(latest["tag_name"]) <= numbers(VERSION):
            raise ValueError("There is nothing to install")
        data = download(f"{REPO}/releases/download/{latest['tag_name']}/{FILE}", SIZE_LIMIT)
        if asset["digest"] != "sha256:" + sha256(data).hexdigest():
            raise ValueError("The downloaded file is damaged")
        app, (old, new) = Path(sys.executable), spare_files()
        new.write_bytes(data)
        try:
            move(app, old)  # Windows doesn't let a running program be overwritten, but it can be renamed
            try:
                move(new, app)
                # Without this variable the new app would use the unpacked files of this one.
                started = Popen([app], cwd=app.parent, env={**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})
                try:
                    started.wait(START_CHECK)
                except TimeoutExpired:
                    installed = True
                    return
                raise OSError("The new version quit at once")
            except OSError:
                move(old, app)
                raise
        finally:
            remove(new)


def spare_files():
    app = Path(sys.executable)
    return app.with_suffix(".old"), app.with_suffix(".new")


def move(source, target, tries=5):
    for attempt in range(tries):
        try:
            return os.replace(source, target)
        except PermissionError:  # an antivirus may check a new file and hold it for a moment
            if attempt == tries - 1:
                raise
            time.sleep(1)


def remove(path):
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def clean_up():
    """Remove what the last update left. The old app may still be running for a while."""
    for _ in range(60):
        with lock:
            try:
                for path in spare_files():
                    path.unlink(missing_ok=True)
                return
            except OSError:
                pass
        time.sleep(5)
