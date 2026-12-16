"""Tests of Gmail Cleanup. They need neither a mailbox nor the internet.

Run:  python -m unittest tests
"""

import json
import random
import re
import time
import unittest
from hashlib import sha256
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

from cleanup import app, emails, gmail, server, signin, unsubscribe, updates
from cleanup.texts import TEXTS

META = b'1 (UID 7 X-GM-MSGID 255 RFC822.SIZE 900 FLAGS (\\Seen) INTERNALDATE " 1-Dec-2026 10:00:00 +0000"'


def parse(*lines, meta=META):
    return emails.parse_message(meta, "\r\n".join([*lines, "", ""]).encode("utf-8", "surrogateescape"))


def body(kind, text="x", *lines):
    return emails.parse_body("\r\n".join([f"Content-Type: {kind}", *lines, "", text]).encode())


class Parsing(unittest.TestCase):
    def test_message(self):
        message = parse("From: =?koi8-r?B?7cHHwdrJzg==?= <News@Mail.Shop.example>", "Subject: Big\r\n sale",
                        "Date: Mon, 30 Nov 2026 10:00:00 +0000",
                        "List-Unsubscribe: <mailto:u@shop.example>, <https://shop.example/u>",
                        "List-Unsubscribe-Post: List-Unsubscribe=One-Click")
        self.assertEqual((message["uid"], message["gid"], message["size"]), (7, "ff", 900))
        self.assertEqual((message["name"], message["addr"]), ("Магазин", "news@mail.shop.example"))
        self.assertEqual(message["subject"], "Big sale")
        self.assertEqual(message["got"] - message["date"], 86400)
        self.assertEqual(message["unsub"], {
            "link": "https://shop.example/u", "mail": "mailto:u@shop.example", "oneclick": True})
        self.assertFalse(message["unread"] or message["starred"])

    def test_subscriptions(self):
        def mail(sender, *headers):
            message = parse(f"From: {sender}", *headers)
            return {**message, "key": emails.service_key(message["addr"])}

        found = app.subscriptions([
            *[mail("teacher@school.example")] * 9,  # letters from a person
            mail("teacher@school.example", "List-Unsubscribe: <https://school.example/u>"),  # and one newsletter
            mail("news@forum.example", "List-Id: <talk.forum.example>"),
            mail("test@gmail.com")])
        self.assertEqual(found, {"school.example", "forum.example"})

    def test_date_before_1970(self):
        self.assertLess(parse("From: a@shop.example", meta=META.replace(b" 1-Dec-2026", b"31-Dec-1969"))["got"], 0)

    def test_senders(self):
        for address, key in {
            "news@mail.shop.example": "shop.example", "news@mail.shop.co.uk": "shop.co.uk",
            "news@shop.or.jp": "shop.or.jp", "test@gmail.com": "test@gmail.com",
            "test@yahoo.co.uk": "test@yahoo.co.uk", "writer@substack.com": "writer@substack.com",
            "x@...": emails.NO_ADDRESS, "": emails.NO_ADDRESS,
        }.items():
            self.assertEqual(emails.service_key(address), key)

    def test_attachments_and_pictures(self):
        mail = body("multipart/mixed; boundary=b", "\r\n".join([
            "--b", "Content-Type: text/html; charset=windows-1251", "Content-Transfer-Encoding: base64", "",
            "z/Do4uXyPGltZyBzcmM9ImNpZDpwIj4=",
            "--b", "Content-Type: image/png", "Content-ID: <p>", "Content-Transfer-Encoding: base64", "", "AAAA",
            "--b", "Content-Type: application/pdf",
            "Content-Disposition: attachment; filename*=utf-8''%D0%A1%D1%87%D1%91%D1%82.pdf", "", "x",
            "--b--"]))
        self.assertEqual(mail, {
            "html": 'Привет<img src="data:image/png;base64,AAAA">', "text": "", "files": ["Счёт.pdf"]})

    def test_unsubscribe_link_in_the_text(self):
        find = unsubscribe.find_unsubscribe_link
        link = "https://shop.example/leave"
        self.assertEqual(find({"html": f'<a href="https://shop.example">Shop</a> <a href="{link}">Opt out</a>'}), link)
        self.assertEqual(find({"html": f'To unsubscribe, click <a href="{link}">here</a>'}), link)
        self.assertEqual(find({"html": "", "text": f"Sale: https://shop.example\nTo unsubscribe: {link}."}), link)
        self.assertEqual(find({"html": f'<![broken[ <a href="{link}">Shop</a>'}), "")
        self.assertEqual(find({"html": '<a href="javascript:alert(1)">Unsubscribe</a>'}), "")


class HostileEmails(unittest.TestCase):
    """Anyone can send an email, so an odd one must neither stop the app nor keep it busy."""

    def setUp(self):
        self.start = time.monotonic()

    def tearDown(self):
        self.assertLess(time.monotonic() - self.start, 60)

    def test_headers(self):
        for line in ("From: " + "a:" * 5000, "From: " + "(" * 5000, "From: " + "<" * 100_000,
                     "From: =?undefined?q?x?= <a@b.example>", "Subject: =?undefined?q?x?=", "Subject: =?a\0b?q?x?=",
                     "Subject: =?punycode?q?" + "a" * 300_000 + "?=", "Subject: " + "=?utf-8?q?a?= " * 20_000,
                     "List-Unsubscribe: " + "<" * 100_000, "Date: " + "1" * 100_000):
            with self.subTest(line[:40]):
                self.assertEqual(parse(line)["uid"], 7)

    def test_bodies(self):
        long = "a" * 1_000_000
        for kind in ("text/plain; charset=undefined", "text/plain; charset=punycode",
                     f"text/plain; charset*=punycode''{long}", f"text/plain; name*=punycode''{long}",
                     f"text/plain; name*{'9' * 5000}*=x", f"multipart/mixed; boundary*=punycode''{long}",
                     "multipart/mixed; boundary*=undefined''x"):
            with self.subTest(kind[:50]):
                body(kind, long)

    def test_one_odd_email_does_not_stop_the_rest(self):
        box = object.__new__(gmail.Gmail)
        box.conn = Mock()
        box.conn.uid.return_value = "OK", [(META, b"Subject: one\r\n\r\n"), b")", (META, b"Subject: two\r\n\r\n"), b")"]
        with patch.object(emails, "parse_sender", Mock(side_effect=[ValueError, ("", ""), ("", "")])), \
                patch.object(gmail, "log"):
            self.assertEqual([message["subject"] for message in box.fetch([1, 2])], ["", "two"])

    def test_random_damage(self):
        dice = random.Random(1)
        encodings = ("utf-8", "koi8-r", "utf-7", "utf-16", "punycode", "idna", "undefined", "unicode_escape", "hex",
                     "x", "", "a\0b", "é")
        pieces = ("<", ">", "@", ":", ";", ",", '"', "\\", "(", ")", "=", "?=", "\r\n ", "\n", "\0", "\udcff", "é", " ",
                  "a@b.example", "%41", "''", "*0*=", "cid:p", "https://shop.example/u", "<![", "<!--", "</a>",
                  "<style>", "<a href='https://shop.example/u'>unsubscribe</a>", "--b", "--b--")

        def junk(size=8):
            return "".join(dice.choice(pieces) for _ in range(dice.randrange(size)))

        def word():
            return dice.choice((junk(), f"=?{dice.choice(encodings)}?{dice.choice('qb')}?{junk()}?="))

        def option(name):
            return dice.choice((f"; {name}={word()}", f'; {name}="{word()}"', f"; {name}*0*={junk()}",
                                f"; {name}*={dice.choice(encodings)}''{junk()}"))

        def part(depth=0):
            kind = dice.choice(("text/html", "text/plain", "image/png", "multipart/mixed", "message/rfc822", ""))
            packing = dice.choice(("base64", "quoted-printable", "x-uuencode", "8bit"))
            lines = [f"Content-Type: {kind}{option('charset')}; boundary=b", "Content-ID: <p>",
                     f"Content-Disposition: attachment{option('filename')}", f"Content-Transfer-Encoding: {packing}"]
            inside = ["--b\r\n" + part(depth + 1) for _ in range(dice.randrange(3))] if depth < 3 else []
            return "\r\n".join([*dice.sample(lines, dice.randrange(len(lines) + 1)), "", junk(30), *inside, ""])

        for _ in range(3000):
            lines = [f"{name}: {word()}{word()}" for name in ("From", "Subject", "Date", "List-Unsubscribe", "List-ID")]
            mail = part()
            with self.subTest(headers=lines, body=mail):
                message = parse(*lines)
                self.assertTrue(emails.service_key(message["addr"]))
                found = emails.parse_body(mail.encode("utf-8", "surrogateescape"))
                self.assertRegex(unsubscribe.find_unsubscribe_link(found), "^(https?://.+)?$")
                json.dumps([message, found], ensure_ascii=False).encode("utf-8", "replace")

    def test_unsubscribe_letter(self):
        def letter(link):
            return unsubscribe.unsubscribe_mail(link, "test@gmail.com")

        self.assertEqual(letter("mailto:leave@shop.example?subject=code%20123")["Subject"], "code 123")
        self.assertIsNone(letter("mailto:a@shop.example,b@shop.example"))
        # The letter goes out in the user's name, so the sender can't put words in their mouth.
        self.assertIsNone(letter("mailto:a@shop.example?body=" + "I%20owe%20you%20money%20" * 5))
        self.assertIsNone(letter("mailto:a@shop.example?subject=x%0d%0aBcc:%20b@shop.example")["Bcc"])

    def test_one_click_goes_to_public_websites_only(self):
        for host in ("localhost", "127.0.0.1", "192.168.1.1", "10.0.0.1", "169.254.169.254", "[::1]"):
            self.assertFalse(unsubscribe.post_one_click(f"https://{host}/"))
        self.assertFalse(unsubscribe.post_one_click("http://8.8.8.8/"))

    def test_one_click_does_not_wait_forever(self):
        def post(link):
            return not link.startswith("slow") or time.sleep(600)

        with patch.object(unsubscribe, "REQUEST_TIME", 0.1), patch.object(unsubscribe, "post_one_click", post):
            self.assertEqual(unsubscribe.post_all([*(f"slow {i}" for i in range(20)), "a", "b", "c"]), {"a", "b", "c"})


class Mailbox(unittest.TestCase):
    """Signing in, moving and unsubscribing with a mailbox in memory instead of Gmail."""

    def setUp(self):
        day, now = 86400, int(time.time())
        self.mail = {  # uid: (sender, tab, how long ago, starred)
            1: ("news@shop.example", "promotions", 5 * day, False),
            2: ("news@shop.example", "promotions", 5 * day, True),
            3: ("bills@shop.example", "updates", 5 * day, False),
            4: ("news@shop.example", "promotions", 200 * day, False),
            5: ("test@yahoo.com", "primary", 5 * day, False),
            6: ("test@gmail.com", "primary", 5 * day, False)}
        self.stored, self.trash = [], {}
        mail, stored, trash = self.mail, self.stored, self.trash

        class Box:
            uidvalidity, count = "1", len(mail)

            def __init__(self, login, readonly=True):
                self.conn = Mock()

            def list_uids(self, days):
                return {uid: tab for uid, (_, tab, _, _) in mail.items()}

            def inbox(self):
                return {uid for uid, (_, _, ago, _) in mail.items() if ago < 100 * day}

            def fetch(self, uids):
                for uid in uids:
                    sender, _, ago, starred = mail[uid]
                    message = parse(f"From: {sender}", f"List-Unsubscribe: <https://shop.example/{sender}>",
                                    "List-Unsubscribe-Post: List-Unsubscribe=One-Click")
                    yield {**message, "uid": uid, "gid": format(uid + 1000, "x"), "got": now - ago, "date": now - ago,
                           "starred": starred, "unread": True}

            def search(self, *criteria):
                return [uid for uid, (*_, starred) in mail.items() if starred]

            def move(self, uids, place):
                trash.update((uid, mail.pop(uid)) for uid in uids)
                return set(uids)

            def uidnext(self, place):
                return 100

            def restore(self, place, since, gids):  # an email comes back with its number + 100
                for gid in gids:
                    if gid - 1000 in trash:
                        mail[gid - 900] = trash.pop(gid - 1000)

            def gids(self, since):
                return {uid + 900: uid for uid in mail if uid >= since}

            def store(self, uids, change, what):
                stored.append((sorted(uids), change, what))

            def close(self, broken=False):
                pass

        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        files = Path(folder.name, "settings"), Path(folder.name, "key")
        for part, name, value in ((gmail, "Gmail", Box), (app, "SETTINGS_FILE", files[0]),
                                  (signin, "CLIENT_FILE", files[1])):
            change = patch.object(part, name, value)
            change.start()
            self.addCleanup(change.stop)
        self.app = app.App()
        self.scan()

    def scan(self):
        self.app.start_scan(signin.PasswordLogin("Test@gmail.com", "abcd abcd abcd abcd"))
        while self.app.phase == "scanning":
            time.sleep(0.01)

    def test_list(self):
        senders = {s["key"]: (s["count"], s["starred"]) for s in self.app.state()["services"]}
        self.assertEqual(senders, {"shop.example": (4, 1), "test@yahoo.com": (1, 0)})

    def test_inbox_without_a_second_connection(self):
        with patch.object(gmail.Gmail, "inbox", side_effect=[gmail.UserError("no_folders"), {1, 5}]), \
                patch.object(app, "log"):
            self.scan()
        self.assertEqual([s["inbox"] for s in self.app.state()["services"]], [1, 1])

    def test_a_wrong_password_is_tried_once(self):
        with patch.object(gmail, "Gmail", side_effect=gmail.UserError("bad_password")) as box:
            self.scan()
        self.assertEqual((self.app.phase, box.call_count), ("login", 1))

    def test_only_the_chosen_emails_move(self):
        result = self.app.move([], ["shop.example"], "trash", "promotions", "30")
        self.assertEqual((result, set(self.mail)), ({"moved": 1, "failed": 0}, {2, 3, 4, 5, 6}))

    def test_starred_emails_stay(self):
        self.mail[3] = (*self.mail[3][:3], True)  # starred in Gmail after it was read
        self.app.move([1, 2], ["shop.example"], "trash")
        self.assertEqual(set(self.mail), {2, 3, 5, 6})

    def test_mark_as_read(self):
        self.assertEqual(self.app.mark_read([5], ["shop.example"], "promotions"), {"done": 4})
        self.assertEqual(self.app.mark_read([5], ["shop.example"]), {"done": 1})
        self.assertEqual(self.stored, [([1, 2, 4, 5], "+FLAGS.SILENT", "(\\Seen)"), ([3], "+FLAGS.SILENT", "(\\Seen)")])

    def test_archive(self):
        self.assertEqual(self.app.archive([], ["shop.example"]), {"done": 3})  # the starred one too
        self.assertEqual(self.app.archive([5, 4], []), {"done": 1})  # 4 is not in Inbox
        self.assertEqual(self.stored, [([1, 2, 3], "-X-GM-LABELS", "(\\Inbox)"), ([5], "-X-GM-LABELS", "(\\Inbox)")])
        self.assertEqual([s["inbox"] for s in self.app.state()["services"]], [0, 0])

    def test_keep_the_newest(self):
        self.assertEqual(self.app.keep_latest(["shop.example"], 3, "promotions"), {"moved": 0, "failed": 0})
        self.assertEqual(self.app.keep_latest(["shop.example"], 2), {"moved": 2, "failed": 0})
        self.assertEqual(set(self.mail), {2, 3, 5, 6})  # 3 and the starred 2 are the newest, 1 and 4 went

    def test_undo(self):
        self.app.move([1, 3, 4], [], "trash")
        del self.trash[3]  # deleted from Trash for good
        self.assertEqual(self.app.undo(), {"done": 2, "failed": 1})
        self.assertEqual(set(self.mail), {2, 5, 6, 101, 104})
        self.assertEqual(self.stored, [([104], "-X-GM-LABELS", "(\\Inbox)")])  # 4 was not in Inbox
        self.assertEqual({m["uid"] for m in self.app.list_messages("shop.example")}, {2, 101, 104})
        self.assertEqual(self.app.undo(), {"done": 0, "failed": 0})  # only once
        self.app.mark_read([5], [])
        self.assertEqual(self.app.undo(), {"done": 1, "failed": 0})
        self.assertEqual(self.stored[-1], ([5], "-FLAGS.SILENT", "(\\Seen)"))
        self.assertTrue(self.app.list_messages("test@yahoo.com")[0]["unread"])

    def test_unsubscribe(self):
        with patch.object(unsubscribe, "post_one_click", lambda link: "news" in link):
            result = self.app.unsubscribe(["shop.example"])
        self.assertEqual({x["addr"]: x["status"] for x in result}, {
            "news@shop.example": "done", "bills@shop.example": "manual"})

    def test_broken_files(self):
        for text in ("", "[]", "null", '{"lang": [], "period": {}}', '{"installed": []}', "[" * 100_000):
            app.SETTINGS_FILE.write_text(text)
            signin.CLIENT_FILE.write_text(text)
            self.assertEqual((app.load_settings(), signin.load_client()),
                             ({"lang": "en", "period": "365", "theme": ""}, None))

    def test_remembers_the_theme(self):
        for asked, kept in (("dark", "dark"), ("light", "light"), ("purple", ""), ("", ""), ('"><script>', "")):
            self.app.set_theme(asked)
            self.assertEqual(app.load_settings()["theme"], kept)


class LocalPage(unittest.TestCase):
    def ask(self, path, **headers):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers=headers)
        return connection.getresponse()

    def setUp(self):
        with patch.object(app, "load_client", return_value=None):
            self.server = server.LocalServer(("127.0.0.1", 0), server.make_handler(app.App(), "k3y"))
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_only_with_the_token(self):
        self.assertEqual(self.ask("/").status, 403)
        self.assertEqual(self.ask("/?t=wrong").status, 403)
        self.assertEqual(self.ask("/api/state").status, 403)
        self.assertEqual(self.ask("/api/state", **{"X-Token": "k3y", "Host": "website.example"}).status, 403)
        self.assertEqual(json.load(self.ask("/api/state", **{"X-Token": "k3y"}))["phase"], "login")

    def test_a_failure_is_explained(self):
        for path in ("/api/state", "/api/messages", "/api/search"):
            with patch.object(app.App, "state", side_effect=RuntimeError), \
                    patch.object(app.App, "list_messages", side_effect=RuntimeError), \
                    patch.object(app.App, "search_subjects", side_effect=RuntimeError):
                answer = self.ask(path, **{"X-Token": "k3y"})
                self.assertEqual((answer.status, "error" in json.load(answer)), (400, True))

    def test_page(self):
        page = self.ask("/?t=k3y")
        self.assertEqual(page.status, 200)
        self.assertIn("default-src 'none'", page.headers["Content-Security-Policy"])
        html = page.read().decode()
        self.assertNotIn("k3y", html)
        self.assertNotIn("__", html)  # every blank is filled in
        texts = json.loads(re.search(r'<script id="texts" type="application/json">(.*?)</script>', html)[1])
        self.assertEqual(set(texts), {"en", "ru"})
        for path, kind in (("/style.css", "text/css"), ("/script.js", "text/javascript")):
            answer = self.ask(path)
            self.assertEqual((answer.status, answer.headers["Content-Type"].split(";")[0]), (200, kind))


class Quitting(unittest.TestCase):
    def setUp(self):
        for name, seconds in (("START_WAIT", 30), ("SIGN_IN_WAIT", 30), ("CLOSED_WAIT", 1)):
            patcher = patch.object(server, name, seconds)
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch.object(app, "load_client", return_value=None):
            self.app = app.App()
        self.server = server.LocalServer(("127.0.0.1", 0), server.make_handler(self.app, "k3y"))
        self.addCleanup(self.server.server_close)
        self.running = Thread(target=self.server.serve_forever, daemon=True)
        self.running.start()
        Thread(target=self.server.stop_when_closed, args=(self.app,), daemon=True).start()

    def open_page(self):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        connection.request("GET", "/api/open", headers={"X-Token": "k3y"})
        answer = connection.getresponse()
        self.assertEqual(answer.status, 200)
        return answer

    def stops(self, seconds):
        self.running.join(seconds)
        return not self.running.is_alive()

    def test_quits_after_the_last_page(self):
        self.assertFalse(self.stops(3), "the browser may need time to start")
        first, second = self.open_page(), self.open_page()
        first.close()
        self.assertFalse(self.stops(3), "one page is still open")
        second.close()
        self.assertTrue(self.stops(6))

    def test_waits_for_the_sign_in(self):
        self.app.pending = {"state": ("verifier", "")}
        self.open_page().close()
        self.assertFalse(self.stops(4), "the user is on Google's page")
        self.app.pending = {}
        self.assertTrue(self.stops(6))


class Updates(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = Path(folder.name) / "My app.exe"
        self.app.write_bytes(b"old")
        self.release = {"tag_name": "v9.0.0", "assets": [
            {"name": "GmailCleanup.exe", "state": "uploaded", "digest": "sha256:" + sha256(b"new").hexdigest()}]}
        self.file = b"new"
        self.start = Mock()
        self.start.return_value.wait.side_effect = updates.TimeoutExpired("app", 5)  # it keeps running
        for name, value in (("CAN_INSTALL", True), ("latest", None), ("installed", False), ("cleaning", True),
                            ("Popen", self.start),
                            ("download", lambda url, limit: json.dumps(self.release).encode()
                             if url == updates.LATEST else self.file)):
            patcher = patch.object(updates, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(updates.sys, "executable", str(self.app))
        patcher.start()
        self.addCleanup(patcher.stop)

    def files(self):
        return {path.name: path.read_bytes() for path in self.app.parent.iterdir()}

    def test_offers_only_newer_versions(self):
        self.assertEqual(updates.check()["version"], "9.0.0")
        for tag in ("v" + updates.VERSION, "v0.9.0", "v9.0", "v9.0.0/../x", "", None):
            updates.latest, self.release["tag_name"] = None, tag
            self.assertEqual(updates.check(), {}, tag)
            self.assertRaises(ValueError, updates.install)
        self.assertLess(updates.numbers("v1.9.0"), updates.numbers("v1.10.0"))

    def test_no_internet(self):
        with patch.object(updates, "download", side_effect=OSError), \
                patch.object(updates, "urlopen", side_effect=OSError):
            self.assertEqual(updates.check(), {})

    def test_without_the_api_only_a_link_is_offered(self):
        page = Mock(url=updates.REPO + "/releases/tag/v9.0.0")
        page.__enter__ = Mock(return_value=page)
        page.__exit__ = Mock(return_value=False)
        with patch.object(updates, "download", side_effect=OSError), \
                patch.object(updates, "urlopen", return_value=page):
            self.assertEqual(updates.check(), {"version": "9.0.0", "install": False,
                                               "link": updates.REPO + "/releases/tag/v9.0.0"})
        self.assertRaises(ValueError, updates.install)

    def test_only_a_complete_file_is_installed(self):
        complete = self.release["assets"][0]
        for asset in ({"state": "starter"}, {"digest": None}, {"name": "GmailCleanup.zip"}):
            updates.latest, self.release["assets"] = None, [{**complete, **asset}]
            self.assertFalse(updates.check()["install"], asset)
            self.assertRaises(ValueError, updates.install)

    def test_installs(self):
        updates.check()
        updates.install()
        self.assertEqual(self.files(), {"My app.exe": b"new", "My app.old": b"old"})
        self.start.assert_called_once()
        self.assertEqual(updates.check(), {})  # a second click installs nothing
        self.assertRaises(ValueError, updates.install)
        updates.clean_up()
        self.assertEqual(self.files(), {"My app.exe": b"new"})

    def test_keeps_the_old_app_if_something_fails(self):
        updates.check()
        self.file = b"damaged"
        self.assertRaises(ValueError, updates.install)
        self.file, self.start.side_effect = b"new", OSError
        self.assertRaises(OSError, updates.install)
        self.assertEqual(self.files(), {"My app.exe": b"old"})
        self.start.side_effect, self.start.return_value.wait.side_effect = None, None  # it quits at once
        self.assertRaises(OSError, updates.install)
        self.assertEqual(self.files(), {"My app.exe": b"old"})

    def test_waits_while_an_antivirus_holds_the_file(self):
        replace, calls = updates.os.replace, []

        def held_once(*paths):
            calls.append(paths)
            if len(calls) == 1:
                raise PermissionError
            replace(*paths)

        with patch.object(updates.os, "replace", held_once), patch.object(updates.time, "sleep"):
            updates.check()
            updates.install()
        self.assertEqual(self.files(), {"My app.exe": b"new", "My app.old": b"old"})


class Languages(unittest.TestCase):
    def test_every_text_is_translated(self):
        def shape(value):
            if isinstance(value, dict):
                return {name: shape(text) for name, text in value.items()}
            return re.findall(r"\{\w*\}|\]\(.*?\)", value)

        first, *others = TEXTS.values()
        for other in others:
            shapes = shape(first), shape(other)
            for one in shapes:
                one["page"].pop("forms")  # languages have different numbers of word forms
            self.assertEqual(*shapes)


if __name__ == "__main__":
    unittest.main()
