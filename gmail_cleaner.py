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
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import EmailMessage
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

IMAP_HOST = "imap.gmail.com"
SMTP_HOST = "smtp.gmail.com"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SCOPE = "https://mail.google.com/"
HERE = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent  # frozen: packed as .exe
CLIENT_FILE = HERE / "google_client.json"
SETTINGS_FILE = HERE / "settings.json"  # language and period
RETRY_PAUSES = (0.3, 2)  # seconds to wait before each retry
FETCH_BATCH = 400
SCAN_CONNECTIONS = 4  # Gmail allows up to 15
IDLE_LIMIT = 120  # reconnect after this many idle seconds
MOVE_BATCH = 400
BODY_LIMIT = 4_000_000  # read only the start, to skip heavy attachments
# Emails come from strangers, so these limits keep a hostile one from freezing the app.
HEADER_LIMIT = 10_000  # characters of a subject or a name
PICTURES_LIMIT = 30_000_000  # characters of inline pictures in one email
LINKS_LIMIT = 2000  # links of one email to look through
LETTERS_LIMIT = 20  # unsubscribe emails to one sender at a time

# The list of email IDs arrives as one line, which exceeds the default limit in large mailboxes.
imaplib._MAXLINE = 50_000_000

# People write from these domains, so emails are grouped by address rather than by domain.
PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "yandex.ru", "ya.ru", "yandex.com", "yandex.by", "yandex.kz",
    "mail.ru", "bk.ru", "list.ru", "inbox.ru", "internet.ru", "rambler.ru", "ukr.net", "i.ua",
    "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "icloud.com", "me.com",
    "proton.me", "protonmail.com", "gmx.com", "gmx.de", "web.de", "aol.com",
}
SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "msk", "spb", "in", "kiev", "gob"}

PERIODS = {"": None, "30": 30, "365": 365, "1095": 1095}  # how many days to look back
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
TABS = ("promotions", "social", "updates", "forums")  # Gmail tabs, the rest is "primary"
FOLDER_LIMITS = (1000, 2000, 5000, 10000)  # the limits offered in Gmail settings


NO_ADDRESS = "?"  # key for emails without a sender

language = "en"  # interface language: "en" or "ru"
RUSSIAN = {
    "Enter your email address and app password.": "Введите адрес почты и пароль приложения.",
    "The address or password contains non-Latin characters. Check your keyboard layout.":
        "В адресе или пароле есть нелатинские символы. Проверьте раскладку.",
    "Gmail rejected the sign-in. You need a 16-character app password, not your regular password. Gmail said: {}":
        "Gmail не принял вход. Нужен именно 16-значный пароль приложения, а не обычный пароль от почты. Ответ Gmail: {}",
    "Google did not grant access to your mail. Sign in again and allow access to Gmail.":
        "Google не дал доступ к почте. Войдите ещё раз и разрешите доступ к Gmail.",
    "Google did not share your email address. Try signing in again.":
        "Google не сообщил адрес почты. Попробуйте войти ещё раз.",
    "Gmail rejected the Google sign-in. Gmail said: {}": "Gmail не принял вход через Google. Ответ Gmail: {}",
    "Your Google sign-in has expired. Sign in again.": "Вход через Google устарел. Войдите ещё раз.",
    "Google did not recognize the app. Check the Client ID and Client secret in the sign-in setup.":
        "Google не узнал программу. Проверьте Client ID и Client secret в настройке входа.",
    "Google returned an error: {}": "Google вернул ошибку: {}",
    "Can't reach Google. Check your internet connection or VPN and try again.":
        "Нет связи с Google. Проверьте интернет или VPN и попробуйте снова.",
    "That's not the right file. Choose the JSON downloaded from Google Cloud.":
        "Это не тот файл. Нужен JSON, скачанный из Google Cloud.",
    "This client was created for a website. Create a new one with the type Desktop app.":
        "Этот клиент создан для сайта. Создайте новый с типом Desktop app.",
    "The Client ID must end with .apps.googleusercontent.com":
        "Client ID должен заканчиваться на .apps.googleusercontent.com",
    "Can't see the All Mail and Trash folders. In Gmail, open Settings → Labels and turn on \"Show in IMAP\" for both.":
        "Не видно папок «Вся почта» и «Корзина». В Gmail откройте Настройки → Ярлыки и включите для них «Показывать в IMAP».",
    "Gmail returned an error: {}": "Gmail вернул ошибку: {}",
    "This email is no longer in your mailbox.": "Этого письма уже нет в почте.",
    "Can't see the Spam folder. In Gmail, open Settings → Labels and turn on \"Show in IMAP\" for it.":
        "Не видно папки «Спам». В Gmail откройте Настройки → Ярлыки и включите для неё «Показывать в IMAP».",
    "Gmail has renumbered your emails. Sign out and sign in again.":
        "Gmail поменял нумерацию писем. Выйдите и войдите снова.",
    "Set up Google sign-in first.": "Сначала настройте вход через Google.",
    "Unknown period.": "Неизвестный период.",
    "Google sign-in was cancelled.": "Вход через Google отменён.",
    "Google did not complete the sign-in: {}": "Google не выполнил вход: {}",
    "Your mail is already being read.": "Проверка уже идёт.",
    "This email is no longer in the list.": "Этого письма уже нет в списке.",
    "Wait until your mail has been read.": "Сначала дождитесь конца проверки.",
    "Gmail did not move the emails. Try again in a moment.":
        "Gmail не перенёс письма. Попробуйте ещё раз чуть позже.",
    "Can't reach Gmail. Check your internet connection, VPN or antivirus and try again.":
        "Нет связи с Gmail. Проверьте интернет, VPN или антивирус и попробуйте снова.",
    "Something went wrong: {}": "Что-то пошло не так: {}",
    "Open the page using the link in the program window.": "Откройте страницу по ссылке из окна программы.",
    "Not found": "Не найдено",
    "failed, trying again: {}": "сбой, пробую ещё раз: {}",
    "The app is open at: {}\nTo stop, close this window or press Ctrl+C.":
        "Страница программы: {}\nЧтобы закончить, закройте это окно или нажмите Ctrl+C.",
    "page port (any free port by default)": "порт страницы (по умолчанию любой свободный)",
    "don't open the browser, just show the link": "не открывать браузер, только показать ссылку",
    "Clean mailing lists out of Gmail": "Уборка Gmail от рассылок",
}


def tr(text, *details):
    """Text in the chosen language. Details replace {}."""
    if language == "ru":
        text = RUSSIAN.get(text, text)
    return text.format(*details) if details else text


class UserError(Exception):
    """An error to show to the user. Its language is chosen when the text is shown."""

    def __init__(self, text, *details):
        super().__init__(text, *details)
        self.text, self.details = text, details

    def __str__(self):
        return tr(self.text, *self.details)


class GmailError(UserError):
    """A Google failure that often goes away when the request is repeated."""


TEMPORARY = (GmailError, imaplib.IMAP4.abort, OSError)  # abort: Gmail dropped the connection


# ---------- parsing emails ----------

def decode_bytes(data, charset=None):
    for name in (charset, "utf-8", "cp1251"):
        if not name or name == "unknown-8bit":
            continue
        try:
            if lookup(name).name in ("punycode", "idna"):  # not for emails, and very slow on long text
                continue
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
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
    name, addr = parseaddr(" ".join((raw or "").split()))
    if "@" not in addr:
        found = re.search(r"(?<![\w.+=-])[\w.+=-]+@[\w.-]+", raw or "")
        addr = found.group(0) if found else ""
    addr = decode_bytes(addr[:HEADER_LIMIT].encode("utf-8", "surrogateescape"))
    return decode_text(name), TURN_TEXT.sub("", addr).lower()


def service_key(addr):
    """news@mail.example.com -> example.com, but test@gmail.com -> test@gmail.com."""
    if "@" not in addr:
        return NO_ADDRESS
    domain = addr.rsplit("@", 1)[1].strip(".")
    if domain in PERSONAL_DOMAINS:
        return addr
    labels = domain.split(".")
    keep = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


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
    got = re.search(rb'INTERNALDATE "[^"]+"', meta)  # arrival time: the date in the email itself can be faked
    got = got and imaplib.Internaldate2tuple(got.group(0))
    got = int(time.mktime(got)) if got else 0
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
        "bulk": "list-unsubscribe" in raw or "list-id" in raw,
    }


def parse_body(raw):
    """Get the text to show, the inline pictures and the attachment names."""
    html = text = None
    pictures, files = {}, []
    for part in message_from_bytes(raw).walk():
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
        page.feed(body["html"])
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
            raise UserError("Enter your email address and app password.")

    def imap(self, conn):
        try:
            conn.login(self.address, self.password)
        except UnicodeEncodeError:
            raise UserError("The address or password contains non-Latin characters. Check your keyboard layout.")
        except imaplib.IMAP4.abort:
            raise  # a dropped connection, not a wrong password
        except imaplib.IMAP4.error as exc:
            raise UserError("Gmail rejected the sign-in. You need a 16-character app password, not your regular "
                            "password. Gmail said: {}", server_text(exc))

    def smtp(self, conn):
        conn.login(self.address, self.password)


class GoogleLogin:
    """Sign-in with Google (OAuth 2.0): the app gets a temporary key and never sees the password."""

    def __init__(self, client, answer, address):
        if GMAIL_SCOPE not in answer.get("scope", "").split():
            raise UserError("Google did not grant access to your mail. Sign in again and allow access to Gmail.")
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
            raise GmailError("Gmail rejected the Google sign-in. Gmail said: {}", server_text(exc))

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
        raise UserError("Google did not share your email address. Try signing in again.")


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
            raise UserError("Your Google sign-in has expired. Sign in again.")
        if code in ("invalid_client", "unauthorized_client") or "client_secret" in details.get("error_description", ""):
            raise UserError("Google did not recognize the app. Check the Client ID and Client secret in the sign-in "
                            "setup.")
        kind = GmailError if exc.code >= 500 else UserError
        raise kind("Google returned an error: {}", details.get("error_description") or code or exc.code)
    except URLError:
        raise GmailError("Can't reach Google. Check your internet connection or VPN and try again.")


def load_client():
    try:
        return check_client(json.loads(CLIENT_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError, UserError):
        return None


def check_client(data):
    """Accept the whole file from Google Cloud or just a Client ID and Client secret."""
    if not isinstance(data, dict):
        raise UserError("That's not the right file. Choose the JSON downloaded from Google Cloud.")
    if "web" in data:
        raise UserError("This client was created for a website. Create a new one with the type Desktop app.")
    data = data.get("installed", data)
    client_id = str(data.get("client_id") or "").strip()
    secret = str(data.get("client_secret") or "").strip()
    if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id, re.ASCII):
        raise UserError("The Client ID must end with .apps.googleusercontent.com")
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
                raise UserError("Can't see the All Mail and Trash folders. In Gmail, open Settings → Labels and turn "
                                "on \"Show in IMAP\" for both.")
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
            raise GmailError("Gmail returned an error: {}", server_text(data[0] if data else status))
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
                message = parse_message(part[0] + b" " + tail, part[1])
                if message:
                    yield message

    def fetch_body(self, uid):
        """The whole email. PEEK keeps it unread in Gmail."""
        for part in self._ok(self.conn.uid("FETCH", str(uid), f"(UID BODY.PEEK[]<0.{BODY_LIMIT}>)")):
            if isinstance(part, tuple):
                return part[1]
        raise UserError("This email is no longer in your mailbox.")

    def move(self, uids, place):
        """Move emails to Trash or Spam and return the IDs of those that really moved."""
        if not self.folders[place]:
            raise UserError("Can't see the Spam folder. In Gmail, open Settings → Labels and turn on \"Show in "
                            "IMAP\" for it.")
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
                    raise UserError("Gmail has renumbered your emails. Sign out and sign in again.")
                return action(self.box)
            except TEMPORARY as exc:
                self.close(broken=True)
                if pause is None:
                    raise
                log(tr("failed, trying again: {}", f"{type(exc).__name__}: {exc}"))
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
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {"lang": saved["lang"] if saved.get("lang") in ("ru", "en") else "en",
            "period": saved["period"] if saved.get("period") in PERIODS else "365"}


def in_view(tab="", period=""):
    """A test: is the email in the chosen tab and period?"""
    days = PERIODS.get(period)
    since = time.time() - days * 86400 if days else 0
    # Emails without a date are always shown, so they don't get lost.
    return lambda m: tab in ("", m["tab"]) and (m["got"] or m["date"] or since) >= since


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
        try:
            SETTINGS_FILE.write_text(json.dumps(self.settings), encoding="utf-8")
        except OSError as exc:
            log(f"{SETTINGS_FILE.name}: {exc}")  # no harm: the choice is forgotten on exit

    def set_language(self, lang):
        global language
        language = "ru" if lang == "ru" else "en"
        self.save_settings(lang=language)

    def save_client(self, data):
        client = check_client(data)
        CLIENT_FILE.write_text(json.dumps(client, indent=2), encoding="utf-8")
        self.client = client

    def google_url(self, redirect, address="", account=""):
        """The Google page where the user grants access.

        The address is requested first and mail access second. If both are requested at once,
        Google shows an unticked box that is easy to miss, and the sign-in fails."""
        if not self.client:
            raise UserError("Set up Google sign-in first.")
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
                    raise UserError("Google sign-in was cancelled.")
                raise UserError("Google did not complete the sign-in: {}", error or "?")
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
            raise UserError("Unknown period.")
        with self.lock:
            if self.phase == "scanning":
                raise UserError("Your mail is already being read.")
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
            raise UserError("Unknown period.")
        with self.trash_lock, self.lock:
            if self.phase != "ready":
                raise UserError("Wait until your mail has been read.")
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
            messages = []
            if self.phase == "ready":
                messages = list(filter(in_view("", period), self.messages.values()))
                self.failure = None  # reporting an error once is enough
        result["tabs"] = Counter(m["tab"] for m in messages)
        groups = {}
        for message in messages:
            if tab in ("", message["tab"]):
                groups.setdefault(message["key"], []).append(message)
        result["services"] = [self._summary(key, group) for key, group in groups.items()]
        return result

    def _unsubscribe_targets(self, group):
        """The latest email with a way to unsubscribe from each address: old links expire."""
        targets = {}
        for message in sorted(group, key=lambda m: m["date"]):
            if message["unsub"]["link"] or message["unsub"]["mail"]:
                targets[message["addr"]] = message
        return targets

    def _summary(self, key, group):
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
            "bulk": sum(m["bulk"] for m in group) * 2 >= len(group),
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
                raise UserError("This email is no longer in the list.")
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
                    raise UserError("Wait until your mail has been read.")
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
                    raise GmailError("Gmail did not move the emails. Try again in a moment.")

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
                    raise UserError("Wait until your mail has been read.")
                for message in self.messages.values():
                    if message["key"] in keys and shown(message):
                        groups.setdefault(message["key"], []).append(message)
            targets = [m for group in groups.values()
                       for addr, m in self._unsubscribe_targets(group).items()
                       if addr not in self.unsubscribed]
            status = {}
            quick = [m for m in targets if m["unsub"]["oneclick"]]
            with ThreadPoolExecutor(8) as pool:
                for message, ok in zip(quick, pool.map(lambda m: post_one_click(m["unsub"]["link"]), quick)):
                    if ok:
                        status[message["addr"]] = "done"
            letters, written = {}, Counter()
            for message in targets:
                if (message["addr"] not in status and message["unsub"]["mail"]
                        and written[message["key"]] < LETTERS_LIMIT):
                    try:
                        letter = unsubscribe_mail(message["unsub"]["mail"], self.address)
                    except ValueError:  # one broken header must not stop the rest
                        letter = None
                    if letter:
                        letters[message["addr"]] = letter
                        written[message["key"]] += 1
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
                    raise UserError("Wait until your mail has been read.")
                self.phase, self.messages, self.login, self.failure, self.loaded = "login", {}, None, None, 0
            self._close_mover()
        with self.reader_lock:
            self._close_reader()


def explain(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, (gaierror, TimeoutError, ConnectionError, SSLError, imaplib.IMAP4.abort)):
        return tr("Can't reach Gmail. Check your internet connection, VPN or antivirus and try again.")
    return tr("Something went wrong: {}", f"{type(exc).__name__}: {exc}")


# ---------- local page ----------

class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows the default lets another program listen on the same port and receive our requests.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self):
        if sys.platform == "win32":
            self.socket.setsockopt(SOL_SOCKET, ~SO_REUSEADDR, 1)  # SO_EXCLUSIVEADDRUSE
        super().server_bind()


def make_handler(app, token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body, content_type="application/json; charset=utf-8", extra=()):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode("utf-8", "replace")
            self.send_response(status)
            for name, value in (("Content-Type", content_type), ("Content-Length", str(len(body))),
                                ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"),
                                ("X-Content-Type-Options", "nosniff"),
                                ("X-DNS-Prefetch-Control", "off"), *extra):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

        def allowed(self, given):
            # Other websites don't know the token, so they can't control the mailbox.
            return self.local() and compare_digest((given or "").encode(), token.encode())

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
                page = PAGE.replace("__NONCE__", nonce).replace("__LANG__", app.settings["lang"])
                return self.reply(200, page.encode(), "text/html; charset=utf-8",
                                  [("Content-Security-Policy", policy)])
            if url.path == "/oauth" and self.local():
                state, code, error = (query.get(x, [""])[0] for x in ("state", "code", "error"))
                following = app.google_return(state, code, error, self.redirect_uri())
                if following is not None:
                    return self.reply(302, b"", extra=[("Location", following or f"/?t={token}")])
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("Open the page using the link in the program window.")})
            view = query.get("tab", [""])[0], query.get("period", [""])[0]
            if url.path == "/api/state":
                return self.reply(200, app.state(view[0]))
            if url.path == "/api/messages":
                return self.reply(200, app.list_messages(query.get("key", [""])[0], *view))
            if url.path == "/api/search":
                return self.reply(200, app.search_subjects(query.get("q", [""])[0], *view))
            if url.path == "/api/message":
                try:
                    return self.reply(200, app.read_message(int(query.get("uid", ["0"])[0])))
                except Exception as exc:
                    log(f"{url.path}: {type(exc).__name__}: {exc}")
                    return self.reply(400, {"error": explain(exc)})
            self.reply(404, {"error": tr("Not found")})

        actions = {
            "/api/login": lambda self, data, view: app.start_scan(PasswordLogin(data["address"], data["password"])),
            "/api/google": lambda self, data, view: {"url": app.google_url(self.redirect_uri())},
            "/api/client": lambda self, data, view: app.save_client(data),
            "/api/lang": lambda self, data, view: app.set_language(data["lang"]),
            "/api/period": lambda self, data, view: app.set_period(data["period"]),
            "/api/trash": lambda self, data, view: app.move(data.get("uids", []), data.get("keys", []), "trash", *view),
            "/api/spam": lambda self, data, view: app.move(data.get("uids", []), data.get("keys", []), "spam", *view),
            "/api/find": lambda self, data, view: {"link": app.find_link(data["key"])},
            "/api/unsubscribe": lambda self, data, view: app.unsubscribe(data.get("keys", []), *view),
            "/api/logout": lambda self, data, view: app.logout(),
        }

        def do_POST(self):
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("Open the page using the link in the program window.")})
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                action = self.actions.get(self.path)
                if not action:
                    return self.reply(404, {"error": tr("Not found")})
                # Any file may be picked as the Google key, so the data is not always an object.
                view = (data.get("tab", ""), data.get("period", "")) if isinstance(data, dict) else ("", "")
                result = action(self, data, view)
                self.reply(200, {} if result is None else result)
            except Exception as exc:
                log(f"{self.path}: {type(exc).__name__}: {exc}")
                self.reply(400, {"error": explain(exc)})

    return Handler


PAGE = r"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Gmail</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{color-scheme:light dark;--bg:light-dark(#e8efeb,#0e1412);--card:light-dark(#fff,#18201d);--sunk:light-dark(#f2f6f4,#212b27);
--ink:light-dark(#14231d,#e5ede9);--dim:light-dark(#56655e,#9aaaa3);--line:light-dark(#dce5e0,#2c3833);
--accent:light-dark(#0a7352,#62d0a8);--deep:light-dark(#085c42,#7fe0bc);--on:light-dark(#fff,#08211a);--pick:light-dark(#e3f3eb,#1d352c);
--bad:light-dark(#b3321f,#ff9a86);--warn:light-dark(#fff1cf,#3a3017);
--lift:0 1px 2px light-dark(#14231d14,#0006),0 10px 30px -12px light-dark(#14231d26,#0009);--r:16px}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 "Segoe UI Variable Text","Segoe UI",system-ui,sans-serif}
button,input,select{font:inherit;color:inherit}
button{border:1px solid var(--line);background:var(--card);border-radius:10px;padding:8px 15px;cursor:pointer;font-weight:600;
white-space:nowrap;transition:background .12s,border-color .12s}
button:hover{border-color:var(--accent);background:var(--pick)}button:active{transform:translateY(1px)}
.main{background:var(--accent);color:var(--on);border-color:var(--accent)}.main:hover{background:var(--deep);border-color:var(--deep)}
button:disabled,button:disabled:hover{background:var(--sunk);border-color:transparent;color:light-dark(#8b9891,#66756e);cursor:default;transform:none}
.quiet{background:none;border-color:transparent;color:var(--dim)}
input[type=text],input[type=email],input[type=password],input[type=search],input[type=file],select{background-color:var(--sunk);
border:1px solid transparent;border-radius:10px;padding:9px 12px;width:100%;transition:border-color .12s}
input:hover,select:hover{border-color:var(--line)}input::placeholder{color:var(--dim);opacity:1}
input[type=search]{padding-left:36px;background-repeat:no-repeat;background-position:12px 50%;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='16' height='16' fill='none' stroke='%237a8a82' stroke-width='1.8' stroke-linecap='round'%3E%3Ccircle cx='7' cy='7' r='5'/%3E%3Cpath d='m11 11 3.5 3.5'/%3E%3C/svg%3E")}
select{appearance:none;padding-right:32px;cursor:pointer;background-repeat:no-repeat;background-position:right 11px top 50%;background-image:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' fill='none' stroke='%237a8a82' stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m1.5 1.5 4.5 4.5 4.5-4.5'/%3E%3C/svg%3E")}
option{background:var(--card);color:var(--ink)}
input[type=checkbox]{appearance:none;position:relative;z-index:1;width:20px;height:20px;margin:0;flex:none;cursor:pointer;
border:1.5px solid light-dark(#9fb0a8,#5d6d66);border-radius:6px;background:var(--card);display:grid;place-items:center}
input[type=checkbox]::before{content:"";position:absolute;inset:-11px}
input[type=checkbox]::after{content:"";width:10px;height:5px;margin-top:-3px;border:solid var(--on);border-width:0 0 2px 2px;transform:rotate(-45deg);opacity:0}
input[type=checkbox]:hover{border-color:var(--accent)}
input[type=checkbox]:checked,input[type=checkbox]:indeterminate{background:var(--accent);border-color:var(--accent)}
input[type=checkbox]:checked::after{opacity:1}
input[type=checkbox]:indeterminate::after{opacity:1;height:0;margin:0;border-width:0 0 2px;transform:none}
input[type=checkbox]:disabled{opacity:.4;cursor:default}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
a{color:var(--accent)}.dim{color:var(--dim)}.err{color:var(--bad)}.err:empty{display:none}.num{font-variant-numeric:tabular-nums}
h1{font-size:28px;line-height:1.2;letter-spacing:-.02em;margin:0 0 10px}h2{font-size:20px;line-height:1.3;letter-spacing:-.01em;margin:0;overflow-wrap:anywhere}
.logo{display:block;flex:none;width:34px;height:34px}

#login,#scan{width:min(460px,100% - 32px);margin:9vh auto 40px;background:var(--card);border-radius:24px;box-shadow:var(--lift);padding:34px}
.top{display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:20px}.top .logo{width:56px;height:56px}
.lang{display:inline-flex;flex:none;padding:3px;border-radius:10px;background:light-dark(#14231d12,#ffffff14)}
.lang button{border:0;background:none;padding:4px 10px;border-radius:7px;font-size:13px;color:var(--dim)}
.lang button:hover{color:var(--ink)}.lang button[aria-pressed=true]{background:var(--card);color:var(--ink);box-shadow:0 1px 2px #0003}
#login p{margin:0 0 14px}
label.f{display:block;margin-top:16px;font-weight:600}label.f>*{margin-top:6px;font-weight:400}
#google,.wide{width:100%;margin-top:18px;padding:12px}#google{display:flex;align-items:center;justify-content:center;gap:11px;font-size:16px;margin-bottom:14px}
#google svg{width:26px;height:26px;padding:5px;background:#fff;border-radius:50%}
details{border-top:1px solid var(--line);padding:14px 0}details:last-of-type{padding-bottom:0}details[open]{padding-bottom:20px}
summary{cursor:pointer;font-weight:600;border-radius:6px}summary:hover{color:var(--accent)}li{margin:7px 0}ol{padding-left:22px;margin:14px 0}#login details p{margin:14px 0 0}
progress{appearance:none;display:block;width:100%;height:12px;border:0;border-radius:6px;overflow:hidden;background:var(--sunk);margin:22px 0 14px}
progress::-webkit-progress-bar{background:var(--sunk)}progress::-webkit-progress-value{background:var(--accent);border-radius:6px;transition:width .3s}
progress::-moz-progress-bar{background:var(--accent);border-radius:6px}
progress:indeterminate::-webkit-progress-bar{background:linear-gradient(90deg,transparent,var(--accent),transparent) 0/40% 100% no-repeat;animation:run 1.3s ease-in-out infinite}
@keyframes run{from{background-position:-70% 0}to{background-position:170% 0}}#scan p{margin:0}

#app{display:flex;flex-direction:column;gap:12px;height:100vh;padding:14px 18px 18px}
header{display:flex;gap:11px;align-items:center}header b{font-size:19px;letter-spacing:-.01em}#who{margin-left:auto;overflow:hidden;text-overflow:ellipsis}
#limit{padding:12px 18px;background:var(--warn);border-radius:12px}
#filter{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center}#filter select{width:auto;margin-left:auto;background-color:var(--card)}
#tabs{display:flex;flex-wrap:wrap;gap:6px}
.chip{border-color:transparent;background:none;border-radius:99px;padding:6px 14px;color:var(--dim)}.chip span{font-weight:400;margin-left:4px}
.chip:hover{background:var(--card);border-color:transparent;color:var(--ink)}
.chip[aria-pressed=true]{background:var(--ink);color:var(--bg)}
#panes{display:grid;grid-template-columns:minmax(350px,2fr) 3fr;gap:14px;flex:1;min-height:0}
.pane{display:flex;flex-direction:column;min-height:0;min-width:0;background:var(--card);border-radius:var(--r);box-shadow:var(--lift);overflow:hidden}
.bar{padding:14px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
.list+.bar{border-top:1px solid var(--line)}#tools{padding-top:0}#tools+.list,.bar+.list{border-top:1px solid var(--line)}
.bar select{width:auto;flex:1}.bar label{display:flex;gap:9px;align-items:center;cursor:pointer;padding:4px}
#find{flex:1 0 100%}#findMsg{flex:1;min-width:130px}
.hit{color:var(--accent)}.list{overflow:auto;flex:1;min-height:0;padding:6px;scrollbar-width:thin;scrollbar-color:light-dark(#b9c8c1,#43524b) transparent}.grow{flex:1;min-width:0}
.row{position:relative;display:flex;gap:13px;align-items:center;padding:8px 10px;border-radius:11px}
.row:hover{background:var(--sunk)}.row.on{background:var(--pick)}
.svc,.subj{border:0;background:none!important;padding:0;text-align:left;font-weight:400;flex:1;min-width:0;transform:none!important}
.subj{width:100%}.svc::after,.subj::after{content:"";position:absolute;inset:0;border-radius:11px}
.svc:focus-visible,.subj:focus-visible{outline:0}.svc:focus-visible::after,.subj:focus-visible::after{outline:2px solid var(--accent);outline-offset:-2px}
.ava{flex:none;width:38px;height:38px;border-radius:12px;display:grid;place-items:center;font-size:17px;font-weight:600;
background:light-dark(oklch(.92 .055 var(--h)),oklch(.36 .06 var(--h)));color:light-dark(oklch(.42 .11 var(--h)),oklch(.88 .07 var(--h)))}
.share{display:block;height:4px;border-radius:2px;margin-top:4px;min-width:4px;background:light-dark(#8fc9b1,#3c7d66)}
.cut{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}.small{font-size:13px}
.right{text-align:right;flex:none}.big{font-size:18px;font-weight:600;display:block}
.tag{font-size:12px;border-radius:99px;padding:1px 8px;background:var(--sunk);color:var(--dim);margin-left:7px;font-weight:400}
.row:hover .tag,.row.on .tag{background:var(--card)}.tag.ok{background:var(--pick);color:var(--accent)}
.new{font-weight:600}.subj.new::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:var(--accent);margin-right:8px;vertical-align:1px}
.empty{padding:48px 24px;text-align:center;color:var(--dim)}#noService{margin:auto;max-width:330px}#noService .logo{width:76px;height:76px;margin:0 auto 16px;opacity:.3}
.end{height:1px}
#reader{display:flex;flex-direction:column;flex:1;min-height:0}#reader .bar+.bar{padding-top:0}#mail{flex:1;border:0;border-top:1px solid var(--line);width:100%;min-height:50vh;background:#fff}
#pickedText{flex:1 1 115px;line-height:1.3;white-space:pre-line}#head .grow{flex:1 1 220px}#siteUnsub{overflow-wrap:anywhere}
dialog{border:0;border-radius:20px;box-shadow:0 24px 70px -12px #0007;background:var(--card);color:var(--ink);width:min(440px,100% - 32px);padding:28px}
dialog p{margin:12px 0 0}dialog::backdrop{background:light-dark(#14231d66,#000a)}dialog div{display:flex;gap:10px;justify-content:flex-end;margin-top:26px}
#reportList{max-height:45vh;overflow:auto;padding-left:20px;margin:12px 0 0}#reportList li{margin:7px 0;overflow-wrap:anywhere}
#toast{position:fixed;z-index:2;left:50%;bottom:92px;transform:translateX(-50%);background:var(--ink);color:var(--bg);padding:12px 20px;border-radius:12px;max-width:90vw;box-shadow:var(--lift)}
@media(prefers-reduced-motion:no-preference){dialog[open],#toast{animation:rise .18s ease-out}@keyframes rise{from{opacity:0;translate:0 10px}}}
@media(prefers-reduced-motion:reduce){*,::before,::after{transition:none!important}progress::-webkit-progress-bar{animation-duration:6s!important}}
@media(max-width:800px){#app{height:auto;min-height:100vh;padding:12px}#panes{grid-template-columns:minmax(0,1fr);grid-template-rows:74vh auto}#panes>.pane+.pane{min-height:60vh}
#totals{display:none}#tabs{width:100%;flex-wrap:nowrap;overflow:auto;scrollbar-width:none}.chip{flex:none}#who{display:none}header .lang{margin-left:auto}#login,#scan{margin-top:16px;padding:24px}}
</style></head><body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><symbol id="mark" viewBox="0 0 34 34"><rect width="34" height="34" rx="10" fill="var(--accent)"/>
<path d="M8 12.5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H10a2 2 0 0 1-2-2z" fill="var(--on)"/><path d="m12.5 16.8 3.3 3.2 6-6" fill="none" stroke="var(--accent)" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/></symbol></svg>

<main id="login" hidden>
  <div class="top"><svg class="logo" viewBox="0 0 34 34" aria-hidden="true"><use href="#mark"/></svg><span class="lang"></span></div>
  <h1 data-t="title"></h1>
  <p class="dim" data-t="intro"></p>
  <p id="loginErr" class="err" role="alert"></p>
  <button class="main" id="google"><svg viewBox="0 0 48 48" aria-hidden="true"><path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z"/><path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z"/><path fill="#FBBC05" d="M10.53 28.59a14.5 14.5 0 0 1 0-9.18l-7.98-6.19a24 24 0 0 0 0 21.56l7.98-6.19z"/><path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z"/></svg><span data-t="google"></span></button>
  <p id="warn" class="dim small" data-t="warn" hidden></p>
  <details id="setup"><summary data-t="setup"></summary>
    <p class="small dim" data-t="setupWhy"></p>
    <ol><li data-t="step1"></li><li data-t="step2"></li><li data-t="step3"></li><li data-t="step4"></li><li data-t="step5"></li></ol>
    <label class="f"><span data-t="jsonFile"></span><input type="file" id="clientFile" accept=".json,application/json"></label>
    <form id="clientForm">
      <label class="f"><span data-t="orId"></span><input type="text" id="clientId" required autocomplete="off" spellcheck="false"></label>
      <label class="f">Client secret<input type="password" id="clientSecret" autocomplete="off"></label>
      <button class="wide" data-t="save"></button>
    </form>
  </details>
  <details><summary data-t="passLogin"></summary>
    <form id="passForm">
      <label class="f"><span data-t="address"></span><input type="email" id="address" required autocomplete="off"></label>
      <label class="f"><span data-t="password"></span><input type="password" id="password" required autocomplete="off"></label>
      <button class="wide" data-t="signIn"></button>
    </form>
    <p class="small dim" data-t="passNote"></p>
  </details>
</main>

<div id="scan" hidden><div class="top"><svg class="logo" viewBox="0 0 34 34" aria-hidden="true"><use href="#mark"/></svg><span class="lang"></span></div>
  <h1 data-t="reading"></h1><progress id="bar"></progress><p id="scanText" class="dim num" role="status"></p></div>

<div id="app" hidden>
  <header><svg class="logo" viewBox="0 0 34 34" aria-hidden="true"><use href="#mark"/></svg><b data-t="title"></b><span id="totals" class="dim num"></span><span id="who" class="dim"></span><span class="lang"></span><button id="logout" class="quiet" data-t="logout"></button></header>
  <div id="limit" role="status" hidden></div>
  <div id="filter"><div id="tabs" role="group" data-a="tabs"></div>
    <select id="period" data-a="period"><option value="30" data-t="p30"></option><option value="365" data-t="p365"></option><option value="1095" data-t="p1095"></option><option value="" data-t="pAll"></option></select></div>
  <div id="panes">
  <section class="pane" data-a="senders">
    <div class="bar"><input type="search" id="find" data-p="find">
      <select id="sort" data-a="sort"><option value="count" data-t="byCount"></option><option value="unread" data-t="byUnread"></option>
      <option value="size" data-t="bySize"></option><option value="last" data-t="byLast"></option></select>
      <label><input type="checkbox" id="onlyBulk"><span data-t="onlyBulk"></span></label></div>
    <div class="list" id="services"></div>
    <div class="bar"><span class="dim" id="pickedText"></span><button id="unsubServices" data-t="unsub"></button><button id="spamServices" data-t="toSpam"></button><button id="trashServices" class="main" data-t="toTrash"></button></div>
  </section>
  <section class="pane" data-a="emails">
    <div class="empty" id="noService"><svg class="logo" viewBox="0 0 34 34" aria-hidden="true"><use href="#mark"/></svg><span data-t="pickSender"></span></div>
    <div class="bar" id="head" hidden><div class="grow"><h2 id="title"></h2><span class="dim small" id="sub"></span></div>
      <span class="dim small" id="noUnsub"></span><a id="siteUnsub" target="_blank" rel="noreferrer noopener" hidden></a><button id="unsub"></button><button id="spamOne" data-t="toSpam"></button></div>
    <div class="bar" id="tools" hidden><label><input type="checkbox" id="all"><span data-t="all"></span></label>
      <input type="search" id="findMsg" data-p="findMsg"></div>
    <div class="list" id="messages"></div>
    <div id="reader" hidden>
      <div class="bar"><button id="back" class="quiet" data-t="back"></button><span class="grow"></span><button id="pics" data-t="pictures" hidden></button>
        <a id="inGmail" target="_blank" rel="noreferrer noopener" data-t="inGmail"></a><button id="trashOne" class="main" data-t="toTrash"></button></div>
      <div class="bar"><div class="grow"><h2 id="mailSubject"></h2><span class="dim small" id="mailInfo"></span><div class="small" id="mailFiles"></div></div></div>
      <div class="empty" id="mailWait" role="status"></div>
    </div>
    <div class="bar" id="foot" hidden><span class="grow dim" id="msgText"></span><button id="trashMessages" class="main" data-t="toTrash"></button></div>
  </section></div>
</div>

<dialog id="ask"><h2 id="askTitle"></h2><p id="askText"></p><div><button id="no" data-t="cancel"></button><button id="yes" class="main"></button></div></dialog>
<dialog id="report"><h2 data-t="report"></h2><p id="reportText"></p><ul id="reportList"></ul><div><button id="reportClose" class="main" data-t="ok"></button></div></dialog>
<div id="toast" role="status" hidden></div>

<script nonce="__NONCE__">
const $=id=>document.getElementById(id), token=new URLSearchParams(location.search).get("t");
// All page texts in both languages. Email content never gets here, so the texts may contain markup.
const out=(url,text)=>`<a href="${url}" target="_blank" rel="noreferrer noopener">${text}</a>`;
// Formatters are created once: making one for every row is very slow.
const formats={};
const format=()=>formats[lang]??={num:new Intl.NumberFormat(L.locale),date:new Intl.DateTimeFormat(L.locale,{day:"numeric",month:"short",year:"numeric"})};
const num=n=>format().num.format(n);
const ruForm=(n,a,b,c)=>{const d=n%10,h=n%100;return num(n)+" "+(d==1&&h!=11?a:d>1&&d<5&&(h<12||h>14)?b:c)},enForm=(n,a)=>num(n)+" "+a+(n==1?"":"s");
const TEXT={ru:{
  locale:"ru",title:"Уборка Gmail",intro:"Программа покажет, кто заваливает вашу почту, поможет отписаться и убрать лишнее. Она работает на этом компьютере и связывается с Google напрямую.",
  google:"Войти через Google",warn:"Google попросит подтвердить вход, а затем доступ к почте. Если он предупредит, что приложение не проверено, нажмите «Продолжить»: это ваш собственный ключ.",
  setup:"Настроить вход через Google (один раз)",setupWhy:"Google просит у каждой программы ключ. Вы создаёте свой, поэтому доступ к почте есть только у вас.",
  step1:`${out("https://console.cloud.google.com/projectcreate","Создайте проект")} с любым названием, например test. Дальше следите, чтобы вверху страницы был выбран он.`,
  step2:`Откройте ${out("https://console.cloud.google.com/auth/branding","Branding")} и нажмите Get started. Введите название и свою почту, в пункте Audience выберите External и закончите кнопкой Create.`,
  step3:`Откройте ${out("https://console.cloud.google.com/auth/audience","Audience")}, в разделе Test users нажмите Add users и добавьте все адреса Gmail, которые хотите разобрать (до 100).`,
  step4:`Откройте ${out("https://console.cloud.google.com/auth/clients","Clients")}, нажмите Create client, выберите Desktop app, нажмите Create, а затем Download JSON.`,step5:"Выберите скачанный файл здесь.",
  jsonFile:"Файл JSON от Google",orId:"Или вставьте Client ID",save:"Сохранить",passLogin:"Войти с паролем приложения",address:"Адрес Gmail",password:"Пароль приложения",signIn:"Войти",
  passNote:`Пароль из 16 букв создаётся на ${out("https://myaccount.google.com/apppasswords","странице паролей приложений")}. Для этого нужна ${out("https://myaccount.google.com/security","двухэтапная аутентификация")}.`,
  reading:"Читаю почту",logout:"Выйти",tabs:"Вкладка Gmail",period:"За какой период показать письма",p30:"За последний месяц",p365:"За последний год",p1095:"За три года",pAll:"За всё время",
  senders:"Отправители",emails:"Письма",find:"Отправитель или тема",sort:"Сортировка",byCount:"Больше писем",byUnread:"Больше непрочитанных",bySize:"Больше места",byLast:"Сначала новые",onlyBulk:"Только рассылки",
  unsub:"Отписаться",toSpam:"В спам",toTrash:"В корзину",pickSender:"Нажмите на отправителя слева, чтобы увидеть его письма.",all:"Все",findMsg:"Найти по теме",back:"← К списку",pictures:"Показать картинки",inGmail:"Открыть в Gmail",
  cancel:"Отмена",report:"Результат отписки",ok:"Понятно",
  letters:n=>ruForm(n,"письмо","письма","писем"),people:n=>ruForm(n,"отправитель","отправителя","отправителей"),
  size:b=>b<1048576?Math.max(1,Math.round(b/1024))+" КБ":(b/1048576).toFixed(b<1e7?1:0).replace(".",",")+" МБ",noDate:"без даты",noAddress:"без адреса",noSubject:"(без темы)",noName:"без названия",
  closed:"Программа закрыта. Запустите её снова.",connecting:"Подключаюсь к Gmail…",progress:(a,b)=>`Прочитано писем: ${num(a)} из ${num(b)}`,
  tabNames:{"":"Все вкладки",primary:"Несортированные",promotions:"Промоакции",social:"Соцсети",updates:"Оповещения",forums:"Форумы"},
  limit:n=>[`Похоже, Gmail показывает программам только последние ${num(n)} писем, поэтому здесь не вся почта. Откройте `,"настройки пересылки и IMAP",", в пункте «Ограничения размера папки» выберите «Не ограничивать», сохраните и войдите в программу заново."],
  pick:s=>"Выбрать: "+s,unsubSent:"отписка отправлена",bulk:"рассылка",found:n=>"Найдено: "+L.letters(n),unread:n=>num(n)+" непрочит.",nothing:"Ничего не найдено.",noMail:"За этот период писем нет.",
  pickHint:"Отметьте ненужных",unsubDone:"Отписка отправлена",unsubAt:h=>"Отписаться на "+h,site:"сайте",searching:"Ищу ссылку для отписки…",noLink:"Ссылки для отписки нет",
  starred:" · со звёздочкой, не удаляется",loading:"Загружаю письма…",picked:n=>"Выбрано: "+L.letters(n),readHint:"Нажмите на тему, чтобы прочитать письмо",
  opening:"Открываю письмо…",files:f=>"Вложения: "+f+". Скачать их можно в Gmail.",empty:"В письме нет текста.",frame:"Текст письма",
  places:{trash:{ask:n=>`Перенести ${L.letters(n)} в корзину?`,done:"В корзине: ",about:"Gmail хранит корзину 30 дней, до этого письма можно вернуть. "},
    spam:{ask:n=>`Перенести ${L.letters(n)} в спам?`,done:"В спаме: ",about:"Gmail запомнит отправителя, и его новые письма тоже могут попадать в спам. Не делайте так с банком и сервисами, где у вас есть аккаунт. Письма из спама Gmail удаляет через 30 дней. "}},
  moving:"Переношу письма…",failed:n=>". Не удалось перенести: "+num(n),names:(a,n)=>"Отправители: "+a+(n?` и ещё ${n}`:"")+". ",wholeSender:"Уйдут все их письма, а не только найденные. ",keepStars:n=>`Письма со звёздочкой (${num(n)}) останутся.`,
  askUnsub:n=>`Отписаться от рассылок (${num(n)})?`,aboutUnsub:"Программа обратится к сайтам рассылок, а где нужно, отправит письмо с вашего адреса. Не отписывайтесь от незнакомых отправителей: так они узнают, что ваш адрес живой.",
  unsubbing:"Отписываюсь, это может занять минуту…",unsubAlready:"От этих рассылок отписка уже отправлена.",unsubSentTo:(a,b)=>`Запрос отправлен: ${a} из ${b}.`,unsubSlow:" Рассылка может приходить ещё несколько дней.",
  unsubLinks:" Где есть ссылка, откройте её и отпишитесь на сайте.",unsubNoLinks:" Где ссылки нет, поможет кнопка «В спам».",
  needSetup:"Сначала один раз настройте вход: шаги ниже.",saved:"Готово, теперь нажмите «Войти через Google»"
},en:{
  locale:"en-US",title:"Gmail Cleanup",intro:"See who floods your inbox, unsubscribe, and clear out what you don't need. The app runs on this computer and talks to Google directly.",
  google:"Sign in with Google",warn:"Google will ask you to confirm the sign-in, then access to your mail. If it warns that the app isn't verified, choose Continue: it's your own key.",
  setup:"Set up Google sign-in (once)",setupWhy:"Google asks every app for a key. You create your own, so only you have access to your mail.",
  step1:`${out("https://console.cloud.google.com/projectcreate","Create a project")} with any name, for example “test”. Make sure it stays selected at the top of the page in the next steps.`,
  step2:`Open ${out("https://console.cloud.google.com/auth/branding","Branding")} and click Get started. Enter a name and your email, choose External under Audience, and finish with Create.`,
  step3:`Open ${out("https://console.cloud.google.com/auth/audience","Audience")}. Under Test users, click Add users and add every Gmail address you want to clean (up to 100).`,
  step4:`Open ${out("https://console.cloud.google.com/auth/clients","Clients")}, click Create client, choose Desktop app, click Create, then Download JSON.`,step5:"Choose the downloaded file here.",
  jsonFile:"JSON file from Google",orId:"Or paste the Client ID",save:"Save",passLogin:"Sign in with an app password",address:"Gmail address",password:"App password",signIn:"Sign in",
  passNote:`Create the 16-letter password on the ${out("https://myaccount.google.com/apppasswords","app passwords page")}. You need ${out("https://myaccount.google.com/security","2-Step Verification")} turned on.`,
  reading:"Reading your mail",logout:"Sign out",tabs:"Gmail tab",period:"Show emails from",p30:"Last month",p365:"Last year",p1095:"Last 3 years",pAll:"All time",
  senders:"Senders",emails:"Emails",find:"Sender or subject",sort:"Sort by",byCount:"Most emails",byUnread:"Most unread",bySize:"Most space",byLast:"Newest first",onlyBulk:"Mailing lists only",
  unsub:"Unsubscribe",toSpam:"Spam",toTrash:"Trash",pickSender:"Click a sender on the left to see their emails.",all:"All",findMsg:"Search by subject",back:"← Back to list",pictures:"Show images",inGmail:"Open in Gmail",
  cancel:"Cancel",report:"Unsubscribe results",ok:"Got it",
  letters:n=>enForm(n,"email"),people:n=>enForm(n,"sender"),
  size:b=>b<1048576?Math.max(1,Math.round(b/1024))+" KB":(b/1048576).toFixed(b<1e7?1:0)+" MB",noDate:"no date",noAddress:"no address",noSubject:"(no subject)",noName:"unnamed",
  closed:"The app is closed. Start it again.",connecting:"Connecting to Gmail…",progress:(a,b)=>`${num(a)} of ${num(b)} emails read`,
  tabNames:{"":"All tabs",primary:"Primary",promotions:"Promotions",social:"Social",updates:"Updates",forums:"Forums"},
  limit:n=>[`Gmail seems to show apps only your latest ${num(n)} emails, so some mail is missing here. Open `,"Forwarding and POP/IMAP settings",", under “Folder size limits” choose “Do not limit”, save, then sign in to this app again."],
  pick:s=>"Select: "+s,unsubSent:"unsubscribe sent",bulk:"mailing list",found:n=>"Found: "+L.letters(n),unread:n=>num(n)+" unread",nothing:"Nothing found.",noMail:"No emails in this period.",
  pickHint:"Tick the ones you don't need",unsubDone:"Unsubscribe sent",unsubAt:h=>"Unsubscribe at "+h,site:"the website",searching:"Looking for an unsubscribe link…",noLink:"No unsubscribe link",
  starred:" · starred, won't be deleted",loading:"Loading emails…",picked:n=>L.letters(n)+" selected",readHint:"Click a subject to read the email",
  opening:"Opening the email…",files:f=>"Attachments: "+f+". Download them in Gmail.",empty:"This email has no text.",frame:"Email text",
  places:{trash:{ask:n=>`Move ${L.letters(n)} to Trash?`,done:"Moved to Trash: ",about:"Gmail keeps Trash for 30 days, and you can restore emails until then. "},
    spam:{ask:n=>`Move ${L.letters(n)} to Spam?`,done:"Moved to Spam: ",about:"Gmail will remember the sender, so their new emails may go to Spam too. Don't do this with your bank or services where you have an account. Gmail deletes spam after 30 days. "}},
  moving:"Moving emails…",failed:n=>". Could not move: "+num(n),names:(a,n)=>"Senders: "+a+(n?` and ${n} more`:"")+". ",wholeSender:"This moves all of their emails, not just the ones found. ",keepStars:n=>`Starred emails (${num(n)}) will stay.`,
  askUnsub:n=>`Unsubscribe from mailing lists (${num(n)})?`,aboutUnsub:"The app will contact the senders' websites and, where needed, send an email from your address. Don't unsubscribe from senders you don't know: it tells them your address is in use.",
  unsubbing:"Unsubscribing, this can take a minute…",unsubAlready:"You have already unsubscribed from these.",unsubSentTo:(a,b)=>`Requests sent: ${a} of ${b}.`,unsubSlow:" Emails may keep coming for a few days.",
  unsubLinks:" Where there is a link, open it and unsubscribe on the website.",unsubNoLinks:" Where there is no link, use the Spam button.",
  needSetup:"Set up sign-in first: follow the steps below.",saved:"Done. Now click “Sign in with Google”"
}};
let lang="__LANG__",L;
function drawText(){
  L=TEXT[lang];document.documentElement.lang=lang;document.title=L.title;
  for(const n of document.querySelectorAll("[data-t]"))n.innerHTML=L[n.dataset.t];
  for(const n of document.querySelectorAll("[data-a]"))n.ariaLabel=L[n.dataset.a];
  for(const n of document.querySelectorAll("[data-p]"))n.placeholder=n.ariaLabel=L[n.dataset.p];
  for(const n of document.querySelectorAll(".lang"))for(const b of n.children)b.ariaPressed=String(b.lang==lang)}
async function setLang(to){
  lang=to;drawText();drawMailInfo();
  try{await api("/api/lang",{lang})}catch(e){toast(e.message)}
  await refresh()}
let services=[],messages=[],current=null,account="",busy=false,reading=null,mailBody=null,mailNote="",tab="",period="",googleReady=false,loading=false,asked=0,hits={},toastTimer,findTimer;
const picked=new Set(),chosen=new Set();

async function api(path,body){
  let r;
  try{r=await fetch(path,{method:body?"POST":"GET",headers:{"X-Token":token},body:body&&JSON.stringify(body)})}
  catch{throw Error(L.closed)}
  const data=await r.json(); if(!r.ok)throw Error(data.error); return data}
function el(tag,props={},...kids){const n=Object.assign(document.createElement(tag),props);n.append(...kids);return n}
const date=t=>t?format().date.format(t*1000):L.noDate;
const label=key=>key=="?"?L.noAddress:key,topic=m=>m.subject||L.noSubject;
function toast(text){$("toast").textContent=text;$("toast").hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$("toast").hidden=true,6000)}
function show(id){for(const x of ["login","scan","app"])$(x).hidden=x!=id}

async function refresh(){
  const turn=++asked;let s;
  try{s=await api("/api/state?tab="+tab)}catch(e){toast(e.message);if(!$("scan").hidden&&turn==asked)setTimeout(refresh,3000);return}
  if(turn!=asked)return; // a newer request has been sent
  if(s.phase=="login"){show("login");$("loginErr").textContent=s.error;googleReady=s.google;$("warn").hidden=!s.google;return}
  if(s.phase=="scanning"){show("scan");
    if(s.total){$("bar").max=s.total;$("bar").value=s.done}else $("bar").removeAttribute("value");
    $("scanText").textContent=s.total?L.progress(s.done,s.total):L.connecting;
    setTimeout(refresh,400);return}
  if(s.error)toast(s.error);
  period=$("period").value=s.period;for(const x of s.services)x.name=label(x.name);
  account=s.address;$("who").textContent=account;services=s.services;show("app");drawTabs(s.tabs);drawLimit(s.limited);
  const keys=new Set(services.map(x=>x.key));
  for(const k of picked)if(!keys.has(k))picked.delete(k);
  $("totals").textContent=L.people(services.length)+", "+L.letters(services.reduce((a,x)=>a+x.count,0));
  drawServices();if(query())searchMessages();
  if(current&&keys.has(current))await openService(current);else{current=null;messages=[];loading=false;chosen.clear();drawMessages()}}

let tabCounts={};
function drawTabs(counts){
  tabCounts=counts;const all=Object.values(counts).reduce((a,n)=>a+n,0),focused=$("tabs").contains(document.activeElement);
  $("tabs").replaceChildren(...Object.entries(L.tabNames).filter(([id])=>!id||id==tab||counts[id]).map(([id,name])=>{
    const b=el("button",{className:"chip",ariaPressed:String(id==tab)},name,el("span",{className:"num"},num(id?counts[id]||0:all)));
    b.onclick=()=>pickTab(id);return b}));
  if(focused)$("tabs").querySelector("[aria-pressed=true]").focus()}
async function pickPeriod(){
  const to=$("period").value;picked.clear();clearList();drawMessages();
  try{await api("/api/period",{period:to})}catch(e){toast(e.message)}
  refresh()}
const view=()=>"tab="+tab+"&period="+period;
function pickTab(id){if(id==tab)return;tab=id;drawTabs(tabCounts);picked.clear();clearList();drawMessages();refresh()}
function drawLimit(n){
  $("limit").hidden=!n;if(!n)return;
  const [before,link,after]=L.limit(n);
  $("limit").replaceChildren(before,el("a",{href:"https://mail.google.com/mail/?authuser="+encodeURIComponent(account)+"#settings/fwdandpop",target:"_blank",rel:"noreferrer noopener"},link),after)}

// Search on the left: by sender and by subject. The app searches subjects, hits = matches per sender.
const query=()=>$("find").value.trim().toLowerCase(),named=(s,q)=>(s.name+" "+s.key).toLowerCase().includes(q);
const byMail=s=>{const q=query();return !!q&&!!hits[s.key]&&!named(s,q)};
async function searchMessages(){
  const q=query(),from=view();let found={};
  if(q)try{found=await api("/api/search?"+from+"&q="+encodeURIComponent(q))}catch(e){toast(e.message)}
  if(q==query()&&from==view()){hits=found;drawServices()}}

// The badge color depends only on the address, so a sender always keeps the same one.
function avatar(s){let h=0;for(const c of s.key)h=(h*31+c.codePointAt(0))%360;
  const a=el("span",{className:"ava",ariaHidden:"true"},(s.name.match(/[\p{L}\p{N}]/u)||["?"])[0].toUpperCase());a.style.setProperty("--h",h);return a}

// Long lists are drawn in parts: the next one appears on scrolling to the end.
const PART=100,watchers={};
function fill(id,rows,make){
  const box=$(id),want=box.querySelectorAll(".row").length,end=el("div",{className:"end"});let n=0;
  const add=()=>{end.before(...rows.slice(n,n+PART).map(make));n+=PART;if(n>=rows.length){watchers[id].disconnect();end.remove()}};
  watchers[id]?.disconnect();watchers[id]=new IntersectionObserver(seen=>{if(seen.some(x=>x.isIntersecting)){add();watchers[id].unobserve(end);if(end.isConnected)watchers[id].observe(end)}});
  box.replaceChildren(end);do add();while(n<want&&end.isConnected);
  if(end.isConnected)watchers[id].observe(end)}

function drawServices(){
  const q=query(),by=$("sort").value;
  const rows=services.filter(s=>(!$("onlyBulk").checked||s.bulk)&&(named(s,q)||hits[s.key])).sort((a,b)=>b[by]-a[by]);
  // The bar compares senders by the chosen sort order.
  const weigh=by=="last"?"count":by,most=Math.max(1,...rows.map(s=>s[weigh]));
  fill("services",rows,s=>{
    const share=el("span",{className:"share"});share.style.width=s[weigh]/most*100+"%";
    const box=el("input",{type:"checkbox",checked:picked.has(s.key),ariaLabel:L.pick(s.name)});
    box.onchange=()=>{box.checked?picked.add(s.key):picked.delete(s.key);drawPicked()};
    const open=el("button",{className:"svc"},el("span",{className:"cut new"},s.name,...(s.unsubscribed?[el("span",{className:"tag ok"},L.unsubSent)]:s.bulk?[el("span",{className:"tag"},L.bulk)]:[])),
      el("span",{className:"cut small dim"},q&&hits[s.key]?el("b",{className:"hit"},L.found(hits[s.key])):"",(q&&hits[s.key]?" · ":"")+label(s.key)+" · "+date(s.last)),share);
    open.onclick=()=>openService(s.key,true,byMail(s)?$("find").value.trim():"");
    return el("div",{className:"row"+(s.key==current?" on":""),key:s.key},box,avatar(s),open,
      el("div",{className:"right num"},el("span",{className:"big"},num(s.count)),
      el("span",{className:"small dim"},s.unread&&by!="size"?L.unread(s.unread):L.size(s.size))))});
  if(!rows.length)$("services").replaceChildren(el("div",{className:"empty"},services.length?L.nothing:L.noMail));
  drawPicked()}

function pickedStats(){const l=services.filter(s=>picked.has(s.key));return{n:l.length,count:l.reduce((a,s)=>a+s.count-s.starred,0),starred:l.reduce((a,s)=>a+s.starred,0),unsub:l.reduce((a,s)=>a+(s.unsub||(s.search?1:0)),0)}}
function drawPicked(){const p=pickedStats();$("period").disabled=busy;$("trashServices").disabled=$("spamServices").disabled=busy||!p.count;$("unsubServices").disabled=busy||!p.unsub;
  $("pickedText").textContent=p.n?L.people(p.n)+"\n"+L.letters(p.count):L.pickHint}

// Clear the old list at once, so that another sender's emails can't be ticked.
function clearList(){messages=[];chosen.clear();reading=null;loading=true}
async function openService(key,reset,text=""){
  current=key;if(reset){clearList();$("findMsg").value=text;$("messages").replaceChildren();drawMessages()}
  for(const row of $("services").children)row.classList.toggle("on",row.key==key);
  const from=view();let list;
  try{list=await api("/api/messages?"+from+"&key="+encodeURIComponent(key))}
  catch(e){if(current==key&&view()==from){loading=false;drawMessages()}toast(e.message);return}
  if(current!=key||view()!=from)return;
  messages=list;loading=false;
  const can=new Set(list.filter(m=>!m.starred).map(m=>m.uid));for(const u of chosen)if(!can.has(u))chosen.delete(u);
  drawMessages();findLink(key)}

// No unsubscribe header from this sender: look for a link in the text of the latest emails.
const finding=new Set(),host=link=>{try{return new URL(link).hostname}catch{return L.site}};
async function findLink(key){
  const s=services.find(x=>x.key==key);if(!s?.search||s.searched||finding.has(key))return;
  finding.add(key);drawMessages();let link=null;
  try{link=(await api("/api/find",{key})).link}catch{}
  finding.delete(key);
  const now=services.find(x=>x.key==key);if(now&&link!==null){now.searched=true;now.link=link;now.search=!!link}
  if(current==key)drawMessages();drawPicked()}

const visible=()=>{const q=$("findMsg").value.trim().toLowerCase();return messages.filter(m=>(topic(m)+" "+m.addr).toLowerCase().includes(q))};
function drawMessages(){
  const s=services.find(x=>x.key==current);
  if(reading&&!messages.some(m=>m.uid==reading.uid))reading=null;
  for(const id of ["head","tools","foot","messages"])$(id).hidden=!s||!!reading;
  $("reader").hidden=!s||!reading;$("noService").hidden=!!s;if(!s)return;$("trashOne").disabled=busy||!!reading?.starred;
  $("title").textContent=s.name;$("sub").textContent=L.letters(s.count)+", "+L.size(s.size);
  $("unsub").hidden=!s.unsub&&!s.unsubscribed;$("unsub").disabled=busy||!s.unsub;$("unsub").textContent=s.unsub?L.unsub:L.unsubDone;
  $("siteUnsub").hidden=!s.link;if(s.link){$("siteUnsub").href=s.link;$("siteUnsub").title=s.link;$("siteUnsub").textContent=L.unsubAt(host(s.link))}
  $("noUnsub").textContent=finding.has(s.key)?L.searching:s.searched&&!s.link?L.noLink:"";
  $("spamOne").disabled=busy||s.count==s.starred;
  const rows=visible();
  if(!reading)fill("messages",rows,m=>{
    const box=el("input",{type:"checkbox",value:m.uid,checked:chosen.has(m.uid),disabled:m.starred,ariaLabel:L.pick(topic(m))});
    box.onchange=()=>{box.checked?chosen.add(m.uid):chosen.delete(m.uid);drawChosen()};
    const link=el("button",{className:"subj cut"+(m.unread?" new":""),title:topic(m)},topic(m));link.onclick=()=>readMail(m);
    return el("div",{className:"row"},box,el("div",{className:"grow"},link,el("span",{className:"cut small dim"},m.addr+(m.starred?L.starred:""))),
      el("div",{className:"right small dim num"},date(m.date)))});
  if(!rows.length)$("messages").replaceChildren(el("div",{className:"empty"},loading?L.loading:L.nothing));
  drawChosen()}
function drawChosen(){const can=visible().filter(m=>!m.starred),on=can.filter(m=>chosen.has(m.uid)).length;
  $("all").checked=can.length>0&&on==can.length;$("all").indeterminate=on>0&&on<can.length;$("all").disabled=!can.length;
  $("msgText").textContent=chosen.size?L.picked(chosen.size):L.readHint;$("trashMessages").disabled=busy||!chosen.size}

// mailNote is shown in place of the email: "opening", "empty" or an error text.
function drawMailInfo(){
  if(!reading)return;const files=mailBody?.files||[];
  $("mailSubject").textContent=topic(reading);$("mailInfo").textContent=reading.addr+" · "+date(reading.date);
  $("mailFiles").textContent=files.length?L.files(files.map(f=>f=="?"?L.noName:f).join(", ")):"";
  $("mailWait").hidden=!mailNote;$("mailWait").textContent=L[mailNote]||mailNote}
async function readMail(m){
  reading=m;mailBody=null;mailNote="opening";const top=$("messages").scrollTop;$("back").onclick=()=>{reading=null;drawMessages();$("messages").scrollTop=top};
  $("inGmail").href=`https://mail.google.com/mail/?authuser=${encodeURIComponent(account)}#all/${m.gid}`;
  $("mail")?.remove();$("pics").hidden=true;drawMailInfo();drawMessages();$("back").focus();
  let body;try{body=await api("/api/message?uid="+m.uid)}catch(e){if(reading==m){mailNote=e.message;drawMailInfo()}return}
  if(reading!=m)return;
  mailBody=body;mailNote=body.html||body.text.trim()?"":"empty";drawMailInfo();
  if(!mailNote)showMail(false)}

// The email is shown in an isolated frame: scripts don't run, and remote pictures load only
// on request, because they tell the sender that the email was opened.
function showMail(pictures){
  const doc=new DOMParser().parseFromString(mailBody.html||"<pre></pre>","text/html");
  if(!mailBody.html){const pre=doc.querySelector("pre");pre.style.cssText="white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.5 'Segoe UI',sans-serif";
    mailBody.text.split(/(https?:\/\/[^\s<>"]+)/).forEach((t,i)=>pre.append(i%2?Object.assign(doc.createElement("a"),{href:t,textContent:t}):t))}
  const remote=/(?:(?:src|srcset|background)\s*=|url\()["'\s]*(?:https?:)?\/\//i.test(mailBody.html);
  doc.querySelectorAll("script,base,meta,link,iframe,frame,object,embed,template").forEach(n=>n.remove());
  doc.querySelectorAll("a,area").forEach(a=>{if(!/^\s*(https?:|mailto:)/i.test(a.getAttribute("href")||""))a.removeAttribute("href");
    a.removeAttribute("xlink:href");a.setAttribute("target","_blank");a.setAttribute("rel","noreferrer noopener")});
  const policy=`default-src 'none'; style-src 'unsafe-inline'; img-src data:${pictures?" https:; upgrade-insecure-requests":""}`;
  doc.head.prepend(Object.assign(doc.createElement("meta"),{httpEquiv:"Content-Security-Policy",content:policy}),
    Object.assign(doc.createElement("meta"),{httpEquiv:"x-dns-prefetch-control",content:"off"}),
    Object.assign(doc.createElement("style"),{textContent:":root{color-scheme:light}body{margin:16px;font-family:'Segoe UI',sans-serif;overflow-wrap:break-word}img{max-width:100%}"}));
  $("pics").hidden=pictures||!remote;
  // Always a new frame: changing the content of the old one sometimes leaves it blank.
  const frame=el("iframe",{id:"mail",title:L.frame,srcdoc:"<!DOCTYPE html>"+doc.documentElement.outerHTML});
  frame.setAttribute("sandbox","allow-popups allow-popups-to-escape-sandbox");
  $("mail")?.remove();$("reader").append(frame)}

function confirmAsk(title,text,action){
  $("askTitle").textContent=title;$("askText").textContent=text;$("yes").textContent=action;
  $("ask").showModal();$("no").focus();
  // The close event is not used: it comes late and could cancel the next question.
  return new Promise(done=>{const end=answer=>{$("ask").close();done(answer)};
    $("yes").onclick=()=>end(true);$("no").onclick=()=>end(false);$("ask").oncancel=e=>{e.preventDefault();end(false)}})}
async function move(place,body,count,note=""){
  const say=L.places[place];
  if(busy||!await confirmAsk(say.ask(count),say.about+note,place=="trash"?L.toTrash:L.toSpam))return;
  busy=true;drawPicked();drawMessages();toast(L.moving);clearTimeout(toastTimer);
  let text;
  try{const r=await api("/api/"+place,{...body,tab,period});text=say.done+L.letters(r.moved)+(r.failed?L.failed(r.failed):"");for(const k of body.keys||[])picked.delete(k)}
  catch(e){text=e.message}
  await refresh();busy=false;drawPicked();drawMessages();toast(text)}

async function unsubscribe(keys,count){
  if(busy||!await confirmAsk(L.askUnsub(count),L.aboutUnsub,L.unsub))return;
  busy=true;drawPicked();drawMessages();toast(L.unsubbing);clearTimeout(toastTimer);
  let list,error;
  try{list=await api("/api/unsubscribe",{keys,tab,period})}catch(e){error=e.message}
  await refresh();busy=false;drawPicked();drawMessages();
  if(error){toast(error);return}
  $("toast").hidden=true;
  if(!list.length){toast(L.unsubAlready);return}
  const ok=list.filter(x=>x.status=="done"||x.status=="mail").length,rest=list.filter(x=>x.status=="manual"||x.status=="failed");
  $("reportText").textContent=L.unsubSentTo(ok,list.length)+(ok?L.unsubSlow:"")+(rest.some(x=>x.link)?L.unsubLinks:"")+(rest.some(x=>!x.link)?L.unsubNoLinks:"");
  $("reportList").replaceChildren(...rest.map(x=>el("li",{},x.link?el("a",{href:x.link,target:"_blank",rel:"noreferrer noopener",title:x.link},label(x.name)):label(x.name),
    el("span",{className:"dim small"}," "+label(x.addr)+" · "+(x.link?host(x.link):L.noLink)))));
  $("report").showModal()}

const loginTry=async f=>{$("loginErr").textContent="";try{await f()}catch(x){$("loginErr").textContent=x.message;$("loginErr").scrollIntoView({block:"center"})}};
$("passForm").onsubmit=e=>{e.preventDefault();loginTry(async()=>{
  await api("/api/login",{address:$("address").value,password:$("password").value});$("password").value="";refresh()})};
$("google").onclick=()=>loginTry(async()=>{
  if(!googleReady){$("setup").open=true;$("setup").scrollIntoView({behavior:"smooth"});throw Error(L.needSetup)}
  location.href=(await api("/api/google",{})).url});
const saveClient=data=>loginTry(async()=>{await api("/api/client",data);$("clientForm").reset();$("setup").open=false;await refresh();toast(L.saved)});
$("clientForm").onsubmit=e=>{e.preventDefault();saveClient({client_id:$("clientId").value,client_secret:$("clientSecret").value})};
$("clientFile").onchange=async e=>{const f=e.target.files[0];if(!f)return;let data=null;try{data=JSON.parse(await f.text())}catch{}e.target.value="";saveClient(data||{client_id:""})};
$("logout").onclick=async()=>{try{await api("/api/logout",{});picked.clear();chosen.clear();current=null;tab="";refresh()}catch(e){toast(e.message)}};
$("period").onchange=pickPeriod;
$("sort").onchange=$("onlyBulk").onchange=drawServices;
$("find").oninput=()=>{clearTimeout(findTimer);findTimer=setTimeout(searchMessages,150)};
$("findMsg").oninput=()=>{chosen.clear();$("messages").replaceChildren();drawMessages()};
$("all").onchange=()=>{for(const m of visible())if(!m.starred)$("all").checked?chosen.add(m.uid):chosen.delete(m.uid);
  for(const b of $("messages").querySelectorAll("input"))b.checked=chosen.has(+b.value);drawChosen()};
$("unsubServices").onclick=()=>unsubscribe([...picked],pickedStats().unsub);
$("unsub").onclick=()=>unsubscribe([current],services.find(s=>s.key==current).unsub);
$("pics").onclick=()=>showMail(true);
$("trashOne").onclick=()=>move("trash",{uids:[reading.uid]},1);
$("reportClose").onclick=()=>$("report").close();
// Search may hide some of the ticked senders, so the question names them.
const pickedNames=()=>{const l=services.filter(s=>picked.has(s.key)).map(s=>s.name);return L.names(l.slice(0,6).join(", "),Math.max(0,l.length-6))+(services.some(s=>picked.has(s.key)&&byMail(s))?L.wholeSender:"")};
const starNote=n=>n?L.keepStars(n):"";
for(const place of ["trash","spam"])$(place+"Services").onclick=()=>{const p=pickedStats();move(place,{keys:[...picked]},p.count,pickedNames()+starNote(p.starred))};
$("spamOne").onclick=()=>{const s=services.find(x=>x.key==current);move("spam",{keys:[current]},s.count-s.starred,starNote(s.starred))};
$("trashMessages").onclick=()=>move("trash",{uids:[...chosen]},chosen.size);
for(const n of document.querySelectorAll(".lang"))for(const [id,name] of [["en","English"],["ru","Русский"]]){
  const b=el("button",{type:"button",lang:id,title:name,ariaLabel:name},id.toUpperCase());b.onclick=()=>setLang(id);n.append(b)}
drawText();refresh();
</script></body></html>
"""


def main():
    global language
    app = App()
    language = app.settings["lang"]
    parser = ArgumentParser(description=tr("Clean mailing lists out of Gmail"))
    parser.add_argument("--port", type=int, default=0, help=tr("page port (any free port by default)"))
    parser.add_argument("--no-browser", action="store_true", help=tr("don't open the browser, just show the link"))
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    token = token_urlsafe(24)
    server = LocalServer(("127.0.0.1", args.port), make_handler(app, token))
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"
    print(tr("The app is open at: {}\nTo stop, close this window or press Ctrl+C.", url), flush=True)
    if not args.no_browser:
        open_browser(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
