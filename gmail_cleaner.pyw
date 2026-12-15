"""Gmail Cleanup: see who writes to you, unsubscribe, and move the rest to Trash.

Run:  double-click this file in Windows, or run  python3 gmail_cleaner.pyw
Needs only Python 3.10+, no third-party packages. The code is in the cleanup folder.

The app opens a page in the browser but runs on this computer only. The Google sign-in or
app password stays in memory until the app closes and is sent to Google only. Two files are
saved next to the app: google_client.json with your key for the "Sign in with Google" button
(it gives no access to mail by itself) and settings.json with the language and period.
Emails are never deleted permanently, they are moved to Trash.
When unsubscribing, the app contacts the sender's website or sends them an email from your address.
"""

import sys
from argparse import ArgumentParser
from secrets import token_urlsafe
from threading import Thread
from webbrowser import open as open_browser


def show_error(text):
    """Without a console a message box is the only way to say that the app didn't start."""
    if sys.platform == "win32" and sys.stderr is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, "Gmail Cleanup", 0x10)
    else:
        print(text, file=sys.stderr, flush=True)


def main():
    # The code in the cleanup folder is loaded after these checks, so that they can say what is wrong.
    if sys.version_info < (3, 10):
        show_error("Gmail Cleanup needs Python 3.10 or newer: https://www.python.org/downloads/")
        return 1
    try:
        from cleanup import common
        from cleanup.app import App
        from cleanup.common import tr
        from cleanup.server import LocalServer, make_handler
    except ModuleNotFoundError as error:
        if error.name != "cleanup":
            raise
        show_error("Unpack the whole ZIP first, then start gmail_cleaner.pyw in the unpacked folder.")
        return 1

    app = App()
    common.language = app.settings["lang"]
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
        sys.exit(main())
    except Exception as error:
        show_error(f"{type(error).__name__}: {error}")
        sys.exit(1)
