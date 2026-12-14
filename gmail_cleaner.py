"""Уборка Gmail: показывает, какие сервисы вам пишут, и переносит лишнее в корзину.

Запуск:  python gmail_cleaner.py
Нужен только Python 3.10+, сторонние библиотеки не используются.

Программа открывает страницу в браузере, но работает только на этом компьютере:
вход через Google или пароль приложения хранится в памяти до закрытия окна и
отправляется только в Google. На диск сохраняются google_client.json с вашим ключом для
кнопки «Войти через Google» (самого доступа к почте в нём нет) и settings.json с языком и периодом.
Письма никогда не удаляются насовсем, они переносятся в корзину Gmail.
При отписке программа обращается к сайту рассылки или отправляет ей письмо с вашего адреса.
"""

import argparse
import base64
import email
import email.utils
import hashlib
import hmac
import imaplib
import ipaddress
import json
import math
import re
import secrets
import smtplib
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import EmailMessage
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

IMAP_HOST = "imap.gmail.com"
SMTP_HOST = "smtp.gmail.com"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_SCOPE = "https://mail.google.com/"
CLIENT_FILE = Path(__file__).with_name("google_client.json")
SETTINGS_FILE = Path(__file__).with_name("settings.json")  # язык и период
RETRY_PAUSES = (0.3, 2)  # сколько секунд ждать перед повтором, если Gmail дал сбой
FETCH_BATCH = 400
SCAN_CONNECTIONS = 4  # во сколько подключений читать почту, Gmail разрешает до 15
IDLE_LIMIT = 120  # через сколько секунд простоя подключаться заново
MOVE_BATCH = 400
BODY_LIMIT = 4_000_000  # читаем начало письма, чтобы не скачивать тяжёлые вложения

# Список номеров писем приходит одной строкой, у больших ящиков она длиннее стандартного лимита.
imaplib._MAXLINE = 50_000_000

# На этих доменах пишут обычные люди, поэтому группируем по адресу, а не по домену.
PERSONAL_DOMAINS = {
    "gmail.com", "googlemail.com", "yandex.ru", "ya.ru", "yandex.com", "yandex.by", "yandex.kz",
    "mail.ru", "bk.ru", "list.ru", "inbox.ru", "internet.ru", "rambler.ru", "ukr.net", "i.ua",
    "outlook.com", "hotmail.com", "live.com", "msn.com", "yahoo.com", "icloud.com", "me.com",
    "proton.me", "protonmail.com", "gmx.com", "gmx.de", "web.de", "aol.com",
}
SECOND_LEVEL = {"co", "com", "net", "org", "gov", "edu", "ac", "msk", "spb", "in", "kiev", "gob"}

PERIODS = {"": None, "30": 30, "365": 365, "1095": 1095}  # сколько дней назад смотреть
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
TABS = ("promotions", "social", "updates", "forums")  # вкладки Gmail, остальное - "primary"
FOLDER_LIMITS = (1000, 2000, 5000, 10000)  # варианты ограничения в настройках Gmail


NO_ADDRESS = "?"  # ключ для писем, где не указан отправитель

language = "en"  # язык интерфейса: "ru" или "en"
ENGLISH = {
    "Введите адрес почты и пароль приложения.": "Enter your email address and app password.",
    "В адресе или пароле есть нелатинские символы. Проверьте раскладку.":
        "The address or password contains non-Latin characters. Check your keyboard layout.",
    "Gmail не принял вход. Нужен именно 16-значный пароль приложения, а не обычный пароль от почты. Ответ Gmail: {}":
        "Gmail rejected the sign-in. You need a 16-character app password, not your regular password. Gmail said: {}",
    "Google не дал доступ к почте. Войдите ещё раз и разрешите доступ к Gmail.":
        "Google did not grant access to your mail. Sign in again and allow access to Gmail.",
    "Google не сообщил адрес почты. Попробуйте войти ещё раз.": "Google did not share your email address. Try signing in again.",
    "Gmail не принял вход через Google. Ответ Gmail: {}": "Gmail rejected the Google sign-in. Gmail said: {}",
    "Вход через Google устарел. Войдите ещё раз.": "Your Google sign-in has expired. Sign in again.",
    "Google не узнал программу. Проверьте Client ID и Client secret в настройке входа.":
        "Google did not recognize the app. Check the Client ID and Client secret in the sign-in setup.",
    "Google вернул ошибку: {}": "Google returned an error: {}",
    "Нет связи с Google. Проверьте интернет или VPN и попробуйте снова.":
        "Can't reach Google. Check your internet connection or VPN and try again.",
    "Это не тот файл. Нужен JSON, скачанный из Google Cloud.": "That's not the right file. Choose the JSON downloaded from Google Cloud.",
    "Этот клиент создан для сайта. Создайте новый с типом Desktop app.":
        "This client was created for a website. Create a new one with the type Desktop app.",
    "Client ID должен заканчиваться на .apps.googleusercontent.com": "The Client ID must end with .apps.googleusercontent.com",
    "Не видно папок «Вся почта» и «Корзина». В Gmail откройте Настройки → Ярлыки и включите для них «Показывать в IMAP».":
        "Can't see the All Mail and Trash folders. In Gmail, open Settings → Labels and turn on \"Show in IMAP\" for both.",
    "Gmail вернул ошибку: {}": "Gmail returned an error: {}",
    "Этого письма уже нет в почте.": "This email is no longer in your mailbox.",
    "Не видно папки «Спам». В Gmail откройте Настройки → Ярлыки и включите для неё «Показывать в IMAP».":
        "Can't see the Spam folder. In Gmail, open Settings → Labels and turn on \"Show in IMAP\" for it.",
    "Gmail поменял нумерацию писем. Выйдите и войдите снова.": "Gmail has renumbered your emails. Sign out and sign in again.",
    "Сначала настройте вход через Google.": "Set up Google sign-in first.",
    "Неизвестный период.": "Unknown period.",
    "Вход через Google отменён.": "Google sign-in was cancelled.",
    "Google не выполнил вход: {}": "Google did not complete the sign-in: {}",
    "Проверка уже идёт.": "Your mail is already being read.",
    "Этого письма уже нет в списке.": "This email is no longer in the list.",
    "Сначала дождитесь конца проверки.": "Wait until your mail has been read.",
    "Gmail не перенёс письма. Попробуйте ещё раз чуть позже.": "Gmail did not move the emails. Try again in a moment.",
    "Нет связи с Gmail. Проверьте интернет, VPN или антивирус и попробуйте снова.":
        "Can't reach Gmail. Check your internet connection, VPN or antivirus and try again.",
    "Что-то пошло не так: {}": "Something went wrong: {}",
    "Откройте страницу по ссылке из окна программы.": "Open the page using the link in the program window.",
    "Не найдено": "Not found",
    "сбой, пробую ещё раз: {}": "failed, trying again: {}",
    "Страница программы: {}\nЧтобы закончить, закройте это окно или нажмите Ctrl+C.":
        "The app is open at: {}\nTo stop, close this window or press Ctrl+C.",
    "порт страницы (по умолчанию любой свободный)": "page port (any free port by default)",
    "не открывать браузер, только показать ссылку": "don't open the browser, just show the link",
    "Уборка Gmail от рассылок": "Clean mailing lists out of Gmail",
}


def tr(text, *details):
    """Текст на выбранном языке. Подробности подставляются вместо {}."""
    if language == "en":
        text = ENGLISH.get(text, text)
    return text.format(*details) if details else text


class UserError(Exception):
    """Ошибка с понятным текстом для пользователя. Язык выбирается, когда текст показывают."""

    def __init__(self, text, *details):
        super().__init__(text, *details)
        self.text, self.details = text, details

    def __str__(self):
        return tr(self.text, *self.details)


class GmailError(UserError):
    """Отказ Google, который часто проходит сам, если повторить запрос."""


TEMPORARY = (GmailError, imaplib.IMAP4.abort, OSError)  # abort - Gmail оборвал подключение


# ---------- разбор писем ----------

def decode_bytes(data, charset=None):
    for name in (charset, "utf-8", "cp1251"):
        if not name or name == "unknown-8bit":
            continue
        try:
            return data.decode(name)
        except (LookupError, UnicodeDecodeError):
            pass
    return data.decode("utf-8", "replace")


def decode_text(raw):
    """Расшифровывает заголовок вида =?UTF-8?B?...?= и чистит пробелы."""
    if not raw:
        return ""
    raw = decode_bytes(str(raw).encode("utf-8", "surrogateescape"))
    try:
        parts = decode_header(raw)
    except Exception:
        parts = [(raw, None)]
    text = "".join(p if isinstance(p, str) else decode_bytes(p, cs) for p, cs in parts)
    return " ".join(text.split())


def parse_sender(raw):
    name, addr = email.utils.parseaddr(" ".join((raw or "").split()))
    if "@" not in addr:
        found = re.search(r"[\w.+=-]+@[\w.-]+", raw or "")
        addr = found.group(0) if found else ""
    return decode_text(name), addr.lower()


def service_key(addr):
    """news@mail.example.com -> example.com, но test@gmail.com -> test@gmail.com."""
    if "@" not in addr:
        return NO_ADDRESS
    domain = addr.rsplit("@", 1)[1].strip(".")
    if domain in PERSONAL_DOMAINS:
        return addr
    labels = domain.split(".")
    keep = 3 if len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL else 2
    return ".".join(labels[-keep:])


def parse_unsubscribe(raw, post):
    """Способы отписки из заголовков письма: ссылка, письмо и отписка в один клик."""
    links = [re.sub(r"\s+", "", x) for x in re.findall(r"<([^>]+)>", raw or "")]

    def first(scheme):
        return next((x for x in links if x.lower().startswith(scheme)), "")

    secure = first("https://")
    return {
        "link": secure or first("http://"),
        "mail": first("mailto:"),
        # Отписка в один клик (RFC 8058): сервис сам обещает, что хватит одного запроса.
        "oneclick": bool(secure) and "one-click" in (post or "").lower(),
    }


def parse_date(raw):
    try:
        value = email.utils.parsedate_to_datetime(str(raw))
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return int(value.timestamp())
    except Exception:
        return 0


def parse_message(meta, header_bytes):
    """meta - служебная часть ответа IMAP, header_bytes - сами заголовки письма."""
    uid = re.search(rb"\bUID (\d+)", meta)
    if not uid:
        return None
    gmail_id = re.search(rb"X-GM-MSGID (\d+)", meta)
    size = re.search(rb"RFC822\.SIZE (\d+)", meta)
    flags = re.search(rb"FLAGS \(([^)]*)\)", meta)
    flags = flags.group(1).lower() if flags else b""
    got = re.search(rb'INTERNALDATE "[^"]+"', meta)  # когда письмо пришло, дату в самом письме можно подделать
    got = got and imaplib.Internaldate2tuple(got.group(0))
    got = int(time.mktime(got)) if got else 0
    raw = {k.lower(): v for k, v in email.message_from_bytes(header_bytes).raw_items()}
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
    """Достаёт из письма текст для показа, встроенные картинки и названия вложений."""
    html = text = None
    pictures, files = {}, []
    for part in email.message_from_bytes(raw).walk():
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
            pictures[cid] = f"data:{kind};base64,{base64.b64encode(data).decode()}"
        elif filename or part.get_content_disposition() == "attachment":
            files.append(filename or "?")
        elif kind == "text/html" and html is None:
            html = decode_bytes(data, part.get_content_charset())
        elif kind == "text/plain" and text is None:
            text = decode_bytes(data, part.get_content_charset())
    if html:
        html = re.sub(r"cid:([^\"'\s)>]+)", lambda m: pictures.get(unquote(m.group(1)), ""), html)
    return {"html": html or "", "text": text or "", "files": files}


# Слова, по которым узнаём ссылку отписки в тексте письма.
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
    """Собирает текст письма и положение каждой ссылки в нём."""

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
    """Ищет ссылку отписки в тексте письма. Только находит: открывает её сам пользователь."""
    if body["html"]:
        page = LinkCollector()
        page.feed(body["html"])
        text, links = "".join(page.parts), page.links
    else:
        text = re.sub(r"\s+", " ", body["text"])
        # В простом тексте у ссылки нет подписи, поэтому считаем подписью слова вокруг неё.
        links = [[m.group(0).rstrip(".,;:)>]"), m.start(), m.start()]
                 for m in re.finditer(r"https?://[^\s<>\"]+", text)]
    best, best_score = "", 0
    for href, start, end in links:
        href = href.strip()
        if not re.match(r"https?://[^/\s]", href, re.I):
            continue
        label = text[start:end if end is not None else start + 100]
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
        if score >= best_score:  # при равенстве берём нижнюю: отписка обычно в конце письма
            best, best_score = href, score
    return best


# ---------- вход ----------

class PasswordLogin:
    """Вход по паролю приложения."""

    def __init__(self, address, password):
        self.address, self.password = address.strip(), "".join(password.split())
        if "@" not in self.address or not self.password:
            raise UserError("Введите адрес почты и пароль приложения.")

    def imap(self, conn):
        try:
            conn.login(self.address, self.password)
        except UnicodeEncodeError:
            raise UserError("В адресе или пароле есть нелатинские символы. Проверьте раскладку.")
        except imaplib.IMAP4.abort:
            raise  # это обрыв связи, а не неверный пароль
        except imaplib.IMAP4.error as exc:
            raise UserError("Gmail не принял вход. Нужен именно 16-значный пароль приложения, а не обычный "
                            "пароль от почты. Ответ Gmail: {}", server_text(exc))

    def smtp(self, conn):
        conn.login(self.address, self.password)


class GoogleLogin:
    """Вход через Google (OAuth 2.0): пароль программа не видит, только временный ключ."""

    def __init__(self, client, answer, address):
        if GMAIL_SCOPE not in answer.get("scope", "").split():
            raise UserError("Google не дал доступ к почте. Войдите ещё раз и разрешите доступ к Gmail.")
        self.client, self.lock, self.address = client, threading.Lock(), address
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
            # Если сервер прислал описание ошибки, протокол требует ответить пустой строкой.
            conn.authenticate("XOAUTH2", lambda challenge: b"" if challenge else auth)
        except imaplib.IMAP4.abort:
            raise
        except imaplib.IMAP4.error as exc:
            if self.refresh:
                self.expires = 0  # при повторе возьмём новый ключ
            raise GmailError("Gmail не принял вход через Google. Ответ Gmail: {}", server_text(exc))

    def smtp(self, conn):
        auth = self._auth_string()
        conn.ehlo_or_helo_if_needed()
        conn.auth("XOAUTH2", lambda challenge=None: "" if challenge else auth)


def read_account(id_token):
    """Адрес почты и номер аккаунта из ответа Google."""
    # Ответ пришёл напрямую от Google по HTTPS, поэтому отдельно проверять подпись не нужно.
    try:
        payload = id_token.split(".")[1]
        account = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return account["email"], account.get("sub") or account["email"]
    except (IndexError, KeyError, ValueError):
        raise UserError("Google не сообщил адрес почты. Попробуйте войти ещё раз.")


def ask_google(fields):
    """Запрос к Google за ключом доступа."""
    request = urllib.request.Request(GOOGLE_TOKEN_URL, urlencode(fields).encode())
    try:
        with urllib.request.urlopen(request, timeout=30) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as exc:
        try:
            details = json.load(exc)
        except ValueError:
            details = {}
        code = details.get("error", "")
        if code == "invalid_grant":
            raise UserError("Вход через Google устарел. Войдите ещё раз.")
        if code in ("invalid_client", "unauthorized_client") or "client_secret" in details.get("error_description", ""):
            raise UserError("Google не узнал программу. Проверьте Client ID и Client secret в настройке входа.")
        kind = GmailError if exc.code >= 500 else UserError
        raise kind("Google вернул ошибку: {}", details.get("error_description") or code or exc.code)
    except urllib.error.URLError:
        raise GmailError("Нет связи с Google. Проверьте интернет или VPN и попробуйте снова.")


def load_client():
    try:
        return check_client(json.loads(CLIENT_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError, UserError):
        return None


def check_client(data):
    """Принимает файл из Google Cloud целиком или просто пару Client ID и Client secret."""
    if not isinstance(data, dict):
        raise UserError("Это не тот файл. Нужен JSON, скачанный из Google Cloud.")
    if "web" in data:
        raise UserError("Этот клиент создан для сайта. Создайте новый с типом Desktop app.")
    data = data.get("installed", data)
    client_id = str(data.get("client_id") or "").strip()
    secret = str(data.get("client_secret") or "").strip()
    if not re.fullmatch(r"[\w-]+\.apps\.googleusercontent\.com", client_id, re.ASCII):
        raise UserError("Client ID должен заканчиваться на .apps.googleusercontent.com")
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
    return imaplib.IMAP4_SSL(IMAP_HOST, timeout=60)


class Gmail:
    """Одно подключение к ящику с открытой папкой «Вся почта»."""

    def __init__(self, login, readonly=True):
        self.conn = open_connection()
        try:
            login.imap(self.conn)
            folders = self._folders()
            self.folders = {"trash": folders.get("\\trash"), "spam": folders.get("\\junk")}
            if "\\all" not in folders or not self.folders["trash"]:
                raise UserError("Не видно папок «Вся почта» и «Корзина». В Gmail откройте Настройки → "
                                "Ярлыки и включите для них «Показывать в IMAP».")
            self.count = int(self._ok(self.conn.select(folders["\\all"], readonly=readonly))[0] or 0)
            self.uidvalidity = self.conn.response("UIDVALIDITY")[1]
        except BaseException:
            self.close(broken=True)
            raise

    def close(self, broken=False):
        try:
            if not broken:
                self.conn.sock.settimeout(3)  # прощаемся с сервером, но долго не ждём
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
            raise GmailError("Gmail вернул ошибку: {}", server_text(data[0] if data else status))
        return data

    def _folders(self):
        """Папки называются по-разному на разных языках, поэтому ищем их по служебным меткам."""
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
        """Все письма за период, кроме отправленных и черновиков, и вкладка Gmail для каждого."""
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
                pass  # без вкладок программа тоже работает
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
        """Письмо целиком. PEEK оставляет его непрочитанным в Gmail."""
        for part in self._ok(self.conn.uid("FETCH", str(uid), f"(UID BODY.PEEK[]<0.{BODY_LIMIT}>)")):
            if isinstance(part, tuple):
                return part[1]
        raise UserError("Этого письма уже нет в почте.")

    def move(self, uids, place):
        """Переносит письма в корзину или спам и возвращает номера тех, что действительно ушли."""
        if not self.folders[place]:
            raise UserError("Не видно папки «Спам». В Gmail откройте Настройки → Ярлыки и включите "
                            "для неё «Показывать в IMAP».")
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
    """Подключение к Gmail, которое само восстанавливается после сбоя.

    Действие может выполниться повторно, поэтому повтор не должен ничего портить."""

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
            # После сна компьютера или смены сети старое подключение молчит, и ждать его пришлось бы минуту.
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
                    raise UserError("Gmail поменял нумерацию писем. Выйдите и войдите снова.")
                return action(self.box)
            except TEMPORARY as exc:
                self.close(broken=True)
                if pause is None:
                    raise
                log(tr("сбой, пробую ещё раз: {}", f"{type(exc).__name__}: {exc}"))
                time.sleep(pause)
            except BaseException:
                self.close()
                raise


def log(text):
    """Пишет в окно программы, чтобы потом можно было понять, что случилось."""
    print(f"{datetime.now():%H:%M:%S} {text}", file=sys.stderr, flush=True)


# ---------- отписка ----------

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def is_public_host(host):
    """Адрес берётся из письма, поэтому не даём ему указать на роутер или этот компьютер."""
    found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return bool(found) and all(ipaddress.ip_address(x[4][0].split("%")[0]).is_global for x in found)


def post_one_click(link):
    """Отписка в один клик. True, если сайт ответил, что принял запрос."""
    try:
        url = urlsplit(link)
        if url.scheme.lower() != "https" or not url.hostname or not is_public_host(url.hostname):
            return False
        request = urllib.request.Request(link, b"List-Unsubscribe=One-Click", {
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "Mozilla/5.0 (compatible; one-click-unsubscribe)"})
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as answer:
            return 200 <= answer.status < 300
    except Exception:
        return False


def unsubscribe_mail(link, sender):
    """Превращает mailto:адрес?subject=... в готовое письмо или возвращает None."""
    target, _, query = link[len("mailto:"):].partition("?")
    target = unquote(target)
    if not re.fullmatch(r"[\w.+=~!#$%&'*/?^`{|}-]+@[\w.-]+", target, re.ASCII):
        return None
    fields = {}
    for pair in query.split("&"):
        name, _, value = pair.partition("=")
        fields.setdefault(name.lower(), unquote(value))
    letter = EmailMessage()
    letter["From"], letter["To"] = sender, target
    letter["Subject"] = " ".join(fields.get("subject", "").split())[:1000] or "unsubscribe"
    letter.set_content(fields.get("body", "")[:2000] or "unsubscribe")
    return letter


def open_smtp():
    return smtplib.SMTP_SSL(SMTP_HOST, timeout=30)


def send_letters(login, letters):
    """Отправляет письма через Gmail и возвращает список: ушло письмо или нет."""
    sent = []
    try:
        with open_smtp() as smtp:
            login.smtp(smtp)
            for letter in letters:
                try:
                    smtp.send_message(letter)
                    sent.append(True)
                except (smtplib.SMTPResponseException, smtplib.SMTPRecipientsRefused):
                    sent.append(False)
    except (smtplib.SMTPException, OSError, UserError):
        pass
    return sent + [False] * (len(letters) - len(sent))


# ---------- состояние программы ----------

def load_settings():
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    return {"lang": saved["lang"] if saved.get("lang") in ("ru", "en") else "en",
            "period": saved["period"] if saved.get("period") in PERIODS else "365"}


def in_view(tab="", period=""):
    """Условие: письмо из выбранной вкладки и за выбранный период."""
    days = PERIODS.get(period)
    since = time.time() - days * 86400 if days else 0
    # Если дата неизвестна, письмо показываем всегда, чтобы оно не потерялось.
    return lambda m: tab in ("", m["tab"]) and (m["got"] or m["date"] or since) >= since


class App:
    def __init__(self):
        self.lock = threading.Lock()
        self.trash_lock = threading.Lock()
        self.phase = "login"  # login -> scanning -> ready
        self.failure = None  # последняя ошибка входа или чтения почты
        self.settings = load_settings()
        self.period = self.settings["period"]
        self.loaded = 0  # за сколько последних дней письма уже прочитаны
        self.done = self.total = self.limited = 0
        self.messages = {}
        self.unsubscribed = set()  # адреса, которым уже отправлена отписка
        self.found = {}  # сервис -> ссылка отписки из текста письма или пустая строка
        self.address, self.login = "", None
        self.uidvalidity = None
        self.reader, self.reader_lock = None, threading.Lock()  # подключение для чтения писем
        self.mover = None  # подключение для переноса писем, им управляет trash_lock
        self.client = load_client()
        self.pending = {}  # начатые входы через Google: ключ -> (проверочный код, адрес почты)

    @property
    def error(self):
        return explain(self.failure) if self.failure else ""

    def save_settings(self, **changes):
        self.settings.update(changes)
        try:
            SETTINGS_FILE.write_text(json.dumps(self.settings), encoding="utf-8")
        except OSError as exc:
            log(f"{SETTINGS_FILE.name}: {exc}")  # не страшно: выбор забудется после закрытия

    def set_language(self, lang):
        global language
        language = "ru" if lang == "ru" else "en"
        self.save_settings(lang=language)

    def save_client(self, data):
        client = check_client(data)
        CLIENT_FILE.write_text(json.dumps(client, indent=2), encoding="utf-8")
        self.client = client

    def google_url(self, redirect, address="", account=""):
        """Адрес страницы Google, где пользователь разрешает доступ.

        Сначала узнаём адрес почты, потом отдельно просим доступ к ней. Если попросить всё сразу,
        Google показывает снятую галочку, её легко пропустить, и вход не удаётся."""
        if not self.client:
            raise UserError("Сначала настройте вход через Google.")
        state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(64)
        with self.lock:
            self.pending = {state: (verifier, address)}
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return GOOGLE_AUTH_URL + "?" + urlencode({
            "client_id": self.client["client_id"], "redirect_uri": redirect, "response_type": "code",
            "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
            **({"scope": GMAIL_SCOPE, "prompt": "consent", "login_hint": account} if address else
               {"scope": "openid email", "prompt": "select_account"})})

    def google_return(self, state, code, error, redirect):
        """Google вернул пользователя обратно: меняем одноразовый код на ключ.

        Возвращает адрес следующей страницы Google, "" в конце входа или None, если вход не наш."""
        with self.lock:
            started = self.pending.pop(state, None)
        if not started:
            return None
        verifier, address = started
        try:
            if not code:
                if error == "access_denied":
                    raise UserError("Вход через Google отменён.")
                raise UserError("Google не выполнил вход: {}", error or "?")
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
            raise UserError("Неизвестный период.")
        with self.lock:
            if self.phase == "scanning":
                raise UserError("Проверка уже идёт.")
            self.phase, self.failure, self.done, self.total = "scanning", None, 0, 0
            self.period, self.loaded = period, 0
            if login.address != self.address:
                self.unsubscribed = set()
            self.messages, self.address, self.login = {}, login.address, login
            self.found = {}
        threading.Thread(target=self._scan, args=(period,), daemon=True).start()

    def set_period(self, period):
        """Короткий период просто фильтрует список, для длинного дочитываем недостающие письма."""
        if period not in PERIODS:
            raise UserError("Неизвестный период.")
        with self.trash_lock, self.lock:
            if self.phase != "ready":
                raise UserError("Сначала дождитесь конца проверки.")
            if (PERIODS[period] or math.inf) > self.loaded:
                self.phase, self.failure, self.done, self.total = "scanning", None, 0, 0
                threading.Thread(target=self._scan, args=(period,), daemon=True).start()
                return
            self.period = period
        self.save_settings(period=period)

    def _scan(self, period):
        try:
            with self.reader_lock:
                self._close_reader()  # оно могло остаться от другого ящика
            login, days = self.login, PERIODS[period]
            session = Session(login)
            try:
                # День запаса: у Gmail сутки могут начинаться в другое время.
                uids = session.run(lambda box: box.list_uids(days and days + 1))
                self.uidvalidity, count = session.uidvalidity, session.box.count
                with self.lock:
                    missing = sorted(uids.keys() - self.messages.keys(), reverse=True)
                    self.total = len(missing)
                    # Ровно 1000, 2000, 5000 или 10000 писем почти наверняка значит, что включён лимит.
                    self.limited = next((x for x in FOLDER_LIMITS if x * 0.99 <= count <= x), 0)
                self._fetch_all(session, login, missing, uids)
            except BaseException:
                session.close(broken=True)
                raise
            with self.reader_lock:
                self.reader = session  # пригодится, чтобы первое письмо открылось сразу
            with self.lock:
                self.phase, self.period, self.loaded = "ready", period, days or math.inf
            if period != self.settings["period"]:
                self.save_settings(period=period)
        except Exception as exc:
            with self.lock:
                self.failure = exc
                if self.loaded:  # не вышло дочитать старые письма: остаёмся с тем, что уже есть
                    self.phase = "ready"
                else:
                    self.phase, self.login = "login", None

    def _fetch_all(self, session, login, missing, tabs):
        """Читает письма в несколько подключений: Gmail отвечает медленно, зато всем сразу."""
        queue, stop, own = deque(chunks(missing, FETCH_BATCH)), threading.Event(), self.address.lower()

        def work(session):
            while queue and not stop.is_set():
                try:
                    batch = queue.popleft()
                except IndexError:
                    return
                try:
                    fresh = session.run(lambda box: list(box.fetch(batch)))
                except BaseException:
                    queue.append(batch)  # прочитает другое подключение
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
                log(f"{type(exc).__name__}: {exc}")  # не страшно: остальные дочитают

        helpers = [threading.Thread(target=help_out, daemon=True)
                   for _ in range(min(SCAN_CONNECTIONS, len(queue)) - 1)]
        try:
            for helper in helpers:
                helper.start()
            work(session)
            for helper in helpers:
                helper.join()
            work(session)  # то, что не смогли прочитать помощники
        finally:
            with self.lock:
                stop.set()  # после сбоя помощники не должны дописывать письма в новый список

    def state(self, tab="", period=None):
        with self.lock:
            period = self.period if period is None else period
            result = {"phase": self.phase, "error": self.error, "done": self.done,
                      "total": self.total, "address": self.address, "google": bool(self.client), "limited": self.limited,
                      "period": period}
            messages = []
            if self.phase == "ready":
                messages = list(filter(in_view("", period), self.messages.values()))
                self.failure = None  # об ошибке достаточно сказать один раз
        result["tabs"] = Counter(m["tab"] for m in messages)
        groups = {}
        for message in messages:
            if tab in ("", message["tab"]):
                groups.setdefault(message["key"], []).append(message)
        result["services"] = [self._summary(key, group) for key, group in groups.items()]
        return result

    def _unsubscribe_targets(self, group):
        """Самое свежее письмо со способом отписки от каждого адреса: старые ссылки устаревают."""
        targets = {}
        for message in sorted(group, key=lambda m: m["date"]):
            if message["unsub"]["link"] or message["unsub"]["mail"]:
                targets[message["addr"]] = message
        return targets

    def _summary(self, key, group):
        names = Counter(m["name"] for m in group if m["name"])
        latest = max(group, key=lambda m: m["date"])
        targets = self._unsubscribe_targets(group)
        return {
            "key": key,
            "name": names.most_common(1)[0][0] if names else key,
            "count": len(group),
            "unread": sum(m["unread"] for m in group),
            "starred": sum(m["starred"] for m in group),
            "size": sum(m["size"] for m in group),
            "last": latest["date"],
            "bulk": sum(m["bulk"] for m in group) * 2 >= len(group),
            "unsub": len(targets.keys() - self.unsubscribed),
            # Пометки для отписки нет, но ссылка может быть в тексте. У писем от людей не ищем.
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
        """Сколько писем с таким текстом в теме у каждого сервиса."""
        text, shown = text.strip().lower(), in_view(tab, period)
        with self.lock:
            return Counter(m["key"] for m in self.messages.values()
                           if text and text in m["subject"].lower() and shown(m))

    def read_message(self, uid):
        with self.reader_lock:
            with self.lock:
                login, known = self.login, self.phase == "ready" and uid in self.messages
            if not known:
                raise UserError("Этого письма уже нет в списке.")
            if self.reader is None:
                self.reader = Session(login, self.uidvalidity)
            return parse_body(self.reader.run(lambda box: box.fetch_body(uid)))

    def _close_mover(self):
        if self.mover:
            self.mover.close()
            self.mover = None

    def _close_reader(self):
        if self.reader:
            self.reader.close()
            self.reader = None

    def find_link(self, key):
        """Ссылка отписки из текста последних писем сервиса. Результат запоминаем."""
        with self.lock:
            known = self.found  # после нового входа здесь будет другой словарь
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
        """Письма со звёздочкой не трогаем, даже если выбран весь сервис.

        У сервиса переносятся только письма из выбранной вкладки и за выбранный период."""
        uids, keys, shown = {int(u) for u in uids}, set(keys), in_view(tab, period)
        with self.trash_lock:
            with self.lock:
                if self.phase != "ready":
                    raise UserError("Сначала дождитесь конца проверки.")
                chosen = [u for u, m in self.messages.items()
                          if (u in uids or m["key"] in keys and shown(m)) and not m["starred"]]
            if not chosen:
                return {"moved": 0, "failed": 0}
            gone, starred = set(), set()

            def work(box):
                # Звёздочку могли поставить уже после проверки, поэтому смотрим ещё раз.
                box.conn.noop()
                starred.update(box.search("FLAGGED"))
                # Повтор безопасен: уже перенесённые письма Gmail просто не найдёт.
                for batch in chunks([u for u in chosen if u not in starred | gone], MOVE_BATCH):
                    gone.update(box.move(batch, place))
                if set(chosen) - starred - gone:
                    raise GmailError("Gmail не перенёс письма. Попробуйте ещё раз чуть позже.")

            try:
                if self.mover is None or self.mover.login is not self.login:
                    self._close_mover()
                    self.mover = Session(self.login, self.uidvalidity, readonly=False)
                self.mover.run(work)
            except TEMPORARY:
                if not gone:
                    raise
                # Часть писем ушла: ниже честно скажем, сколько перенесли и сколько осталось.
            finally:
                with self.lock:
                    for uid in gone:
                        self.messages.pop(uid, None)
                    for uid in starred & self.messages.keys():
                        self.messages[uid]["starred"] = True
            return {"moved": len(gone), "failed": len(set(chosen) - starred - gone)}

    def unsubscribe(self, keys, tab="", period=""):
        """Отписывает от выбранных сервисов. Что не вышло само, возвращает ссылкой."""
        keys, groups, shown = set(keys), {}, in_view(tab, period)
        with self.trash_lock:
            with self.lock:
                if self.phase != "ready":
                    raise UserError("Сначала дождитесь конца проверки.")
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
            letters = {}
            for message in targets:
                if message["addr"] not in status and message["unsub"]["mail"]:
                    try:
                        letter = unsubscribe_mail(message["unsub"]["mail"], self.address)
                    except ValueError:  # испорченный заголовок не должен мешать остальным
                        letter = None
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
                names = Counter(m["name"] for m in group if m["name"])
                result.append({"addr": key, "name": names.most_common(1)[0][0] if names else key,
                               "link": "", "key": key, "status": ""})
        for item in result:
            if not item["status"]:
                try:
                    item["link"] = item["link"] or self.find_link(item["key"])
                except Exception:
                    pass  # не смогли прочитать письмо: покажем сервис без ссылки
                item["status"] = "manual" if item["link"] else "failed"
        return result

    def logout(self):
        with self.trash_lock:
            with self.lock:
                if self.phase == "scanning":
                    raise UserError("Сначала дождитесь конца проверки.")
                self.phase, self.messages, self.login, self.failure, self.loaded = "login", {}, None, None, 0
            self._close_mover()
        with self.reader_lock:
            self._close_reader()


def explain(exc):
    if isinstance(exc, UserError):
        return str(exc)
    if isinstance(exc, (socket.gaierror, TimeoutError, ConnectionError, ssl.SSLError, imaplib.IMAP4.abort)):
        return tr("Нет связи с Gmail. Проверьте интернет, VPN или антивирус и попробуйте снова.")
    return tr("Что-то пошло не так: {}", f"{type(exc).__name__}: {exc}")


# ---------- локальная страница ----------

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
                                ("X-Content-Type-Options", "nosniff"), *extra):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def local(self):
            return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

        def allowed(self, given):
            # Чужие сайты в браузере не знают ключ, поэтому не смогут управлять почтой.
            return self.local() and hmac.compare_digest((given or "").encode(), token.encode())

        def redirect_uri(self):
            return f"http://127.0.0.1:{self.server.server_port}/oauth"

        def do_GET(self):
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path == "/" and self.allowed(query.get("t", [""])[0]):
                nonce = secrets.token_urlsafe(16)
                policy = (f"default-src 'none'; style-src 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                          "connect-src 'self'; img-src data: https:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
                return self.reply(200, PAGE.replace("__NONCE__", nonce).replace("__LANG__", app.settings["lang"]).encode(),
                                  "text/html; charset=utf-8", [("Content-Security-Policy", policy)])
            if url.path == "/oauth" and self.local():
                state, code, error = (query.get(x, [""])[0] for x in ("state", "code", "error"))
                following = app.google_return(state, code, error, self.redirect_uri())
                if following is not None:
                    return self.reply(302, b"", extra=[("Location", following or f"/?t={token}")])
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("Откройте страницу по ссылке из окна программы.")})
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
            self.reply(404, {"error": tr("Не найдено")})

        def do_POST(self):
            if not self.allowed(self.headers.get("X-Token")):
                return self.reply(403, {"error": tr("Откройте страницу по ссылке из окна программы.")})
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                view = data.get("tab", ""), data.get("period", "")
                if self.path == "/api/login":
                    app.start_scan(PasswordLogin(data["address"], data["password"]))
                    result = {}
                elif self.path == "/api/google":
                    result = {"url": app.google_url(self.redirect_uri())}
                elif self.path == "/api/client":
                    app.save_client(data)
                    result = {}
                elif self.path == "/api/lang":
                    app.set_language(data["lang"])
                    result = {}
                elif self.path == "/api/period":
                    app.set_period(data["period"])
                    result = {}
                elif self.path == "/api/trash":
                    result = app.move(data.get("uids", []), data.get("keys", []), "trash", *view)
                elif self.path == "/api/spam":
                    result = app.move(data.get("uids", []), data.get("keys", []), "spam", *view)
                elif self.path == "/api/find":
                    result = {"link": app.find_link(data["key"])}
                elif self.path == "/api/unsubscribe":
                    result = app.unsubscribe(data.get("keys", []), *view)
                elif self.path == "/api/logout":
                    app.logout()
                    result = {}
                else:
                    return self.reply(404, {"error": tr("Не найдено")})
                self.reply(200, result)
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
// Все тексты страницы на двух языках. Письма сюда не попадают, поэтому в текстах можно держать разметку.
const out=(url,text)=>`<a href="${url}" target="_blank" rel="noreferrer noopener">${text}</a>`;
// Форматы готовим один раз: создавать их для каждой строки списка очень медленно.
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
  if(turn!=asked)return; // уже отправлен более новый запрос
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

// Поиск слева: по отправителю и по темам его писем. Темы ищет программа, hits - сколько нашлось у кого.
const query=()=>$("find").value.trim().toLowerCase(),named=(s,q)=>(s.name+" "+s.key).toLowerCase().includes(q);
const byMail=s=>{const q=query();return !!q&&!!hits[s.key]&&!named(s,q)};
async function searchMessages(){
  const q=query(),from=view();let found={};
  if(q)try{found=await api("/api/search?"+from+"&q="+encodeURIComponent(q))}catch(e){toast(e.message)}
  if(q==query()&&from==view()){hits=found;drawServices()}}

// Цвет значка зависит только от адреса, поэтому у отправителя он всегда один и тот же.
function avatar(s){let h=0;for(const c of s.key)h=(h*31+c.codePointAt(0))%360;
  const a=el("span",{className:"ava",ariaHidden:"true"},(s.name.match(/[\p{L}\p{N}]/u)||["?"])[0].toUpperCase());a.style.setProperty("--h",h);return a}

// Длинный список рисуем частями: следующая появляется, когда докрутили до конца.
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
  // Полоска сравнивает отправителей по тому, что выбрано в сортировке.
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

// Старый список убираем сразу, чтобы нельзя было отметить письма другого отправителя.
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

// Отправитель не добавил кнопку отписки: ищем ссылку в тексте его последнего письма.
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

// mailNote - что написать вместо письма: "opening", "empty" или текст ошибки.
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

// Письмо показывается в изолированной рамке: скрипты в нём не работают, а картинки с чужих
// сайтов не грузятся без разрешения, потому что по ним отправитель узнаёт, что письмо открыли.
function showMail(pictures){
  const doc=new DOMParser().parseFromString(mailBody.html||"<pre></pre>","text/html");
  if(!mailBody.html){const pre=doc.querySelector("pre");pre.style.cssText="white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.5 'Segoe UI',sans-serif";
    mailBody.text.split(/(https?:\/\/[^\s<>"]+)/).forEach((t,i)=>pre.append(i%2?Object.assign(doc.createElement("a"),{href:t,textContent:t}):t))}
  const remote=/(?:src|srcset|background)\s*=\s*["']?\s*(?:https?:)?\/\/|url\(\s*["']?\s*(?:https?:)?\/\//i.test(mailBody.html);
  doc.querySelectorAll("script,base,meta,link,iframe,frame,object,embed").forEach(n=>n.remove());
  doc.querySelectorAll("a,area").forEach(a=>{if(!/^\s*(https?:|mailto:)/i.test(a.getAttribute("href")||""))a.removeAttribute("href");a.target="_blank";a.rel="noreferrer noopener"});
  const policy=`default-src 'none'; style-src 'unsafe-inline'; img-src data:${pictures?" https:; upgrade-insecure-requests":""}`;
  doc.head.prepend(Object.assign(doc.createElement("meta"),{httpEquiv:"Content-Security-Policy",content:policy}),
    Object.assign(doc.createElement("style"),{textContent:":root{color-scheme:light}body{margin:16px;font-family:'Segoe UI',sans-serif;overflow-wrap:break-word}img{max-width:100%}"}));
  $("pics").hidden=pictures||!remote;
  // Каждый раз новая рамка: если менять содержимое старой, письмо иногда остаётся пустым.
  const frame=el("iframe",{id:"mail",title:L.frame,srcdoc:"<!DOCTYPE html>"+doc.documentElement.outerHTML});
  frame.setAttribute("sandbox","allow-popups allow-popups-to-escape-sandbox");
  $("mail")?.remove();$("reader").append(frame)}

function confirmAsk(title,text,action){
  $("askTitle").textContent=title;$("askText").textContent=text;$("yes").textContent=action;
  $("ask").showModal();$("no").focus();
  // Событие close не используем: оно приходит с опозданием и может отменить уже следующий вопрос.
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
// Часть отмеченных сервисов может быть скрыта поиском, поэтому называем их в вопросе.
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
    parser = argparse.ArgumentParser(description=tr("Уборка Gmail от рассылок"))
    parser.add_argument("--port", type=int, default=0, help=tr("порт страницы (по умолчанию любой свободный)"))
    parser.add_argument("--no-browser", action="store_true", help=tr("не открывать браузер, только показать ссылку"))
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    token = secrets.token_urlsafe(24)
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app, token))
    server.daemon_threads = True
    url = f"http://127.0.0.1:{server.server_port}/?t={token}"
    print(tr("Страница программы: {}\nЧтобы закончить, закройте это окно или нажмите Ctrl+C.", url), flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
