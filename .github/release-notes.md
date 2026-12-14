See who floods your Gmail inbox, unsubscribe, and move what you don't need to Trash.

## What's new in 1.1.0

- No console window any more, only the page in your browser
- To quit, close the page: the app finishes what it is doing and stops by itself within half a minute
- The app has an icon, also on the browser tab
- With Python on Windows, `start.bat` makes a **Gmail Cleanup** shortcut with the icon, and says clearly if Python is missing or the ZIP isn't unpacked

If you still have 1.0.0, this version also brings the security and reliability fixes of [1.0.1](https://github.com/sebetelist/gmail-cleanup/releases/tag/v1.0.1).

To update, close the app, download the new file and put it in place of the old one. Your Google key stays.

## Download

- **Windows:** `GmailCleanup.exe`. Nothing to install: put it in its own folder and double-click it.
- **macOS, Linux, or Windows with Python 3.10+:** **Source code (zip)** below. Unpack it and run `python3 gmail_cleaner.py` in that folder.

Windows may say it doesn't recognize the app, because it isn't signed. Choose **More info**, then **Run anyway**. The file is built by GitHub from the code in this repository.

Before the first sign-in you create your own free Google key. [Here is how](https://github.com/sebetelist/gmail-cleanup#sign-in-with-google).

## What it does

- Groups emails by sender and shows the count, unread emails and size
- Searches by sender and subject, filters by Gmail tab and period
- Unsubscribes from mailing lists, or gives you the link
- Moves emails to Trash or Spam, never deletes them permanently
- English and Russian interface
