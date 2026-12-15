"""Pieces that every part of the app uses: texts in the chosen language, errors and the log."""

import imaplib
import json
import sys
from datetime import datetime
from pathlib import Path
from socket import gaierror
from ssl import SSLError

from .texts import TEXTS

# Settings are kept next to the .exe, or next to gmail_cleaner.pyw, which is one folder up from here.
HERE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]

language = "en"  # interface language, one of TEXTS


def tr(key, *details):
    """Text in the chosen language. Details replace {}."""
    return TEXTS[language]["app"][key].format(*details)


class UserError(Exception):
    """An error to show to the user, named by its key in TEXTS. Its language is chosen when it is shown."""

    def __init__(self, key, *details):
        super().__init__(key, *details)
        self.key, self.details = key, details

    def __str__(self):
        return tr(self.key, *self.details)


class GmailError(UserError):
    """A Google failure that often goes away when the request is repeated."""


TEMPORARY = (GmailError, imaplib.IMAP4.abort, OSError)  # abort: Gmail dropped the connection


def server_text(value):
    if isinstance(value, Exception) and value.args:
        value = value.args[0]
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


def log(text):
    """Print to the program window, to see later what went wrong."""
    print(f"{datetime.now():%H:%M:%S} {text}", file=sys.stderr, flush=True)


def save_file(path, data):
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log(f"{path.name}: {exc}")  # no harm: it is forgotten on exit


def explain(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, (gaierror, TimeoutError, ConnectionError, SSLError, imaplib.IMAP4.abort)):
        return tr("gmail_offline")
    return tr("unknown_error", f"{type(exc).__name__}: {exc}")
