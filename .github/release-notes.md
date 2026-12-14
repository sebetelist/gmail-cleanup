See who floods your Gmail inbox, unsubscribe, and move what you don't need to Trash.

## What's new in 1.0.1

This version fixes security and reliability problems, so please update from 1.0.0.

- One odd email, for example with a broken encoding or a date before 1970, no longer stops the whole mailbox from being read
- Emails made to freeze the app no longer freeze it, and a website that never finishes its answer no longer blocks unsubscribing
- On Windows, another program can no longer listen on the app's local port
- A mailing list can no longer make the app send a long text of its own in your name when you unsubscribe
- People with addresses such as yahoo.co.uk, gmx.net or orange.fr, and newsletters from services such as Substack, are now separate senders instead of one
- A damaged settings file no longer keeps the app from starting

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
