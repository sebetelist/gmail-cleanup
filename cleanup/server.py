"""The page in the browser and the requests it sends to the app."""

import json
import sys
import time
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from secrets import token_urlsafe
from socket import SO_REUSEADDR, SOL_SOCKET
from threading import Lock
from urllib.parse import parse_qs, urlsplit

from . import updates
from .common import explain, log, tr
from .signin import PasswordLogin
from .texts import TEXTS

START_WAIT, SIGN_IN_WAIT, CLOSED_WAIT = 300, 900, 20  # seconds without an open page before the app quits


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
                policy = (f"default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'nonce-{nonce}'; "
                          "connect-src 'self'; img-src data: https:; base-uri 'none'; form-action 'none'; "
                          "frame-ancestors 'none'")
                page = (PAGE.replace("__NONCE__", nonce).replace("__LANG__", app.settings["lang"])
                        .replace("__THEME__", app.settings["theme"]))
                return self.reply(200, page.encode(), "text/html; charset=utf-8",
                                  [("Content-Security-Policy", policy)])
            if url.path in FILES and self.local():  # how the page looks and what it does: nothing secret
                return self.reply(200, *FILES[url.path])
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
                return self.answer(lambda: app.state(view[0]))
            if url.path == "/api/messages":
                return self.answer(lambda: app.list_messages(query.get("key", [""])[0], *view))
            if url.path == "/api/search":
                return self.answer(lambda: app.search_subjects(query.get("q", [""])[0], *view))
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
            "/api/read": lambda self, data, view: app.mark_read(data.get("uids", []), data.get("keys", []), *view),
            "/api/archive": lambda self, data, view: app.archive(data.get("uids", []), data.get("keys", []), *view),
            "/api/keep": lambda self, data, view: app.keep_latest(data.get("keys", []), data.get("count", 1), *view),
            "/api/undo": lambda self, data, view: app.undo(),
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


# The page is in the page folder. In the packed app the folder is unpacked next to the code.
FOLDER = Path(__file__).with_name("page")
# The texts are put in the page. Escaped "<" can't end the script element that holds them.
PAGE = (FOLDER / "index.html").read_text(encoding="utf-8").replace("__TEXTS__", json.dumps(
    {lang: texts["page"] for lang, texts in TEXTS.items()}, ensure_ascii=False).replace("<", "\\u003c"))
FILES = {"/style.css": ((FOLDER / "style.css").read_bytes(), "text/css; charset=utf-8"),
         "/script.js": ((FOLDER / "script.js").read_bytes(), "text/javascript; charset=utf-8")}
