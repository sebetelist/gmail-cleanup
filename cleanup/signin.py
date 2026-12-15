"""Signing in to Gmail with Google or with an app password."""

import imaplib
import json
import re
import time
from base64 import urlsafe_b64decode
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .common import HERE, GmailError, UserError, save_file, server_text

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SCOPE = "https://mail.google.com/"
CLIENT_FILE = HERE / "google_client.json"


class PasswordLogin:
    """Sign-in with an app password."""

    def __init__(self, address, password):
        self.address, self.password = address.strip(), "".join(password.split())
        if "@" not in self.address or not self.password:
            raise UserError("no_password")

    def imap(self, conn):
        try:
            conn.login(self.address, self.password)
        except UnicodeEncodeError:
            raise UserError("latin_only")
        except imaplib.IMAP4.abort:
            raise  # a dropped connection, not a wrong password
        except imaplib.IMAP4.error as exc:
            raise UserError("bad_password", server_text(exc))

    def smtp(self, conn):
        conn.login(self.address, self.password)


class GoogleLogin:
    """Sign-in with Google (OAuth 2.0): the app gets a temporary key and never sees the password."""

    def __init__(self, client, answer, address):
        if GMAIL_SCOPE not in answer.get("scope", "").split():
            raise UserError("no_mail_access")
        self.client, self.lock, self.address = client, Lock(), address
        self.refresh = answer.get("refresh_token", "")
        self._remember(answer)

    def _remember(self, answer):
        self.access = answer["access_token"]
        self.expires = time.monotonic() + int(answer.get("expires_in", 3600)) - 120

    def _auth_string(self):
        with self.lock:
            if time.monotonic() > self.expires:
                self._remember(ask_google({**self.client, "grant_type": "refresh_token",
                                           "refresh_token": self.refresh}))
            return f"user={self.address}\1auth=Bearer {self.access}\1\1"

    def imap(self, conn):
        auth = self._auth_string().encode()
        try:
            # When the server sends error details, the protocol expects an empty reply.
            conn.authenticate("XOAUTH2", lambda challenge: b"" if challenge else auth)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as exc:
            if self.refresh:
                self.expires = 0  # get a new key on the next try
            raise GmailError("google_rejected", server_text(exc))

    def smtp(self, conn):
        auth = self._auth_string()
        conn.ehlo_or_helo_if_needed()
        conn.auth("XOAUTH2", lambda challenge=None: "" if challenge else auth)


def read_account(id_token):
    """Email address and account number from Google's response."""
    # It came straight from Google over HTTPS, so the signature needs no separate check.
    try:
        payload = id_token.split(".")[1]
        account = json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return account["email"], account.get("sub") or account["email"]
    except (IndexError, KeyError, ValueError):
        raise UserError("no_address")


def ask_google(fields):
    """Ask Google for an access key."""
    request = Request(GOOGLE_TOKEN_URL, urlencode(fields).encode())
    try:
        with urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except HTTPError as exc:
        try:
            details = json.load(exc)
        except ValueError:
            details = {}
        code = details.get("error", "")
        if code == "invalid_grant":
            raise UserError("google_expired")
        if code in ("invalid_client", "unauthorized_client") or "client_secret" in details.get("error_description", ""):
            raise UserError("bad_client")
        kind = GmailError if exc.code >= 500 else UserError
        raise kind("google_error", details.get("error_description") or code or exc.code)
    except URLError:
        raise GmailError("google_offline")


def load_client():
    try:
        return check_client(json.loads(CLIENT_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError, UserError):  # no file yet, or a broken one
        return None


def check_client(data):
    """Accept the whole file from Google Cloud or just a Client ID and Client secret."""
    if isinstance(data, dict):
        if "web" in data:
            raise UserError("website_client")
        data = data.get("installed", data)
    if not isinstance(data, dict):
        raise UserError("wrong_file")
    client_id = str(data.get("client_id") or "").strip()
    secret = str(data.get("client_secret") or "").strip()
    if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id, re.ASCII):
        raise UserError("bad_client_id")
    return {"client_id": client_id, **({"client_secret": secret} if secret else {})}


def store_client(data):
    """Check the key and keep it next to the app."""
    client = check_client(data)
    save_file(CLIENT_FILE, client)
    return client
