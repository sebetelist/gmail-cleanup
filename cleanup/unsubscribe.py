"""Unsubscribing: finding the link in an email, one-click requests and unsubscribe emails."""

import re
from email.message import EmailMessage
from html.parser import HTMLParser
from ipaddress import ip_address
from smtplib import SMTP_SSL, SMTPException, SMTPRecipientsRefused, SMTPResponseException
from socket import SOCK_STREAM, getaddrinfo
from ssl import create_default_context
from threading import Thread
from urllib.parse import unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .common import UserError

SMTP_HOST = "smtp.gmail.com"
# Emails come from strangers, so these limits keep a hostile one from freezing the app.
LINKS_LIMIT = 2000  # links of one email to look through
REQUEST_TIME = 30  # seconds to wait for one website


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
