"""Reading emails: the sender, subject, date and unsubscribe header, and the text of the body."""

import re
from base64 import b64encode
from codecs import lookup
from datetime import timezone
from email import message_from_bytes
from email.header import decode_header
from email.message import Message
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import unquote

# Emails come from strangers, so these limits keep a hostile one from freezing the app.
HEADER_LIMIT = 10_000  # characters of a subject or a name
PICTURES_LIMIT = 30_000_000  # characters of inline pictures in one email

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

NO_ADDRESS = "?"  # key for emails without a sender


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
