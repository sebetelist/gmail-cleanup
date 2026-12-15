"""What the app knows and does: the scan, the list of senders, moving emails and unsubscribing."""

import json
import time
from base64 import urlsafe_b64encode
from collections import Counter, deque
from hashlib import sha256
from math import inf
from secrets import token_urlsafe
from threading import Event, Lock, Thread
from urllib.parse import urlencode

from . import common
from .common import HERE, TEMPORARY, GmailError, UserError, explain, log, save_file
from .emails import parse_body, service_key
from .gmail import MOVE_BATCH, Session, chunks
from .signin import GMAIL_SCOPE, GOOGLE_AUTH_URL, GoogleLogin, ask_google, load_client, read_account, store_client
from .texts import TEXTS
from .unsubscribe import find_unsubscribe_link, post_all, send_letters, unsubscribe_mail

SETTINGS_FILE = HERE / "settings.json"  # language, period and theme
FETCH_BATCH = 400
SCAN_CONNECTIONS = 4  # Gmail allows up to 15
LETTERS_LIMIT = 20  # unsubscribe emails to one sender at a time
REQUESTS_LIMIT = 100  # one-click requests to one sender at a time

PERIODS = {"": None, "30": 30, "365": 365, "1095": 1095}  # how many days to look back
THEMES = ("", "light", "dark")  # "" follows the system
FOLDER_LIMITS = (1000, 2000, 5000, 10000)  # the limits offered in Gmail settings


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
        self.last = None  # the last change, to undo it: (login, what, details), guarded by trash_lock
        self.client = load_client()
        self.pending = {}  # Google sign-ins in progress: state -> (verifier, address)

    @property
    def error(self):
        return explain(self.failure) if self.failure else ""

    def save_settings(self, **changes):
        self.settings.update(changes)
        save_file(SETTINGS_FILE, self.settings)

    def set_language(self, lang):
        common.language = lang if lang in TEXTS else "en"
        self.save_settings(lang=common.language)

    def set_theme(self, theme):
        self.save_settings(theme=theme if theme in THEMES else "")

    def save_client(self, data):
        self.client = store_client(data)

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
            session, inbox = Session(login), {}
            try:
                session.run(lambda box: None)  # sign in first: a wrong password must fail once, not twice
                # Each Gmail search takes seconds in a big mailbox: a second connection looks for Inbox meanwhile.
                finder = Thread(target=self._find_inbox, args=(login, inbox), daemon=True)
                finder.start()
                # One spare day: Gmail may start its day at a different time.
                tabs = session.run(lambda box: box.list_uids(days and days + 1))
                self.uidvalidity, count = session.uidvalidity, session.box.count
                finder.join()
                if inbox.get("uidvalidity") != self.uidvalidity:  # the second connection failed
                    inbox["uids"] = session.run(lambda box: box.inbox())
                uids = {uid: {"tab": tab, "inbox": uid in inbox["uids"]} for uid, tab in tabs.items()}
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

    @staticmethod
    def _find_inbox(login, found):
        try:
            with Session(login) as extra:
                found["uids"] = extra.run(lambda box: box.inbox())
                found["uidvalidity"] = extra.uidvalidity
        except Exception as exc:
            log(f"{type(exc).__name__}: {exc}")  # no harm: the first connection will search

    def _fetch_all(self, session, login, missing, known):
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
                    message.update(known[message["uid"]])  # its tab and whether it is in Inbox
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
            "inbox": sum(m["inbox"] for m in group),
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
        fields = ("uid", "gid", "size", "unread", "starred", "inbox", "addr", "subject", "date")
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

    def _chosen(self, uids, keys, tab, period, test):
        """Emails ticked one by one, or all emails of the ticked senders in the tab and period, that pass the test."""
        uids, keys, shown = {int(u) for u in uids}, set(keys), in_view(tab, period)
        with self.lock:
            if self.phase != "ready":
                raise UserError("still_reading")
            return [u for u, m in self.messages.items() if (u in uids or m["key"] in keys and shown(m)) and test(m)]

    def _change(self, work):
        """Run an action on the connection that may change the mailbox."""
        if self.mover is None or self.mover.login is not self.login:
            self._close_mover()
            self.mover = Session(self.login, self.uidvalidity, readonly=False)
        return self.mover.run(work)

    def _update(self, uids, **fields):
        with self.lock:
            for uid in self.messages.keys() & set(uids):
                self.messages[uid].update(fields)

    def _clear(self, field, change, what, uids, keys, tab, period):
        """Turn off "unread" or "inbox" for the chosen emails that have it, in Gmail and here."""
        with self.trash_lock:
            chosen = self._chosen(uids, keys, tab, period, lambda m: m[field])
            if chosen:
                self._change(lambda box: box.store(chosen, change, what))
                self._update(chosen, **{field: False})
                self.last = (self.login, field, (change, what, chosen))
            return {"done": len(chosen)}

    def mark_read(self, uids, keys, tab="", period=""):
        return self._clear("unread", "+FLAGS.SILENT", "(\\Seen)", uids, keys, tab, period)

    def archive(self, uids, keys, tab="", period=""):
        """Starred emails are archived too: they stay in All Mail, and with their star."""
        return self._clear("inbox", "-X-GM-LABELS", "(\\Inbox)", uids, keys, tab, period)

    def move(self, uids, keys, place, tab="", period=""):
        """Starred emails stay, even when the whole sender is selected.

        Only the sender's emails in the chosen tab and period are moved."""
        with self.trash_lock:
            chosen = self._chosen(uids, keys, tab, period, lambda m: not m["starred"])
            if not chosen:
                return {"moved": 0, "failed": 0}
            gone, starred = set(), set()
            since = self._change(lambda box: box.uidnext(place))  # the moved emails get numbers from here on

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
                self._change(work)
            except TEMPORARY:
                if not gone:
                    raise
                # Some emails moved: the result says how many did and how many are left.
            finally:
                with self.lock:
                    moved = [self.messages.pop(uid) for uid in gone & self.messages.keys()]
                    for uid in starred & self.messages.keys():
                        self.messages[uid]["starred"] = True
                self.last = (self.login, place, (since, moved))
            return {"moved": len(gone), "failed": len(set(chosen) - starred - gone)}

    def keep_latest(self, keys, count, tab="", period=""):
        """Move to Trash all but the newest emails of each chosen sender in the tab and period."""
        keys, shown, groups = set(keys), in_view(tab, period), {}
        with self.lock:
            for uid, m in self.messages.items():
                if m["key"] in keys and shown(m):
                    groups.setdefault(m["key"], []).append((m["date"], uid))
        old = [uid for group in groups.values() for _, uid in sorted(group, reverse=True)[max(1, int(count)):]]
        return self.move(old, [], "trash")

    def undo(self):
        """Take back the last move to Trash or Spam, archiving or marking as read. Only once."""
        with self.trash_lock:
            with self.lock:
                if self.phase != "ready":
                    raise UserError("still_reading")
            last, self.last = self.last, None
            if not last or last[0] is not self.login:  # nothing done yet, or it was another mailbox
                return {"done": 0, "failed": 0}
            _, what, details = last
            if what in ("unread", "inbox"):
                change, flag, uids = details
                opposite = ("-" if change[0] == "+" else "+") + change[1:]
                self._change(lambda box: box.store(uids, opposite, flag))
                self._update(uids, **{what: True})
                return {"done": len(uids), "failed": 0}
            since, moved = details[0], {int(m["gid"], 16): m for m in details[1]}  # by Gmail's ID: it stays
            start = self._change(lambda box: box.uidnext("all"))
            self._change(lambda box: box.restore(what, since, moved))
            found = self._change(lambda box: box.gids(start))  # the emails that came back have new numbers
            back = {uid: {**moved[gid], "uid": uid} for gid, uid in found.items() if gid in moved}
            archived = [uid for uid, m in back.items() if not m["inbox"]]
            if archived:  # they came back to Inbox
                self._change(lambda box: box.store(archived, "-X-GM-LABELS", "(\\Inbox)"))
            with self.lock:
                self.messages.update(back)
            return {"done": len(back), "failed": len(moved) - len(back)}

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
