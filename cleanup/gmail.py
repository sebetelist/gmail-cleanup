"""Talking to Gmail: finding, reading and moving emails."""

import imaplib
import re
import time
from datetime import datetime, timedelta
from ssl import create_default_context

from .common import TEMPORARY, GmailError, UserError, log, server_text, tr
from .emails import parse_message

IMAP_HOST = "imap.gmail.com"
RETRY_PAUSES = (0.3, 2)  # seconds to wait before each retry
IDLE_LIMIT = 120  # reconnect after this many idle seconds
MOVE_BATCH = 400
BODY_LIMIT = 4_000_000  # read only the start, to skip heavy attachments

# The list of email IDs arrives as one line, which exceeds the default limit in large mailboxes.
imaplib._MAXLINE = 50_000_000

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
TABS = ("promotions", "social", "updates", "forums")  # Gmail tabs, the rest is "primary"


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
        self.conn, self.readonly = open_connection(), readonly
        try:
            login.imap(self.conn)
            folders = self._folders()
            self.folders = {"all": folders.get("\\all"), "trash": folders.get("\\trash"), "spam": folders.get("\\junk")}
            if not self.folders["all"] or not self.folders["trash"]:
                raise UserError("no_folders")
            self.uidvalidity = self.open("all")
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

    def folder(self, place):
        if not self.folders[place]:
            raise UserError("no_spam_folder")
        return self.folders[place]

    def open(self, place):
        """Open a folder and return its UIDVALIDITY: while it stays the same, emails keep their numbers."""
        self.count = int(self._ok(self.conn.select(self.folder(place), readonly=self.readonly))[0] or 0)
        return self.conn.response("UIDVALIDITY")[1]

    def uidnext(self, place):
        """Emails that come to the folder from now on get this number or a bigger one."""
        data = self._ok(self.conn.status(self.folder(place), "(UIDNEXT)"))
        return int(re.search(rb"UIDNEXT (\d+)", data[0])[1])

    def gids(self, since):
        """Gmail's ID and the number of each email in the open folder, from number since on."""
        found = {}
        for line in self._ok(self.conn.uid("FETCH", f"{since}:*", "(X-GM-MSGID)")) if self.count else ():
            gid = re.search(rb"X-GM-MSGID (\d+)", line) if isinstance(line, bytes) else None
            uid = gid and re.search(rb"UID (\d+)", line)
            if uid:
                found[int(gid[1])] = int(uid[1])
        return found

    def restore(self, place, since, gids):
        """Move emails back to Inbox from Trash or Spam, where they got numbers from since on."""
        self.open(place)
        found = self.gids(since)
        for batch in chunks(sorted(found[g] for g in gids if g in found), MOVE_BATCH):
            self._ok(self.conn.uid("MOVE", uid_set(batch), "INBOX"))
        if self.open("all") != self.uidvalidity:
            raise UserError("renumbered")

    def search(self, *criteria):
        data = self._ok(self.conn.uid("SEARCH", *criteria))
        return [int(x) for x in b" ".join(d for d in data if d).split()]

    def list_uids(self, days):
        """All emails of the period except sent and drafts, with the Gmail tab of each and whether it is in Inbox."""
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
        inbox = set(self.search("X-GM-RAW", '"in:inbox"'))
        return {uid: {"tab": tab, "inbox": uid in inbox} for uid, tab in tabs.items()}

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
        gone = set()
        for batch in chunks(sorted(uids), MOVE_BATCH):
            ids = uid_set(batch)
            self._ok(self.conn.uid("MOVE", ids, self.folder(place)))
            left = self.search("UID", ids)
            if left and place == "trash":
                self._ok(self.conn.uid("STORE", uid_set(left), "+X-GM-LABELS", "(\\Trash)"))
                left = self.search("UID", ids)
            gone.update(set(batch) - set(left))
        return gone

    def store(self, uids, change, what):
        """Change flags or labels: ("+FLAGS.SILENT", "(\\Seen)") marks emails as read."""
        for batch in chunks(sorted(uids), MOVE_BATCH):
            self._ok(self.conn.uid("STORE", uid_set(batch), change, what))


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
