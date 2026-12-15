"""Gmail Cleanup: see who writes to you, unsubscribe, and move the rest to Trash.

Run:  python gmail_cleaner.py
Needs only Python 3.10+, no third-party packages.

The app opens a page in the browser but runs on this computer only. The Google sign-in or
app password stays in memory until the app closes and is sent to Google only. Two files are
saved next to the app: google_client.json with your key for the "Sign in with Google" button
(it gives no access to mail by itself) and settings.json with the language and period.
Emails are never deleted permanently, they are moved to Trash.
When unsubscribing, the app contacts the sender's website or sends them an email from your address.
"""

import imaplib
import json
import re
import sys
import time
from argparse import ArgumentParser
from base64 import b64encode, urlsafe_b64decode, urlsafe_b64encode
from codecs import lookup
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage, Message
from email.utils import parseaddr, parsedate_to_datetime
from hashlib import sha256
from hmac import compare_digest
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import ip_address
from math import inf
from pathlib import Path
from secrets import token_urlsafe
from smtplib import SMTP_SSL, SMTPException, SMTPRecipientsRefused, SMTPResponseException
from socket import SO_REUSEADDR, SOCK_STREAM, SOL_SOCKET, gaierror, getaddrinfo
from ssl import SSLError, create_default_context
from threading import Event, Lock, Thread
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from webbrowser import open as open_browser

import updates
from texts import TEXTS

IMAP_HOST = "imap.gmail.com"
SMTP_HOST = "smtp.gmail.com"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SCOPE = "https://mail.google.com/"
HERE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent  # frozen: packed as .exe
CLIENT_FILE = HERE / "google_client.json"
SETTINGS_FILE = HERE / "settings.json"  # language, period and theme
RETRY_PAUSES = (0.3, 2)  # seconds to wait before each retry
FETCH_BATCH = 400
SCAN_CONNECTIONS = 4  # Gmail allows up to 15
IDLE_LIMIT = 120  # reconnect after this many idle seconds
START_WAIT, SIGN_IN_WAIT, CLOSED_WAIT = 300, 900, 20  # seconds without an open page before the app quits
MOVE_BATCH = 400
BODY_LIMIT = 4_000_000  # read only the start, to skip heavy attachments
# Emails come from strangers, so these limits keep a hostile one from freezing the app.
HEADER_LIMIT = 10_000  # characters of a subject or a name
PICTURES_LIMIT = 30_000_000  # characters of inline pictures in one email
LINKS_LIMIT = 2000  # links of one email to look through
LETTERS_LIMIT = 20  # unsubscribe emails to one sender at a time
REQUESTS_LIMIT = 100  # one-click requests to one sender at a time
REQUEST_TIME = 30  # seconds to wait for one website

# The list of email IDs arrives as one line, which exceeds the default limit in large mailboxes.
imaplib._MAXLINE = 50_000_000

# Different people or companies write from these domains, so emails are grouped by address rather than by domain.
SHARED_NAMES = {"yahoo", "hotmail", "live", "outlook", "gmx", "yandex"}  # in any country: yahoo.com, yahoo.co.uk
SHARED_DOMAINS = set((
    "gmail.com googlemail.com icloud.com me.com mac.com msn.com aol.com ymail.com proton.me protonmail.com pm.me "
    "fastmail.com zoho.com mail.com tutanota.com comcast.net verizon.net att.net sbcglobal.net cox.net btinternet.com "
    "sky.com orange.fr wanadoo.fr free.fr laposte.net sfr.fr web.de t-online.de freenet.de libero.it virgilio.it "
    "alice.it tiscali.it uol.com.br bol.com.br terra.com.br ziggo.nl telenet.be skynet.be wp.pl o2.pl onet.pl "
    "interia.pl op.pl seznam.cz centrum.cz azet.sk freemail.hu ukr.net i.ua meta.ua ya.ru mail.ru bk.ru list.ru "
    "inbox.ru internet.ru rambler.ru qq.com 163.com 126.com foxmail.com sina.com naver.com daum.net hanmail.net "
    "docomo.ne.jp ezweb.ne.jp softbank.ne.jp rediffmail.com bigpond.com shaw.ca rogers.com "
    "substack.com beehiiv.com shopifyemail.com mailchimpapp.com ccsend.com googlegroups.com appleid.com duck.com"
).split())
# Endings of two parts, as in example.co.uk.
SECOND_LEVEL = set((
    "ac biz co com edu gen go gob gouv gov gub gv id in ind info ltd me mil ne net nom or org plc sch web "
    "dp kharkov kiev kyiv lviv msk od odessa pp spb zp"
).split())

PERIODS = {"": None, "30": 30, "365": 365, "1095": 1095}  # how many days to look back
THEMES = ("", "light", "dark")  # "" follows the system
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
TABS = ("promotions", "social", "updates", "forums")  # Gmail tabs, the rest is "primary"
FOLDER_LIMITS = (1000, 2000, 5000, 10000)  # the limits offered in Gmail settings


NO_ADDRESS = "?"  # key for emails without a sender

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


# ---------- parsing emails ----------

def decode_bytes(data, charset=None):
    for name in (charset, "utf-8", "cp1251"):
        if not name or name == "unknown-8bit":
            continue
        try:
            if lookup(name).name in ("punycode", "idna", "unicode-escape"):  # not for emails; the first is very slow
                continue
            return data.decode(name)
        except (LookupError, ValueError):  # no such encoding, or the text is in a different one
            pass
    return data.decode("utf-8", "replace")


# Characters that show text backwards: a sender could use them to disguise an address.
TURN_TEXT = re.compile("[\u202a-\u202e\u2066-\u2069]")


def decode_text(raw):
    """Decode a header like =?UTF-8?B?...?= and tidy up spaces."""
    if not raw:
        return ""
    raw = decode_bytes(str(raw)[:HEADER_LIMIT].encode("utf-8", "surrogateescape"))
    try:
        parts = decode_header(raw)
    except Exception:
        parts = [(raw, None)]
    text = "".join(p if isinstance(p, str) else decode_bytes(p, cs) for p, cs in parts)
    return " ".join(TURN_TEXT.sub("", text).split())


def parse_sender(raw):
    raw = " ".join((raw or "")[:HEADER_LIMIT].split())
    try:
        name, addr = parseaddr(raw)
    except RecursionError:  # something like a:a:a:a:...
        name = addr = ""
    if "@" not in addr:
        found = re.search(r"(?<![\w.+=-])[\w.+=-]+@[\w.-]+", raw)
        addr = found.group(0) if found else ""
    addr = decode_bytes(addr.encode("utf-8", "surrogateescape"))
    return decode_text(name), TURN_TEXT.sub("", addr).lower()


def service_key(addr):
    """news@mail.example.com -> example.com, but test@gmail.com -> test@gmail.com."""
    labels = addr.rpartition("@")[2].strip(".").split(".")
    keep = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    labels = labels[-keep:]
    domain = ".".join(labels)
    if "@" not in addr or not domain:
        return NO_ADDRESS
    return addr if domain in SHARED_DOMAINS or labels[0] in SHARED_NAMES else domain


def parse_unsubscribe(raw, post):
    """Ways to unsubscribe given in the headers: a link, an email, one click."""
    links = [re.sub(r"\s+", "", x) for x in re.findall(r"<([^<>]+)>", raw or "")]

    def first(scheme):
        return next((x for x in links if x.lower().startswith(scheme)), "")

    secure = first("https://")
    return {
        "link": secure or first("http://"),
        "mail": first("mailto:"),
        # One-click unsubscribe (RFC 8058): the sender promises that one request is enough.
        "oneclick": bool(secure) and "one-click" in (post or "").lower(),
    }


def parse_date(raw):
    try:
        value = parsedate_to_datetime(str(raw))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp())
    except Exception:
        return 0


def parse_message(meta, header_bytes):
    """meta is the IMAP part of the response, header_bytes are the email headers."""
    uid = re.search(rb"\bUID (\d+)", meta)
    if not uid:
        return None
    gmail_id = re.search(rb"X-GM-MSGID (\d+)", meta)
    size = re.search(rb"RFC822\.SIZE (\d+)", meta)
    flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
    flags = flags.group(1).lower() if flags else b""
    got = re.search(rb'INTERNALDATE "([^"]+)"', meta)  # arrival time: the date in the email itself can be faked
    got = parse_date(got.group(1).decode()) if got else 0
    raw = {k.lower(): v for k, v in message_from_bytes(header_bytes).raw_items()}
    name, addr = parse_sender(raw.get("from"))
    return {
        "uid": int(uid.group(1)),
        "gid": format(int(gmail_id.group(1)), "x") if gmail_id else "",
        "size": int(size.group(1)) if size else 0,
        "unread": b"\\seen" not in flags,
        "starred": b"\\flagged" in flags,
        "name": name,
        "addr": addr,
        "subject": decode_text(raw.get("subject")),
        "date": parse_date(raw.get("date")) or got,
        "got": got,
        "unsub": parse_unsubscribe(raw.get("list-unsubscribe"), raw.get("list-unsubscribe-post")),
        "list": "list-unsubscribe" in raw or "list-id" in raw,  # sent to a mailing list
    }


class Part(Message):
    """A part of an email. The standard class would decode a file name with any encoding, even a very slow one."""

    def get_param(self, *args, **options):
        value = super().get_param(*args, **options)
        if isinstance(value, tuple):  # RFC 2231: encoding, language, text
            value = decode_bytes(value[2].encode("latin-1", "replace"), value[0])
        return value


def parse_body(raw):
    """Get the text to show, the inline pictures and the attachment names."""
    html = text = None
    pictures, files = {}, []
    for part in message_from_bytes(raw, Part).walk():
        if part.is_multipart():
            continue
        kind = part.get_content_type()
        try:
            filename = decode_text(part.get_filename())
        except Exception:
            filename = "?"
        data = part.get_payload(decode=True) or b""
        cid = str(part.get("Content-ID") or "").strip(" <>\r\n\t")
        if cid and kind in ("image/png", "image/jpeg", "image/gif", "image/webp"):
            pictures[cid] = f"data:{kind};base64,{b64encode(data).decode()}"
        elif filename or part.get_content_disposition() == "attachment":
            files.append(filename or "?")
        elif kind == "text/html" and html is None:
            html = decode_bytes(data, part.get_content_charset())
        elif kind == "text/plain" and text is None:
            text = decode_bytes(data, part.get_content_charset())
    if html:
        room = PICTURES_LIMIT

        def insert(match):
            nonlocal room
            picture = pictures.get(unquote(match.group(1)), "")
            room -= len(picture)
            return picture if room >= 0 else ""

        html = re.sub(r"cid:([^\"'\s)>]+)", insert, html)
    return {"html": html or "", "text": text or "", "files": files}


# Words that give away an unsubscribe link in several languages.
LEAVE_WORDS = re.compile(
    r"отпис(?!к[аи] отправ)|отказаться от|отменить подписку|не получать|відпис|unsubscri|opt[ -]?out|"
    r"stop receiving|abmelden|abbestellen|désabonn|désinscri|darse de baja|cancelar (la )?suscripci", re.I)
LEAVE_URL = re.compile(r"unsub|opt[-_]?out|otpis|abmeld", re.I)
SETTINGS_WORDS = re.compile(
    r"(настро|управл)\w* (\w+ )?(уведомлен|рассыл|подписк|писем)|"
    r"(email|mail|notification|subscription|communication)s? (preferences|settings)|"
    r"manage (your )?(preferences|subscriptions?|notifications|emails)|update (your )?preferences", re.I)
VAGUE_WORDS = re.compile(r"здесь|тут|сюда|ссылк|нажмите|перейд|\bhere\b|\blink\b|click", re.I)


class LinkCollector(HTMLParser):
    """Collect the text of an email and the position of every link in it."""

    def __init__(self):
        super().__init__()
        self.parts, self.length, self.links, self.hidden = [], 0, [], 0

    def add(self, text):
        self.parts.append(text)
        self.length += len(text)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("style", "script", "title"):
            self.hidden += 1
        elif tag == "a":
            self.links.append([attrs.get("href") or "", self.length, None])
        elif tag == "img" and attrs.get("alt"):
            self.add(f" {attrs['alt']} ")
        elif tag in ("br", "p", "div", "td", "tr", "li"):
            self.add(" ")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "title"):
            self.hidden = max(0, self.hidden - 1)
        elif tag == "a" and self.links and self.links[-1][2] is None:
            self.links[-1][2] = self.length

    def handle_data(self, data):
        if not self.hidden:
            self.add(re.sub(r"\s+", " ", data))


def find_unsubscribe_link(body):
    """Find an unsubscribe link in the email text. Only finds it: the user decides to open it."""
    if body["html"]:
        page = LinkCollector()
        try:
            page.feed(body["html"])
        except AssertionError:
            pass  # older Python versions stop at broken markup: use what has been read
        text, links = "".join(page.parts), page.links
    else:
        text = re.sub(r"\s+", " ", body["text"])
        # Links in plain text have no label, so the words around them are used.
        links = [[m.group(0).rstrip(".,;:)>]"), m.start(), m.start()]
                 for m in re.finditer(r"https?://[^\s<>\"]+", text)]
    best, best_score = "", 0
    for href, start, end in links[-LINKS_LIMIT:]:
        href = href.strip()
        if not re.match(r"https?://[^/\s]", href, re.I):
            continue
        label = text[start:min(end, start + 300) if end is not None else start + 100]
        around = text[max(0, start - 90):start] + " " + text[len(label) + start:len(label) + start + 60]
        vague = VAGUE_WORDS.search(label) or not body["html"]
        if LEAVE_WORDS.search(label):
            score = 4
        elif LEAVE_URL.search(href):
            score = 3
        elif vague and LEAVE_WORDS.search(around):
            score = 2
        elif SETTINGS_WORDS.search(label):
            score = 1
        else:
            continue
        if score >= best_score:  # on a tie the lower one wins: it is usually at the end
            best, best_score = href, score
    return best


# ---------- sign-in ----------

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


def server_text(value):
    if isinstance(value, Exception) and value.args:
        value = value.args[0]
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


# ---------- Gmail ----------

def chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def uid_set(uids):
    """[1, 2, 3, 7] -> '1:3,7'."""
    out = []
    for uid in sorted(uids):
        if out and uid == out[-1][1] + 1:
            out[-1][1] = uid
        else:
            out.append([uid, uid])
    return ",".join(str(a) if a == b else f"{a}:{b}" for a, b in out)


def open_connection():
    # imaplib and smtplib don't check who is on the other end unless they get this context.
    return imaplib.IMAP4_SSL(IMAP_HOST, ssl_context=create_default_context(), timeout=60)


class Gmail:
    """One connection to the mailbox with the All Mail folder open."""

    def __init__(self, login, readonly=True):
        self.conn = open_connection()
        try:
            login.imap(self.conn)
            folders = self._folders()
            self.folders = {"trash": folders.get("\\trash"), "spam": folders.get("\\junk")}
            if "\\all" not in folders or not self.folders["trash"]:
                raise UserError("no_folders")
            self.count = int(self._ok(self.conn.select(folders["\\all"], readonly=readonly))[0] or 0)
            self.uidvalidity = self.conn.response("UIDVALIDITY")[1]
        except BaseException:
            self.close(broken=True)
            raise

    def close(self, broken=False):
        try:
            if not broken:
                self.conn.sock.settimeout(3)  # say goodbye, but don't wait long
                self.conn.logout()
        except Exception:
            pass
        try:
            self.conn.shutdown()
        except Exception:
            pass

    def _ok(self, result):
        status, data = result
        if status != "OK":
            raise GmailError("gmail_error", server_text(data[0] if data else status))
        return data

    def _folders(self):
        """Folder names depend on the language, so folders are found by their flags."""
        result = {}
        for line in self._ok(self.conn.list()):
            match = re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)$', line if isinstance(line, bytes) else b"")
            if match:
                for flag in match.group(1).decode().lower().split():
                    result[flag] = match.group(2).decode()
        return result

    def search(self, *criteria):
        data = self._ok(self.conn.uid("SEARCH", *criteria))
        return [int(x) for x in b" ".join(d for d in data if d).split()]

    def list_uids(self, days):
        """All emails of the period except sent and drafts, with the Gmail tab of each."""
        if days:
            since = datetime.now() - timedelta(days=days)
            uids = self.search("SINCE", f"{since.day:02}-{MONTHS[since.month - 1]}-{since.year}")
        else:
            uids = self.search("ALL")
        uids = set(uids) - set(self.search("X-GM-RAW", '"in:sent"')) - set(self.search("X-GM-RAW", '"in:drafts"'))
        tabs = dict.fromkeys(uids, "primary")
        for tab in TABS:
            try:
                tabs.update(dict.fromkeys(uids.intersection(self.search("X-GM-RAW", f'"category:{tab}"')), tab))
            except imaplib.IMAP4.abort:
                raise
            except (UserError, imaplib.IMAP4.error):
                pass  # the app works without tabs too
        return tabs

    def fetch(self, uids):
        data = self._ok(self.conn.uid(
            "FETCH", uid_set(uids),
            "(UID X-GM-MSGID FLAGS INTERNALDATE RFC822.SIZE BODY.PEEK[HEADER.FIELDS "
            "(FROM SUBJECT DATE LIST-UNSUBSCRIBE LIST-UNSUBSCRIBE-POST LIST-ID)])"))
        for i, part in enumerate(data):
            if isinstance(part, tuple):
                tail = data[i + 1] if i + 1 < len(data) and isinstance(data[i + 1], bytes) else b""
                meta = part[0] + b" " + tail
                try:
                    message = parse_message(meta, part[1])
                except Exception as exc:  # one odd email must not stop the rest: list it without a sender
                    log(type(exc).__name__)
                    message = parse_message(meta, b"")
                if message:
                    yield message

    def fetch_body(self, uid):
        """The whole email. PEEK keeps it unread in Gmail."""
        for part in self._ok(self.conn.uid("FETCH", str(uid), f"(UID BODY.PEEK[]<0.{BODY_LIMIT}>)")):
            if isinstance(part, tuple):
                return part[1]
        raise UserError("email_gone")

    def move(self, uids, place):
        """Move emails to Trash or Spam and return the IDs of those that really moved."""
        if not self.folders[place]:
            raise UserError("no_spam_folder")
        gone = set()
        for batch in chunks(sorted(uids), MOVE_BATCH):
            ids = uid_set(batch)
            self._ok(self.conn.uid("MOVE", ids, self.folders[place]))
            left = self.search("UID", ids)
            if left and place == "trash":
                self._ok(self.conn.uid("STORE", uid_set(left), "+X-GM-LABELS", "(\\Trash)"))
                left = self.search("UID", ids)
            gone.update(set(batch) - set(left))
        return gone


class Session:
    """A Gmail connection that recovers from failures.

    An action may run more than once, so repeating it must do no harm."""

    def __init__(self, login, uidvalidity=None, readonly=True):
        self.login, self.uidvalidity, self.readonly = login, uidvalidity, readonly
        self.box, self.used = None, 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self, broken=False):
        if self.box:
            self.box.close(broken)
            self.box = None

    def run(self, action):
        if time.time() - self.used > IDLE_LIMIT:
            # After sleep or a network change the old connection is silent, and waiting for it takes a minute.
            self.close(broken=True)
        try:
            return self._run(action)
        finally:
            self.used = time.time()

    def _run(self, action):
        for pause in (*RETRY_PAUSES, None):
            try:
                if self.box is None:
                    self.box = Gmail(self.login, self.readonly)
                    self.uidvalidity = self.uidvalidity or self.box.uidvalidity
                if self.box.uidvalidity != self.uidvalidity:
                    raise UserError("renumbered")
                return action(self.box)
            except TEMPORARY as exc:
                self.close(broken=True)
                if pause is None:
                    raise
                log(tr("retrying", f"{type(exc).__name__}: {exc}"))
                time.sleep(pause)
            except BaseException:
                self.close()
                raise


def log(text):
    """Print to the program window, to see later what went wrong."""
    print(f"{datetime.now():%H:%M:%S} {text}", file=sys.stderr, flush=True)


# ---------- unsubscribing ----------

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def is_public_host(host):
    """The address comes from an email, so it must not point to the router or this computer."""
    found = getaddrinfo(host, None, type=SOCK_STREAM)
    return bool(found) and all(ip_address(x[4][0].split("%")[0]).is_global for x in found)


def post_one_click(link):
    """One-click unsubscribe. True if the website accepted the request."""
    try:
        url = urlsplit(link)
        if url.scheme.lower() != "https" or not url.hostname or not is_public_host(url.hostname):
            return False
        request = Request(link, b"List-Unsubscribe=One-Click", {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0 (compatible; one-click-unsubscribe)"})
        with build_opener(NoRedirect).open(request, timeout=20) as answer:
            return 200 <= answer.status < 300
    except Exception:
        return False


def post_all(links):
    """One-click unsubscribe, several websites at once. Returns the links that worked."""
    done = set()

    def post(link):
        if post_one_click(link):
            done.add(link)

    def work(part):
        for link in part:
            # A website can send its answer one byte at a time and never finish: leave it and go on.
            request = Thread(target=post, args=(link,), daemon=True)
            request.start()
            request.join(REQUEST_TIME)

    workers = [Thread(target=work, args=(links[i::8],), daemon=True) for i in range(8)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    return done


def unsubscribe_mail(link, sender):
    """Turn mailto:address?subject=... into an email, or return None."""
    target, _, query = link[len("mailto:"):].partition("?")
    target = unquote(target)
    if not re.fullmatch(r"[\w.+=~!#$%&'*/?^`{|}-]+@[\w.-]+", target, re.ASCII):
        return None
    fields = {}
    for pair in query.split("&"):
        name, _, value = pair.partition("=")
        fields.setdefault(name.lower(), unquote(value))
    subject, body = (" ".join(fields.get(x, "").split()) for x in ("subject", "body"))
    # The sender wrote this text, but it goes out in the user's name. Codes are fine, letters are not.
    if len(subject) > 1000 or len(body) > 2000 or len(f"{subject} {body}".split()) > 12:
        return None
    if len(body.split()) != 1 and not LEAVE_WORDS.search(f"{subject} {body}"):  # one word is a code, keep it as is
        body = f"{body}\nunsubscribe".strip()
    letter = EmailMessage()
    letter["From"], letter["To"] = sender, target
    letter["Subject"] = subject or "unsubscribe"
    letter.set_content(body or "unsubscribe")
    return letter


def open_smtp():
    return SMTP_SSL(SMTP_HOST, context=create_default_context(), timeout=30)


def send_letters(login, letters):
    """Send emails through Gmail and return a list: sent or not."""
    sent = []
    try:
        with open_smtp() as smtp:
            login.smtp(smtp)
            for letter in letters:
                try:
                    smtp.send_message(letter)
                    sent.append(True)
                except (SMTPResponseException, SMTPRecipientsRefused):
                    sent.append(False)
    except (SMTPException, OSError, UserError):
        pass
    return sent + [False] * (len(letters) - len(sent))


# ---------- app state ----------

def load_settings():
    settings = {"lang": "en", "period": "365", "theme": ""}
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        for name, known in (("lang", TEXTS), ("period", PERIODS), ("theme", THEMES)):
            if saved.get(name) in known:
                settings[name] = saved[name]
    except (OSError, ValueError, TypeError, AttributeError, RecursionError):
        pass  # no file yet, or a broken one
    return settings


def save_file(path, data):
    try:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log(f"{path.name}: {exc}")  # no harm: it is forgotten on exit


def first_few(messages, limit):
    """At most this many emails of each sender."""
    seen = Counter()
    for message in messages:
        seen[message["key"]] += 1
        if seen[message["key"]] <= limit:
            yield message


def in_view(tab="", period=""):
    """A test: is the email in the chosen tab and period?"""
    days = PERIODS.get(period)
    since = time.time() - days * 86400 if days else 0
    # Emails without a date are always shown, so they don't get lost.
    return lambda m: tab in ("", m["tab"]) and (m["got"] or m["date"] or since) >= since


def subscriptions(messages):
    """Senders of mailing lists. One such email is enough, as in Gmail: a person who also sends newsletters counts.

    Unlike Gmail's "Manage subscriptions", lists that went quiet long ago count too: their emails are still there."""
    return {m["key"] for m in messages if m["list"]}


def common_name(group, default):
    """The name a sender uses most often."""
    names = Counter(m["name"] for m in group if m["name"])
    return names.most_common(1)[0][0] if names else default


class App:
    def __init__(self):
        self.lock = Lock()
        self.trash_lock = Lock()
        self.phase = "login"  # login -> scanning -> ready
        self.failure = None  # the last sign-in or reading error
        self.settings = load_settings()
        self.period = self.settings["period"]
        self.loaded = 0  # how many recent days have been read
        self.done = self.total = self.limited = 0
        self.messages = {}
        self.unsubscribed = set()  # addresses already unsubscribed from
        self.found = {}  # sender -> unsubscribe link found in the email text, or ""
        self.address, self.login = "", None
        self.uidvalidity = None
        self.reader, self.reader_lock = None, Lock()  # connection for opening emails
        self.mover = None  # connection for moving emails, guarded by trash_lock
        self.client = load_client()
        self.pending = {}  # Google sign-ins in progress: state -> (verifier, address)

    @property
    def error(self):
        return explain(self.failure) if self.failure else ""

    def save_settings(self, **changes):
        self.settings.update(changes)
        save_file(SETTINGS_FILE, self.settings)

    def set_language(self, lang):
        global language
        language = lang if lang in TEXTS else "en"
        self.save_settings(lang=language)

    def set_theme(self, theme):
        self.save_settings(theme=theme if theme in THEMES else "")

    def save_client(self, data):
        self.client = check_client(data)
        save_file(CLIENT_FILE, self.client)

    def google_url(self, redirect, address="", account=""):
        """The Google page where the user grants access.

        The address is requested first and mail access second. If both are requested at once,
        Google shows an unticked box that is easy to miss, and the sign-in fails."""
        if not self.client:
            raise UserError("no_client")
        state, verifier = token_urlsafe(24), token_urlsafe(64)
        with self.lock:
            self.pending = {state: (verifier, address)}
        challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return GOOGLE_AUTH_URL + "?" + urlencode({
            "client_id": self.client["client_id"], "redirect_uri": redirect, "response_type": "code",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            **({"scope": GMAIL_SCOPE, "prompt": "consent", "login_hint": account} if address else
               {"scope": "openid email", "prompt": "select_account"})})

    def google_return(self, state, code, error, redirect):
        """Google sent the user back: exchange the one-time code for a key.

        Return the next Google page, "" when finished, or None if the sign-in isn't ours."""
        with self.lock:
            started = self.pending.pop(state, None)
        if not started:
            return None
        verifier, address = started
        try:
            if not code:
                if error == "access_denied":
                    raise UserError("google_cancelled")
                raise UserError("google_failed", error or "?")
            answer = ask_google({**self.client, "grant_type": "authorization_code", "code": code,
                                 "code_verifier": verifier, "redirect_uri": redirect})
            if not address:
                return self.google_url(redirect, *read_account(answer.get("id_token", "")))
            self.start_scan(GoogleLogin(self.client, answer, address))
        except Exception as exc:
            with self.lock:
                self.failure = exc
        return ""

    def start_scan(self, login, period=None):
        period = self.period if period is None else period
        if period not in PERIODS:
            raise UserError("unknown_period")
        with self.lock:
            if self.phase == "scanning":
                raise UserError("already_reading")
            self.phase, self.failure, self.done, self.total = "scanning", None, 0, 0
            self.period, self.loaded = period, 0
            if login.address != self.address:
                self.unsubscribed = set()
            self.messages, self.address, self.login = {}, login.address, login
            self.found = {}
        Thread(target=self._scan, args=(period,), daemon=True).start()

    def set_period(self, period):
        """A shorter period only filters the list, a longer one reads the missing emails."""
        if period not in PERIODS:
            raise UserError("unknown_period")
        with self.trash_lock, self.lock:
            if self.phase != "ready":
                raise UserError("still_reading")
            if (PERIODS[period] or inf) > self.loaded:
                self.phase, self.failure, self.done, self.total = "scanning", None, 0, 0
                Thread(target=self._scan, args=(period,), daemon=True).start()
                return
            self.period = period
        self.save_settings(period=period)

    def _scan(self, period):
        try:
            with self.reader_lock:
                self._close_reader()  # it may belong to another mailbox
            login, days = self.login, PERIODS[period]
            session = Session(login)
            try:
                # One spare day: Gmail may start its day at a different time.
                uids = session.run(lambda box: box.list_uids(days and days + 1))
                self.uidvalidity, count = session.uidvalidity, session.box.count
                with self.lock:
                    missing = sorted(uids.keys() - self.messages.keys(), reverse=True)
                    self.total = len(missing)
                    # Exactly 1000, 2000, 5000 or 10000 emails almost certainly means a limit is on.
                    self.limited = next((x for x in FOLDER_LIMITS if x * 0.99 <= count <= x), 0)
                self._fetch_all(session, login, missing, uids)
            except BaseException:
                session.close(broken=True)
                raise
            with self.reader_lock:
                self.reader = session  # lets the first email open at once
            with self.lock:
                self.phase, self.period, self.loaded = "ready", period, days or inf
            if period != self.settings["period"]:
                self.save_settings(period=period)
        except Exception as exc:
            with self.lock:
                self.failure = exc
                if self.loaded:  # could not read older emails: keep what we have
                    self.phase = "ready"
                else:
                    self.phase, self.login = "login", None

    def _fetch_all(self, session, login, missing, tabs):
        """Read emails over several connections: Gmail is slow, but serves them all at once."""
        queue, stop, own = deque(chunks(missing, FETCH_BATCH)), Event(), self.address.lower()

        def work(session):
            while queue and not stop.is_set():
                try:
                    batch = queue.popleft()
                except IndexError:
                    return
                try:
                    fresh = session.run(lambda box: list(box.fetch(batch)))
                except BaseException:
                    queue.append(batch)  # another connection will read it
                    raise
                found = {m["uid"]: m for m in fresh if m["addr"] != own}
                for message in found.values():
                    message["key"] = service_key(message["addr"])
                    message["tab"] = tabs[message["uid"]]
                with self.lock:
                    if stop.is_set():
                        return
                    self.messages.update(found)
                    self.done += len(batch)

        def help_out():
            try:
                with Session(login, self.uidvalidity) as extra:
                    work(extra)
            except Exception as exc:
                log(f"{type(exc).__name__}: {exc}")  # no harm: the others will finish

        helpers = [Thread(target=help_out, daemon=True)
                   for _ in range(min(SCAN_CONNECTIONS, len(queue)) - 1)]
        try:
            for helper in helpers:
                helper.start()
            work(session)
            for helper in helpers:
                helper.join()
            work(session)  # whatever the helpers could not read
        finally:
            with self.lock:
                stop.set()  # after a failure, late helpers must not write to a new list

    def state(self, tab="", period=None):
        with self.lock:
            period = self.period if period is None else period
            result = {"phase": self.phase, "error": self.error, "done": self.done, "total": self.total,
                      "address": self.address, "google": bool(self.client), "limited": self.limited, "period": period}
            messages, subscribed = [], set()
            if self.phase == "ready":
                messages = list(filter(in_view("", period), self.messages.values()))
                subscribed = subscriptions(self.messages.values())  # in any tab and period
                self.failure = None  # reporting an error once is enough
        result["tabs"] = Counter(m["tab"] for m in messages)
        groups = {}
        for message in messages:
            if tab in ("", message["tab"]):
                groups.setdefault(message["key"], []).append(message)
        result["services"] = [self._summary(key, group, key in subscribed) for key, group in groups.items()]
        return result

    def _unsubscribe_targets(self, group):
        """The latest email with a way to unsubscribe from each address: old links expire."""
        targets = {}
        for message in sorted(group, key=lambda m: m["date"], reverse=True):
            if message["unsub"]["link"] or message["unsub"]["mail"]:
                targets.setdefault(message["addr"], message)
        return targets

    def _summary(self, key, group, subscription):
        latest = max(group, key=lambda m: m["date"])
        targets = self._unsubscribe_targets(group)
        return {
            "key": key,
            "name": common_name(group, key),
            "count": len(group),
            "unread": sum(m["unread"] for m in group),
            "starred": sum(m["starred"] for m in group),
            "size": sum(m["size"] for m in group),
            "last": latest["date"],
            "bulk": subscription,
            "unsub": len(targets.keys() - self.unsubscribed),
            # No unsubscribe header, but the text may have a link. Not checked for people.
            "search": not targets and "@" not in key and not self.found.get(key) == "",
            "searched": key in self.found,
            "link": self.found.get(key, ""),
            "unsubscribed": bool(targets) and targets.keys() <= self.unsubscribed,
        }

    def list_messages(self, key, tab="", period=""):
        shown = in_view(tab, period)
        with self.lock:
            group = [m for m in self.messages.values() if m["key"] == key and shown(m)]
        fields = ("uid", "gid", "size", "unread", "starred", "addr", "subject", "date")
        group.sort(key=lambda m: m["date"], reverse=True)
        return [{f: m[f] for f in fields} for m in group]

    def search_subjects(self, text, tab="", period=""):
        """How many emails of each sender have this text in the subject."""
        text, shown = text.strip().lower(), in_view(tab, period)
        with self.lock:
            return Counter(m["key"] for m in self.messages.values()
                           if text and text in m["subject"].lower() and shown(m))

    def read_message(self, uid):
        with self.reader_lock:
            with self.lock:
                login, known = self.login, self.phase == "ready" and uid in self.messages
            if not known:
                raise UserError("not_in_list")
            if self.reader is None:
                self.reader = Session(login, self.uidvalidity)
            raw = self.reader.run(lambda box: box.fetch_body(uid))
        return parse_body(raw)

    def _close_mover(self):
        if self.mover:
            self.mover.close()
            self.mover = None

    def _close_reader(self):
        if self.reader:
            self.reader.close()
            self.reader = None

    def find_link(self, key):
        """The unsubscribe link from the sender's latest emails. The result is remembered."""
        with self.lock:
            known = self.found  # a new sign-in replaces this dict
            if key in known:
                return known[key]
            group = [m for m in self.messages.values() if m["key"] == key]
        often = [addr for addr, _ in Counter(m["addr"] for m in group).most_common(3)]
        link = ""
        for addr in often:
            latest = max((m for m in group if m["addr"] == addr), key=lambda m: m["date"])
            link = find_unsubscribe_link(self.read_message(latest["uid"]))
            if link:
                break
        known[key] = link
        return link

    def move(self, uids, keys, place, tab="", period=""):
        """Starred emails stay, even when the whole sender is selected.

        Only the sender's emails in the chosen tab and period are moved."""
        uids, keys, shown = {int(u) for u in uids}, set(keys), in_view(tab, period)
        with self.trash_lock:
            with self.lock:
                if self.phase != "ready":
                    raise UserError("still_reading")
                chosen = [u for u, m in self.messages.items()
                          if (u in uids or m["key"] in keys and shown(m)) and not m["starred"]]
            if not chosen:
                return {"moved": 0, "failed": 0}
            gone, starred = set(), set()

            def work(box):
                # Emails may have been starred since they were read, so check again.
                box.conn.noop()
                starred.update(box.search("FLAGGED"))
                # Safe to repeat: Gmail just won't find emails that have already moved.
                for batch in chunks([u for u in chosen if u not in starred | gone], MOVE_BATCH):
                    gone.update(box.move(batch, place))
                if set(chosen) - starred - gone:
                    raise GmailError("not_moved")

            try:
                if self.mover is None or self.mover.login is not self.login:
                    self._close_mover()
                    self.mover = Session(self.login, self.uidvalidity, readonly=False)
                self.mover.run(work)
            except TEMPORARY:
                if not gone:
                    raise
                # Some emails moved: the result says how many did and how many are left.
            finally:
                with self.lock:
                    for uid in gone:
                        self.messages.pop(uid, None)
                    for uid in starred & self.messages.keys():
                        self.messages[uid]["starred"] = True
            return {"moved": len(gone), "failed": len(set(chosen) - starred - gone)}

    def unsubscribe(self, keys, tab="", period=""):
        """Unsubscribe from the chosen senders. Returns a link where it has to be done by hand."""
        keys, groups, shown = set(keys), {}, in_view(tab, period)
        with self.trash_lock:
            with self.lock:
                if self.phase != "ready":
                    raise UserError("still_reading")
                for message in self.messages.values():
                    if message["key"] in keys and shown(message):
                        groups.setdefault(message["key"], []).append(message)
            targets = [m for group in groups.values()
                       for addr, m in self._unsubscribe_targets(group).items()
                       if addr not in self.unsubscribed]
            quick = [m for m in targets if m["unsub"]["oneclick"]]
            done = post_all(list(dict.fromkeys(m["unsub"]["link"] for m in first_few(quick, REQUESTS_LIMIT))))
            status = {m["addr"]: "done" for m in quick if m["unsub"]["link"] in done}
            letters, rest = {}, [m for m in targets if m["addr"] not in status and m["unsub"]["mail"]]
            for message in first_few(rest, LETTERS_LIMIT):
                try:
                    letter = unsubscribe_mail(message["unsub"]["mail"], self.address)
                except ValueError:  # one broken header must not stop the rest
                    continue
                if letter:
                    letters[message["addr"]] = letter
            if letters:
                results = send_letters(self.login, list(letters.values()))
                status.update({addr: "mail" for addr, ok in zip(letters, results) if ok})
            with self.lock:
                self.unsubscribed |= status.keys()
        result = [{"addr": m["addr"], "name": m["name"] or m["addr"], "link": m["unsub"]["link"],
                   "key": m["key"], "status": status.get(m["addr"], "")} for m in targets]
        for key, group in groups.items():
            if not self._unsubscribe_targets(group):
                result.append({"addr": key, "name": common_name(group, key), "link": "", "key": key, "status": ""})
        for item in result:
            if not item["status"]:
                try:
                    item["link"] = item["link"] or self.find_link(item["key"])
                except Exception:
                    pass  # could not read the email: show the sender without a link
                item["status"] = "manual" if item["link"] else "failed"
        return result

    def logout(self):
        with self.trash_lock:
            with self.lock:
                if self.phase == "scanning":
                    raise UserError("still_reading")
                self.phase, self.messages, self.login, self.failure, self.loaded = "login", {}, None, None, 0
            self._close_mover()
        with self.reader_lock:
            self._close_reader()


def explain(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, (gaierror, TimeoutError, ConnectionError, SSLError, imaplib.IMAP4.abort)):
        return tr("gmail_offline")
    return tr("unknown_error", f"{type(exc).__name__}: {exc}")


# ---------- local page ----------

class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows the default lets another program listen on the same port and receive our requests.
    allow_reuse_address = sys.platform != "win32"

    def __init__(self, *args):
        self.lock, self.active, self.opened, self.last = Lock(), 0, False, time.monotonic()
        super().__init__(*args)

    def process_request_thread(self, *args):
        with self.lock:
            self.active += 1
        try:
            super().process_request_thread(*args)
        finally:
            with self.lock:
                self.active, self.last = self.active - 1, time.monotonic()

    def stop_when_closed(self, app):
        """Quit some time after the last page was closed and the last action finished. There is no window to close."""
        while True:
            # Google's pages replace ours during the sign-in, so the user needs time to come back.
            wait = SIGN_IN_WAIT if app.pending else CLOSED_WAIT if self.opened else START_WAIT
            with self.lock:
                if not self.active and time.monotonic() - self.last > wait:
                    break
            time.sleep(1)
        self.shutdown()

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(SOL_SOCKET, ~SO_REUSEADDR, 1)  # SO_EXCLUSIVEADDRUSE
        super().server_bind()

    def handle_error(self, *args):
        exc = sys.exc_info()[1]
        if not isinstance(exc, ConnectionError):  # the page was closed or reloaded before the answer
            log(repr(exc))


def make_handler(app, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, content_type="application/json; charset=utf-8", extra=(), endless=False):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8", "replace")
            self.send_response(status)
            if not endless:
                self.send_header("Content-Length", str(len(body)))
            for name, value in (("Content-Type", content_type),
                                ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                                ("X-Content-Type-Options", "nosniff"),
                                ("X-DNS-Prefetch-Control", "off"), *extra):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def answer(self, action):
            """Reply with the result of the action, or with its error."""
            try:
                status, result = 200, action()
            except Exception as exc:
                log(f"{urlsplit(self.path).path}: {type(exc).__name__}: {exc}")
                status, result = 400, {"error": explain(exc)}
            self.reply(status, {} if result is None else result)

        def local(self):
            return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

        def allowed(self, given):
            # Other websites don't know the token, so they can't control the mailbox.
            return self.local() and compare_digest((given or "").encode(), token.encode())

        def wait_for_close(self):
            """Every open page keeps one request running, so the app knows when the last page is closed."""
            self.server.opened = True
            self.reply(200, b"", "text/plain", endless=True)
            self.connection.settimeout(15)
            while True:
                try:
                    self.connection.recv(1)
                    return  # closed: a page sends nothing more
                except TimeoutError:
                    self.wfile.write(b" ")  # some browsers drop a silent connection

        def redirect_uri(self):
            return f"http://127.0.0.1:{self.server.server_port}/oauth"

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path == "/" and self.allowed(query.get("t", [""])[0]):
                nonce = token_urlsafe(16)
                policy = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                          "connect-src 'self'; img-src data: https:; base-uri 'none'; form-action 'none'; "
                          "frame-ancestors 'none'")
                page = (PAGE.replace("__NONCE__", nonce).replace("__LANG__", app.settings["lang"])
                        .replace("__THEME__", app.settings["theme"]))
                return self.reply(200, page.encode(), "text/html; charset=utf-8",
                                  [("Content-Security-Policy", policy)])
            if url.path == "/oauth" and self.local():
                state, code, error = (query.get(x, [""])[0] for x in ("state", "code", "error"))
                following = app.google_return(state, code, error, self.redirect_uri())
                if following is not None:
                    return self.reply(302, b"", extra=[("Location", following or f"/?t={token}")])
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("use_link")})
            view = query.get("tab", [""])[0], query.get("period", [""])[0]
            if url.path == "/api/open":
                return self.wait_for_close()
            if url.path == "/api/update":
                return self.reply(200, updates.check())
            if url.path == "/api/state":
                return self.reply(200, app.state(view[0]))
            if url.path == "/api/messages":
                return self.reply(200, app.list_messages(query.get("key", [""])[0], *view))
            if url.path == "/api/search":
                return self.reply(200, app.search_subjects(query.get("q", [""])[0], *view))
            if url.path == "/api/message":
                return self.answer(lambda: app.read_message(int(query.get("uid", ["0"])[0])))
            self.reply(404, {"error": tr("not_found")})

        actions = {
            "/api/login": lambda self, data, view: app.start_scan(PasswordLogin(data["address"], data["password"])),
            "/api/google": lambda self, data, view: {"url": app.google_url(self.redirect_uri())},
            "/api/client": lambda self, data, view: app.save_client(data),
            "/api/lang": lambda self, data, view: app.set_language(data["lang"]),
            "/api/theme": lambda self, data, view: app.set_theme(data["theme"]),
            "/api/period": lambda self, data, view: app.set_period(data["period"]),
            "/api/trash": lambda self, data, view: app.move(data.get("uids", []), data.get("keys", []), "trash", *view),
            "/api/spam": lambda self, data, view: app.move(data.get("uids", []), data.get("keys", []), "spam", *view),
            "/api/find": lambda self, data, view: {"link": app.find_link(data["key"])},
            "/api/unsubscribe": lambda self, data, view: app.unsubscribe(data.get("keys", []), *view),
            "/api/logout": lambda self, data, view: app.logout(),
            "/api/update": lambda self, data, view: updates.install(),
        }

        def do_POST(self):
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("use_link")})
            if self.path not in self.actions:
                return self.reply(404, {"error": tr("not_found")})

            def act():
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                # Any file may be picked as the Google key, so the data is not always an object.
                view = (data.get("tab", ""), data.get("period", "")) if isinstance(data, dict) else ("", "")
                return self.actions[self.path](self, data, view)

            self.answer(act)

    return Handler


# The page, with the texts put in. In the packed app the file is unpacked next to the code.
PAGE = Path(__file__).with_name("page.html").read_text(encoding="utf-8").replace(
    "__TEXTS__", json.dumps({lang: texts["page"] for lang, texts in TEXTS.items()}, ensure_ascii=False))


def show_error(text):
    """Without a console a message box is the only way to say that the app didn't start."""
    if sys.platform == "win32" and sys.stderr is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Gmail Cleanup", 0x10)
    else:
        log(text)


def main():
    global language
    app = App()
    language = app.settings["lang"]
    parser = ArgumentParser(description=tr("about"))
    parser.add_argument("--port", type=int, default=0, help=tr("help_port"))
    parser.add_argument("--no-browser", action="store_true", help=tr("help_no_browser"))
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    token = token_urlsafe(24)
    server = LocalServer(("127.0.0.1", args.port), make_handler(app, token))
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"
    print(tr("started", url), flush=True)
    if not args.no_browser:
        Thread(target=server.stop_when_closed, args=(app,), daemon=True).start()
        if not open_browser(url):
            Thread(target=show_error, args=(tr("no_browser", url),), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        show_error(f"{type(error).__name__}: {error}")
        sys.exit(1)
