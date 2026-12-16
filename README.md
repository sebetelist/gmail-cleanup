<div align="center">

<img src="docs/banner.svg" alt="Gmail Cleanup">

<h3>See who floods your Gmail inbox, unsubscribe, and clear out what you don't need.</h3>

<p>
  <a href="https://github.com/sebetelist/gmail-cleanup/releases/latest"><img src="https://img.shields.io/github/v/release/sebetelist/gmail-cleanup?style=flat-square&color=0a7352&label=release" alt="release"></a>
  <a href="https://github.com/sebetelist/gmail-cleanup/actions"><img src="https://img.shields.io/github/actions/workflow/status/sebetelist/gmail-cleanup/release.yml?branch=main&style=flat-square&label=tests" alt="tests"></a>
  <a href="https://www.python.org/downloads/"><img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+"></a>
  <img src="https://img.shields.io/badge/Gmail-EA4335?style=flat-square&logo=gmail&logoColor=white" alt="Gmail">
  <img src="https://img.shields.io/badge/dependencies-none-0a7352?style=flat-square" alt="dependencies: none">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/sebetelist/gmail-cleanup?style=flat-square&color=0a7352&label=license" alt="license"></a>
</p>

<p>
  <a href="https://github.com/sebetelist/gmail-cleanup/releases/latest/download/GmailCleanup.exe"><img src="https://img.shields.io/badge/Download_for_Windows-0a7352?style=for-the-badge&logoColor=white&logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0iI2ZmZiI%2BPHBhdGggZD0iTTIgMmg5LjUwMHY5LjUwMEgyem0xMC41MDAgMEgyMnY5LjUwMGgtOS41MDB6TTIgMTIuNTAwaDkuNTAwVjIySDJ6bTEwLjUwMCAwSDIyVjIyaC05LjUwMHoiLz48L3N2Zz4%3D" alt="Download for Windows" height="42"></a>
  <a href="https://github.com/sebetelist/gmail-cleanup/archive/refs/heads/main.zip"><img src="https://img.shields.io/badge/macOS_and_Linux-24292f?style=for-the-badge&logoColor=white&logo=apple" alt="macOS and Linux" height="42"></a>
</p>

<p>Does Windows say “Windows protected your PC”? Click <b>More info</b>, then <b>Run anyway</b>.<br>
The app is free and isn't signed, so Windows doesn't know it yet. <a href="#download">More about this</a></p>

<p>
  <a href="README.md"><img src="https://img.shields.io/badge/English-0a7352?style=flat-square" alt="English"></a>
  <a href="README.ru.md"><img src="https://img.shields.io/badge/%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-555555?style=flat-square" alt="Русский"></a>
</p>

</div>

<p align="center">
  <img src="docs/screenshot.png" alt="Senders on the left, emails of the selected sender on the right" width="900">
</p>

<p align="center">The app runs on your own computer and opens as a page in your browser.</p>

## What it does

<table>
<tr>
<td width="33%" valign="top" align="center">
<h3>📊<br>Who sends the most</h3>
Emails grouped by sender: how many, how many unread, how much space.
</td>
<td width="33%" valign="top" align="center">
<h3>✂️<br>Unsubscribe</h3>
In one click where the mailing list allows it, otherwise you get the link.
</td>
<td width="33%" valign="top" align="center">
<h3>🧹<br>Clean up safely</h3>
Mark as read, archive, move to Trash or Spam, or keep only the newest. Nothing is deleted for good, Undo takes back the last step, and starred emails never go to Trash or Spam.
</td>
</tr>
<tr>
<td width="33%" valign="top" align="center">
<h3>🔎<br>Find anything</h3>
Search by sender and subject, filter by Gmail tab and period.
</td>
<td width="33%" valign="top" align="center">
<h3>🛡️<br>Read without tracking</h3>
Emails open in the app, images stay blocked until you ask.
</td>
<td width="33%" valign="top" align="center">
<h3>💻<br>Runs on your computer</h3>
No server in the middle: the app talks to Google directly.
</td>
</tr>
</table>

How it all works, with diagrams, is described in the [wiki](https://github.com/sebetelist/gmail-cleanup/wiki).

## Download

- **Windows:** [GmailCleanup.exe](https://github.com/sebetelist/gmail-cleanup/releases/latest/download/GmailCleanup.exe). There is nothing to install: put it in its own folder and double-click it.
- **macOS and Linux:** [the code as a ZIP](https://github.com/sebetelist/gmail-cleanup/archive/refs/heads/main.zip). You need [Python](https://www.python.org/downloads/) 3.10 or newer. Unpack it and run `python3 gmail_cleaner.pyw` in that folder. If you got Python for Mac from python.org, first open its folder in Applications and double-click `Install Certificates.command`: without it Python can't connect to Google.

Windows may say it doesn't recognize the app, because it isn't signed. Choose **More info**, then **Run anyway**. GitHub builds the file from the code in this repository. If you'd rather run the code itself, install [Python](https://www.python.org/downloads/) 3.10 or newer, download [the ZIP](https://github.com/sebetelist/gmail-cleanup/archive/refs/heads/main.zip), unpack it and double-click `gmail_cleaner.pyw`.

On some Windows 11 computers, Smart App Control blocks the app without a **Run anyway** button. Then run the code itself, as described above.

The app has no window of its own, only the page in your browser. To quit, close that page: the app stops by itself within half a minute.

## Sign in with Google

Google asks every app for a key. This repository doesn't include one, so you create your own. It's free, and you do it once.

1. [Create a project](https://console.cloud.google.com/projectcreate) with any name, for example `test`. Make sure it stays selected at the top of the page in the next steps.
2. Open [Branding](https://console.cloud.google.com/auth/branding) and click **Get started**. Enter a name and your email, choose **External** under **Audience**, and finish with **Create**.
3. Open [Audience](https://console.cloud.google.com/auth/audience). Under **Test users**, click **Add users** and add every Gmail address you want to clean (up to 100).
4. Open [Clients](https://console.cloud.google.com/auth/clients), click **Create client**, choose **Desktop app**, click **Create**, then **Download JSON**.
5. In the app, open **Set up Google sign-in** and choose the downloaded file.

Then click **Sign in with Google**. Google will warn that it hasn't verified the app. That is expected for a project in testing: the app uses your own key, so choose **Continue**.

| Google says | What to do |
| --- | --- |
| `access_denied` (403) | Add this address under **Test users** (step 3). |
| `client_user_mismatch` (403) | The key was made in Personal mode and works for one account only. Create a key with the steps above. |

### Without a Google key

Turn on [2-Step Verification](https://myaccount.google.com/security), create an [app password](https://myaccount.google.com/apppasswords), and choose **Sign in with an app password** in the app.

## Privacy

- The app talks to Google directly, and your mail goes nowhere else.
- At the start it asks GitHub whether there is a new version. GitHub sees your IP address, as any website does, but nothing about your mail. Nothing is installed until you click **Update**.
- Your sign-in is kept in memory only and is gone when you close the app.
- Two files are saved next to the app: `google_client.json` (your Google key) and `settings.json` (language, period and theme). Don't share `google_client.json`.
- When you unsubscribe, the app contacts the sender's website or sends them an email from your address.
- To take back the access you gave, remove it on the [connections page](https://myaccount.google.com/connections) of your Google account, or delete the [app password](https://myaccount.google.com/apppasswords).

## For developers

The app uses only the Python standard library. `gmail_cleaner.pyw` starts it, and its code is in the `cleanup` folder, one file for each part of the work: `emails.py` reads emails, `gmail.py` talks to Gmail, `signin.py` signs in, `unsubscribe.py` unsubscribes, `app.py` keeps the list of senders and moves emails, and `server.py` serves the page you see in the browser. The page is in the `page` folder: `index.html` holds its parts, `style.css` how it looks and `script.js` what it does. What they share is in `common.py`, all English and Russian texts are in `texts.py`, and the check for new versions is in `updates.py`.

`python -m unittest tests` runs the tests. They need neither a mailbox nor the internet, and GitHub runs them on Windows, macOS and Linux after every push to `main`. Before a release, change `VERSION` in `cleanup/updates.py`. If you then push the same version as a tag, such as `v1.2.3`, GitHub also publishes a release with the `.exe` and the text from `.github/release-notes.md`.

## License

[MIT](LICENSE). This project is not affiliated with Google. Gmail is a trademark of Google LLC.

---

<div align="center">

If the app helped you, give it a ⭐

</div>
