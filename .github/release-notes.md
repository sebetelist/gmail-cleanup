See who floods your Gmail inbox, unsubscribe, and move what you don't need to Trash.

## What's new in 1.3.0

- **Mark as read** and **Archive** for the ticked senders or emails. Archived emails leave Inbox and stay in All Mail
- **Keep the newest…** keeps the number of newest emails you choose from each ticked sender and moves the older ones to Trash
- **Undo** the last move to Trash or Spam, archiving or marking as read
- Open in Gmail is a button next to Trash when you read an email
- While no sender is open, you see your totals and three steps to start
- A sender counts as a subscription after one mailing list email, as in Gmail
- Clearer bottom bar, aligned subjects, thin borders on cards in both themes
- If the senders, emails or search results can't be loaded, the app says why instead of saying it is closed
- Fixed: the name of the chosen tab disappeared when the mouse was over it
- Fixed: Keep the newest… closed without doing anything when no number was typed
- The app's code is split into readable files, so anyone can change it. Without the exe, start the app by double-clicking `gmail_cleaner.pyw`: `start.bat` is gone

`GmailCleanup.exe` 1.2.0 updates itself: open it and click **Update** in the note about the new version. Version 1.1.0 and older can't update themselves yet: close the app, download the new file and put it in place of the old one. Your Google key stays.

## Download

- **Windows:** `GmailCleanup.exe`. Nothing to install: put it in its own folder and double-click it.
- **macOS, Linux, or Windows with Python 3.10+:** **Source code (zip)** below. Unpack it and double-click `gmail_cleaner.pyw`, or run `python3 gmail_cleaner.pyw` in that folder.

Windows may say it doesn't recognize the app, because it isn't signed. Choose **More info**, then **Run anyway**. The file is built by GitHub from the code in this repository.

Before the first sign-in you create your own free Google key. [Here is how](https://github.com/sebetelist/gmail-cleanup#sign-in-with-google).

## What it does

- Groups emails by sender and shows the count, unread emails and size
- Searches by sender and subject, filters by Gmail tab and period
- Unsubscribes from mailing lists, or gives you the link
- Moves emails to Trash or Spam, archives them or marks them as read, and can undo it. Never deletes them permanently
- English and Russian interface
