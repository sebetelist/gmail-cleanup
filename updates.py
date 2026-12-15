"""Look for a new version of the app on GitHub."""
import json
import re
from threading import Lock
from urllib.request import Request, urlopen

VERSION = "1.1.0"  # the tag of a release must be the same
REPO = "https://github.com/sebetelist/gmail-cleanup"
LATEST = "https://api.github.com/repos/sebetelist/gmail-cleanup/releases/latest"

lock = Lock()
latest = None  # what GitHub said about the newest release, asked once per start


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
    # The release page has no such limit.
    with urlopen(Request(REPO + "/releases/latest", headers={"User-Agent": "gmail-cleanup"}), timeout=20) as answer:
        return {"tag_name": answer.url.rsplit("/", 1)[-1]}


def check():
    """What to offer on the page: {} if there is nothing new or GitHub can't be reached."""
    global latest
    with lock:
        try:
            latest = latest or ask_github()
        except Exception:
            return {}
        tag = latest["tag_name"]
        if numbers(tag) <= numbers(VERSION):
            return {}
        return {"version": tag.lstrip("v"), "link": f"{REPO}/releases/tag/{tag}"}
