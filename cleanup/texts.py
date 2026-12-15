"""All texts of Gmail Cleanup in English and Russian. There is no logic here.

What can be used inside a text:
  {}                   a value as it is: a name, an address, an error
  {number}             a number, written the way the language does it (page only)
  {emails}, {senders}  a number with the right word from "forms": 1 email, 5 emails (page only)
  [text](address)      a link (page only)

To add a language, copy one of the dictionaries, translate it and add it to TEXTS.
"""

ENGLISH = {
    # errors and the program window
    "app": {
        "no_password": "Enter your email address and app password.",
        "latin_only": "The address or password contains non-Latin characters. Check your keyboard layout.",
        "bad_password": (
            "Gmail rejected the sign-in. You need a 16-character app password, not your regular password. Gmail "
            "said: {}"),
        "no_mail_access": "Google did not grant access to your mail. Sign in again and allow access to Gmail.",
        "no_address": "Google did not share your email address. Try signing in again.",
        "google_rejected": "Gmail rejected the Google sign-in. Gmail said: {}",
        "google_expired": "Your Google sign-in has expired. Sign in again.",
        "bad_client": "Google did not recognize the app. Check the Client ID and Client secret in the sign-in setup.",
        "google_error": "Google returned an error: {}",
        "google_offline": "Can't reach Google. Check your internet connection or VPN and try again.",
        "wrong_file": "That's not the right file. Choose the JSON downloaded from Google Cloud.",
        "website_client": "This client was created for a website. Create a new one with the type Desktop app.",
        "bad_client_id": "The Client ID must end with .apps.googleusercontent.com",
        "no_folders": (
            "Can't see the All Mail and Trash folders. In Gmail, open Settings → Labels and turn on \"Show in "
            "IMAP\" for both."),
        "gmail_error": "Gmail returned an error: {}",
        "email_gone": "This email is no longer in your mailbox.",
        "no_spam_folder": (
            "Can't see the Spam folder. In Gmail, open Settings → Labels and turn on \"Show in IMAP\" for it."),
        "renumbered": "Gmail has renumbered your emails. Sign out and sign in again.",
        "no_client": "Set up Google sign-in first.",
        "unknown_period": "Unknown period.",
        "google_cancelled": "Google sign-in was cancelled.",
        "google_failed": "Google did not complete the sign-in: {}",
        "already_reading": "Your mail is already being read.",
        "not_in_list": "This email is no longer in the list.",
        "still_reading": "Wait until your mail has been read.",
        "not_moved": "Gmail did not move the emails. Try again in a moment.",
        "gmail_offline": "Can't reach Gmail. Check your internet connection, VPN or antivirus and try again.",
        "unknown_error": "Something went wrong: {}",
        "use_link": "This link no longer works. Start the app again: it opens the page by itself.",
        "no_browser": "Can't open the browser. Open this address yourself:\n{}",
        "not_found": "Not found",
        "retrying": "failed, trying again: {}",
        "started": "The app is open at: {}\nTo stop, close this window or press Ctrl+C.",
        "help_port": "page port (any free port by default)",
        "help_no_browser": "don't open the browser, just show the link",
        "about": "Clean mailing lists out of Gmail",
    },
    # the page in the browser
    "page": {
        "language": "English",
        "locale": "en-US",
        "title": "Gmail Cleanup",
        "intro": (
            "See who floods your inbox, unsubscribe, and clear out what you don't need. The app runs on this "
            "computer and talks to Google directly. To quit, just close this page."),
        "google": "Sign in with Google",
        "warn": (
            "Google will ask you to confirm the sign-in, then access to your mail. If it warns that the app isn't "
            "verified, choose Continue: it's your own key."),
        "setup": "Set up Google sign-in (once)",
        "setupWhy": "Google asks every app for a key. You create your own, so only you have access to your mail.",
        "step1": (
            "[Create a project](https://console.cloud.google.com/projectcreate) with any name, for example “test”. "
            "Make sure it stays selected at the top of the page in the next steps."),
        "step2": (
            "Open [Branding](https://console.cloud.google.com/auth/branding) and click Get started. Enter a name "
            "and your email, choose External under Audience, and finish with Create."),
        "step3": (
            "Open [Audience](https://console.cloud.google.com/auth/audience). Under Test users, click Add users and "
            "add every Gmail address you want to clean (up to 100)."),
        "step4": (
            "Open [Clients](https://console.cloud.google.com/auth/clients), click Create client, choose Desktop "
            "app, click Create, then Download JSON."),
        "step5": "Choose the downloaded file here.",
        "jsonFile": "JSON file from Google",
        "orId": "Or paste the Client ID",
        "save": "Save",
        "passLogin": "Sign in with an app password",
        "address": "Gmail address",
        "password": "App password",
        "signIn": "Sign in",
        "passNote": (
            "Create the 16-letter password on the [app passwords page](https://myaccount.google.com/apppasswords). "
            "You need [2-Step Verification](https://myaccount.google.com/security) turned on."),
        "reading": "Reading your mail",
        "logout": "Sign out",
        "toDark": "Dark theme",
        "toLight": "Light theme",
        "tabs": "Gmail tab",
        "archived": "Archive included, so Gmail may show fewer",
        "period": "Show emails from",
        "p30": "Last month",
        "p365": "Last year",
        "p1095": "Last 3 years",
        "pAll": "All time",
        "senders": "Senders",
        "emails": "Emails",
        "find": "Sender or subject",
        "sort": "Sort by",
        "byCount": "Most emails",
        "byUnread": "Most unread",
        "bySize": "Most space",
        "byLast": "Newest first",
        "onlyBulk": "Subscriptions only",
        "unsub": "Unsubscribe",
        "toSpam": "Spam",
        "toTrash": "Trash",
        "markRead": "Mark as read",
        "toArchive": "Archive",
        "space": "Space used",
        "how1": "Click a sender to see their emails",
        "how2": "Tick the senders or emails you don't need",
        "how3": "Unsubscribe, or move them to Spam or Trash",
        "trashKept": "Emails stay in Trash for 30 days, so you can get them back.",
        "all": "All",
        "findMsg": "Search by subject",
        "back": "← Back to list",
        "pictures": "Show images",
        "inGmail": "Open in Gmail",
        "cancel": "Cancel",
        "report": "Unsubscribe results",
        "ok": "Got it",
        "forms": {
            "emails": {"one": "email", "other": "emails"},
            "senders": {"one": "sender", "other": "senders"},
        },
        "kb": "{} KB",
        "mb": "{} MB",
        "noDate": "no date",
        "noAddress": "no address",
        "noSubject": "(no subject)",
        "noName": "unnamed",
        "closed": "The app is closed. Start it again.",
        "updateAsk": "Version {} is out. The app will restart, and you will sign in again.",
        "updateLink": "Version {} is out.",
        "updateNow": "Update",
        "updateOpen": "Open the download page",
        "updateLater": "Later",
        "updateWait": "Downloading the new version…",
        "updateBusy": "Wait until the current action is finished, then update.",
        "updateFailed": "The update didn't work, the app stays as it was. You can download the new version yourself.",
        "updateDone": "The app is updated",
        "updateDoneText": "The new version opens in a new tab. You can close this one.",
        "connecting": "Connecting to Gmail…",
        "progress": "{number} of {number} emails read",
        "tabNames": {
            "": "All tabs",
            "primary": "Primary",
            "promotions": "Promotions",
            "social": "Social",
            "updates": "Updates",
            "forums": "Forums",
        },
        "limit": (
            "Gmail seems to show apps only your latest {number} emails, so some mail is missing here. Open "
            "[Forwarding and POP/IMAP settings]({}), under “Folder size limits” choose “Do not limit”, save, then "
            "sign in to this app again."),
        "pick": "Select: {}",
        "unsubSent": "unsubscribe sent",
        "bulk": "subscription",
        "found": "Found: {emails}",
        "unread": "{number} unread",
        "nothing": "Nothing found.",
        "noMail": "No emails in this period.",
        "pickHint": "Tick the senders you don't need",
        "unsubDone": "Unsubscribe sent",
        "unsubAt": "Unsubscribe at {}",
        "site": "the website",
        "searching": "Looking for an unsubscribe link…",
        "noLink": "No unsubscribe link",
        "starred": " · starred, won't be deleted",
        "loading": "Loading emails…",
        "picked": "{emails} selected",
        "readHint": "Click a subject to read the email",
        "opening": "Opening the email…",
        "files": "Attachments: {}. Download them in Gmail.",
        "empty": "This email has no text.",
        "frame": "Email text",
        "places": {
            "trash": {
                "ask": "Move {emails} to Trash?",
                "done": "Moved to Trash: ",
                "about": "Gmail keeps Trash for 30 days, and you can restore emails until then. ",
            },
            "spam": {
                "ask": "Move {emails} to Spam?",
                "done": "Moved to Spam: ",
                "about": (
                    "Gmail will remember the sender, so their new emails may go to Spam too. Don't do this with "
                    "your bank or services where you have an account. Gmail deletes spam after 30 days. "),
            },
        },
        "moving": "Moving emails…",
        "failed": ". Could not move: {number}",
        "saving": "Saving the change in Gmail…",
        "readDone": "Marked as read: {emails}",
        "archiveDone": "Archived: {emails}. They are still in All Mail.",
        "undo": "Undo",
        "undoing": "Undoing…",
        "undone": "Undone: {emails}",
        "notUndone": ". Could not undo: {number}",
        "names": "Senders: {}. ",
        "namesMore": "Senders: {} and {number} more. ",
        "wholeSender": "This moves all of their emails, not just the ones found. ",
        "keepStars": "Starred emails ({number}) will stay.",
        "askUnsub": "Unsubscribe from mailing lists ({number})?",
        "aboutUnsub": (
            "The app will contact the senders' websites and, where needed, send an email from your address. Don't "
            "unsubscribe from senders you don't know: it tells them your address is in use."),
        "unsubbing": "Unsubscribing, this can take a minute…",
        "unsubAlready": "You have already unsubscribed from these.",
        "unsubSentTo": "Requests sent: {number} of {number}.",
        "unsubSlow": " Emails may keep coming for a few days.",
        "unsubLinks": " Where there is a link, open it and unsubscribe on the website.",
        "unsubNoLinks": " Where there is no link, use the Spam button.",
        "needSetup": "Set up sign-in first: follow the steps below.",
        "saved": "Done. Now click “Sign in with Google”",
    },
}

RUSSIAN = {
    # errors and the program window
    "app": {
        "no_password": "Введите адрес почты и пароль приложения.",
        "latin_only": "В адресе или пароле есть нелатинские символы. Проверьте раскладку.",
        "bad_password": (
            "Gmail не принял вход. Нужен именно 16-значный пароль приложения, а не обычный пароль от почты. Ответ "
            "Gmail: {}"),
        "no_mail_access": "Google не дал доступ к почте. Войдите ещё раз и разрешите доступ к Gmail.",
        "no_address": "Google не сообщил адрес почты. Попробуйте войти ещё раз.",
        "google_rejected": "Gmail не принял вход через Google. Ответ Gmail: {}",
        "google_expired": "Вход через Google устарел. Войдите ещё раз.",
        "bad_client": "Google не узнал программу. Проверьте Client ID и Client secret в настройке входа.",
        "google_error": "Google вернул ошибку: {}",
        "google_offline": "Нет связи с Google. Проверьте интернет или VPN и попробуйте снова.",
        "wrong_file": "Это не тот файл. Нужен JSON, скачанный из Google Cloud.",
        "website_client": "Этот клиент создан для сайта. Создайте новый с типом Desktop app.",
        "bad_client_id": "Client ID должен заканчиваться на .apps.googleusercontent.com",
        "no_folders": (
            "Не видно папок «Вся почта» и «Корзина». В Gmail откройте Настройки → Ярлыки и включите для них "
            "«Показывать в IMAP»."),
        "gmail_error": "Gmail вернул ошибку: {}",
        "email_gone": "Этого письма уже нет в почте.",
        "no_spam_folder": (
            "Не видно папки «Спам». В Gmail откройте Настройки → Ярлыки и включите для неё «Показывать в IMAP»."),
        "renumbered": "Gmail поменял нумерацию писем. Выйдите и войдите снова.",
        "no_client": "Сначала настройте вход через Google.",
        "unknown_period": "Неизвестный период.",
        "google_cancelled": "Вход через Google отменён.",
        "google_failed": "Google не выполнил вход: {}",
        "already_reading": "Проверка уже идёт.",
        "not_in_list": "Этого письма уже нет в списке.",
        "still_reading": "Сначала дождитесь конца проверки.",
        "not_moved": "Gmail не перенёс письма. Попробуйте ещё раз чуть позже.",
        "gmail_offline": "Нет связи с Gmail. Проверьте интернет, VPN или антивирус и попробуйте снова.",
        "unknown_error": "Что-то пошло не так: {}",
        "use_link": "Эта ссылка больше не работает. Запустите программу снова: она сама откроет страницу.",
        "no_browser": "Не получилось открыть браузер. Откройте этот адрес сами:\n{}",
        "not_found": "Не найдено",
        "retrying": "сбой, пробую ещё раз: {}",
        "started": "Страница программы: {}\nЧтобы закончить, закройте это окно или нажмите Ctrl+C.",
        "help_port": "порт страницы (по умолчанию любой свободный)",
        "help_no_browser": "не открывать браузер, только показать ссылку",
        "about": "Уборка Gmail от рассылок",
    },
    # the page in the browser
    "page": {
        "language": "Русский",
        "locale": "ru",
        "title": "Уборка Gmail",
        "intro": (
            "Программа покажет, кто заваливает вашу почту, поможет отписаться и убрать лишнее. Она работает на этом "
            "компьютере и связывается с Google напрямую. Чтобы выйти из неё, просто закройте эту страницу."),
        "google": "Войти через Google",
        "warn": (
            "Google попросит подтвердить вход, а затем доступ к почте. Если он предупредит, что приложение не "
            "проверено, нажмите «Продолжить»: это ваш собственный ключ."),
        "setup": "Настроить вход через Google (один раз)",
        "setupWhy": (
            "Google просит у каждой программы ключ. Вы создаёте свой, поэтому доступ к почте есть только у вас."),
        "step1": (
            "[Создайте проект](https://console.cloud.google.com/projectcreate) с любым названием, например test. "
            "Дальше следите, чтобы вверху страницы был выбран он."),
        "step2": (
            "Откройте [Branding](https://console.cloud.google.com/auth/branding) и нажмите Get started. Введите "
            "название и свою почту, в пункте Audience выберите External и закончите кнопкой Create."),
        "step3": (
            "Откройте [Audience](https://console.cloud.google.com/auth/audience), в разделе Test users нажмите Add "
            "users и добавьте все адреса Gmail, которые хотите разобрать (до 100)."),
        "step4": (
            "Откройте [Clients](https://console.cloud.google.com/auth/clients), нажмите Create client, выберите "
            "Desktop app, нажмите Create, а затем Download JSON."),
        "step5": "Выберите скачанный файл здесь.",
        "jsonFile": "Файл JSON от Google",
        "orId": "Или вставьте Client ID",
        "save": "Сохранить",
        "passLogin": "Войти с паролем приложения",
        "address": "Адрес Gmail",
        "password": "Пароль приложения",
        "signIn": "Войти",
        "passNote": (
            "Пароль из 16 букв создаётся на [странице паролей "
            "приложений](https://myaccount.google.com/apppasswords). Для этого нужна [двухэтапная "
            "аутентификация](https://myaccount.google.com/security)."),
        "reading": "Читаю почту",
        "logout": "Выйти",
        "toDark": "Тёмная тема",
        "toLight": "Светлая тема",
        "tabs": "Вкладка Gmail",
        "archived": "Вместе с архивом, поэтому в Gmail может быть меньше",
        "period": "За какой период показать письма",
        "p30": "За последний месяц",
        "p365": "За последний год",
        "p1095": "За три года",
        "pAll": "За всё время",
        "senders": "Отправители",
        "emails": "Письма",
        "find": "Отправитель или тема",
        "sort": "Сортировка",
        "byCount": "Больше писем",
        "byUnread": "Больше непрочитанных",
        "bySize": "Больше места",
        "byLast": "Сначала новые",
        "onlyBulk": "Только подписки",
        "unsub": "Отписаться",
        "toSpam": "В спам",
        "toTrash": "В корзину",
        "markRead": "Отметить прочитанными",
        "toArchive": "В архив",
        "space": "Занято места",
        "how1": "Нажмите на отправителя, чтобы увидеть его письма",
        "how2": "Отметьте ненужных отправителей или письма",
        "how3": "Отпишитесь или уберите их в спам или корзину",
        "trashKept": "Письма лежат в корзине 30 дней, их можно вернуть.",
        "all": "Все",
        "findMsg": "Найти по теме",
        "back": "← К списку",
        "pictures": "Показать картинки",
        "inGmail": "Открыть в Gmail",
        "cancel": "Отмена",
        "report": "Результат отписки",
        "ok": "Понятно",
        "forms": {
            "emails": {"one": "письмо", "few": "письма", "many": "писем"},
            "senders": {"one": "отправитель", "few": "отправителя", "many": "отправителей"},
        },
        "kb": "{} КБ",
        "mb": "{} МБ",
        "noDate": "без даты",
        "noAddress": "без адреса",
        "noSubject": "(без темы)",
        "noName": "без названия",
        "closed": "Программа закрыта. Запустите её снова.",
        "updateAsk": "Вышла версия {}. Программа перезапустится, и нужно будет войти заново.",
        "updateLink": "Вышла версия {}.",
        "updateNow": "Обновить",
        "updateOpen": "Открыть страницу загрузки",
        "updateLater": "Позже",
        "updateWait": "Скачиваю новую версию…",
        "updateBusy": "Дождитесь, пока закончится текущее действие, и обновите.",
        "updateFailed": "Обновить не получилось, программа осталась прежней. Новую версию можно скачать самому.",
        "updateDone": "Программа обновлена",
        "updateDoneText": "Новая версия откроется в новой вкладке. Эту можно закрыть.",
        "connecting": "Подключаюсь к Gmail…",
        "progress": "Прочитано писем: {number} из {number}",
        "tabNames": {
            "": "Все вкладки",
            "primary": "Несортированные",
            "promotions": "Промоакции",
            "social": "Соцсети",
            "updates": "Оповещения",
            "forums": "Форумы",
        },
        "limit": (
            "Похоже, Gmail показывает программам только последние {number} писем, поэтому здесь не вся почта. "
            "Откройте [настройки пересылки и IMAP]({}), в пункте «Ограничения размера папки» выберите «Не "
            "ограничивать», сохраните и войдите в программу заново."),
        "pick": "Выбрать: {}",
        "unsubSent": "отписка отправлена",
        "bulk": "подписка",
        "found": "Найдено: {emails}",
        "unread": "{number} непрочит.",
        "nothing": "Ничего не найдено.",
        "noMail": "За этот период писем нет.",
        "pickHint": "Отметьте ненужных отправителей",
        "unsubDone": "Отписка отправлена",
        "unsubAt": "Отписаться на {}",
        "site": "сайте",
        "searching": "Ищу ссылку для отписки…",
        "noLink": "Ссылки для отписки нет",
        "starred": " · со звёздочкой, не удаляется",
        "loading": "Загружаю письма…",
        "picked": "Выбрано: {emails}",
        "readHint": "Нажмите на тему, чтобы прочитать письмо",
        "opening": "Открываю письмо…",
        "files": "Вложения: {}. Скачать их можно в Gmail.",
        "empty": "В письме нет текста.",
        "frame": "Текст письма",
        "places": {
            "trash": {
                "ask": "Перенести {emails} в корзину?",
                "done": "В корзине: ",
                "about": "Gmail хранит корзину 30 дней, до этого письма можно вернуть. ",
            },
            "spam": {
                "ask": "Перенести {emails} в спам?",
                "done": "В спаме: ",
                "about": (
                    "Gmail запомнит отправителя, и его новые письма тоже могут попадать в спам. Не делайте так с "
                    "банком и сервисами, где у вас есть аккаунт. Письма из спама Gmail удаляет через 30 дней. "),
            },
        },
        "moving": "Переношу письма…",
        "failed": ". Не удалось перенести: {number}",
        "saving": "Сохраняю изменения в Gmail…",
        "readDone": "Отмечено прочитанными: {emails}",
        "archiveDone": "Убрано из «Входящих»: {emails}. Письма остались в папке «Вся почта».",
        "undo": "Отменить",
        "undoing": "Отменяю…",
        "undone": "Отменено: {emails}",
        "notUndone": ". Не удалось отменить: {number}",
        "names": "Отправители: {}. ",
        "namesMore": "Отправители: {} и ещё {number}. ",
        "wholeSender": "Уйдут все их письма, а не только найденные. ",
        "keepStars": "Письма со звёздочкой ({number}) останутся.",
        "askUnsub": "Отписаться от рассылок ({number})?",
        "aboutUnsub": (
            "Программа обратится к сайтам рассылок, а где нужно, отправит письмо с вашего адреса. Не отписывайтесь "
            "от незнакомых отправителей: так они узнают, что ваш адрес живой."),
        "unsubbing": "Отписываюсь, это может занять минуту…",
        "unsubAlready": "От этих рассылок отписка уже отправлена.",
        "unsubSentTo": "Запрос отправлен: {number} из {number}.",
        "unsubSlow": " Рассылка может приходить ещё несколько дней.",
        "unsubLinks": " Где есть ссылка, откройте её и отпишитесь на сайте.",
        "unsubNoLinks": " Где ссылки нет, поможет кнопка «В спам».",
        "needSetup": "Сначала один раз настройте вход: шаги ниже.",
        "saved": "Готово, теперь нажмите «Войти через Google»",
    },
}

TEXTS = {"en": ENGLISH, "ru": RUSSIAN}
