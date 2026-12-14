# Gmail Cleanup

[Русская версия](README.ru.md)

See who floods your Gmail inbox, unsubscribe, and move what you don't need to Trash.
The app runs on your own computer and opens as a page in your browser. The interface is in English, with a switch to Russian at the top.

![Senders on the left, emails of the selected sender on the right](docs/screenshot.png)

## Download

- **Windows:** [GmailCleanup.exe](https://github.com/sebetelist/gmail-cleanup/releases/latest/download/GmailCleanup.exe). There is nothing to install: put it in its own folder and double-click it.
- **macOS and Linux:** [the code as a ZIP](https://github.com/sebetelist/gmail-cleanup/archive/refs/heads/main.zip). You need [Python](https://www.python.org/downloads/) 3.10 or newer. Unpack it and run `python3 gmail_cleaner.py` in that folder. If you got Python for Mac from python.org, first open its folder in Applications and double-click `Install Certificates.command`: without it Python can't connect to Google.

Windows may say it doesn't recognize the app, because it isn't signed. Choose **More info**, then **Run anyway**. GitHub builds the file from the code in this repository. If you'd rather run the code itself, download [the ZIP](https://github.com/sebetelist/gmail-cleanup/archive/refs/heads/main.zip), unpack it and double-click `start.bat`.

To quit, close the program window.

## What it does

- Groups emails by sender and shows how many there are, how many are unread and how much space they take.
- Searches by sender and subject, and filters by Gmail tab and period.
- Opens emails inside the app, with images blocked until you ask for them.
- Unsubscribes from mailing lists, or gives you the link when the website needs you to do it.
- Moves emails to Trash or Spam. It never deletes them permanently, and starred emails stay where they are.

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

- The app talks to Google directly. There is no other server.
- Your sign-in is kept in memory only and is gone when you close the app.
- Two files are saved next to the app: `google_client.json` (your Google key) and `settings.json` (language and period). Don't share `google_client.json`.
- When you unsubscribe, the app contacts the sender's website or sends them an email from your address.
- To take back the access you gave, remove it on the [connections page](https://myaccount.google.com/connections) of your Google account, or delete the [app password](https://myaccount.google.com/apppasswords).

## For developers

The app uses only the Python standard library. The logic is in `gmail_cleaner.py`, the page you see in the browser is in `page.html`, and all English and Russian texts are in `texts.py`.

`python -m unittest tests` runs the tests. They need neither a mailbox nor the internet, and GitHub runs them on Windows, macOS and Linux after every push. If you push a tag such as `v1.2.3`, GitHub also publishes a release with the `.exe` and the text from `.github/release-notes.md`.

## License

[MIT](LICENSE). This project is not affiliated with Google. Gmail is a trademark of Google LLC.
