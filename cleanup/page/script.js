// What the page does. It shows what the app found and sends the user's choices to it.
// The app runs on this computer: server.py answers the requests that api() sends.

const $ = id => document.getElementById(id);
const token = new URLSearchParams(location.search).get("t");  // proves to the app that this is its own page
const TEXTS = JSON.parse($("texts").textContent);  // all texts in every language, from texts.py


// ---------- Texts and numbers in the chosen language ----------

let lang = document.documentElement.lang, L;  // L: the texts in the chosen language

// Formatters are created once for each language: making one for every row is very slow.
const formats = {};
function format() {
  const to = L.locale;
  const number = digits => new Intl.NumberFormat(to, {minimumFractionDigits: digits, maximumFractionDigits: digits});
  return formats[lang] ??= {
    num: number(0),
    mb: number(1),
    date: new Intl.DateTimeFormat(to, {day: "numeric", month: "short", year: "numeric"}),
    form: new Intl.PluralRules(to),
  };
}
const num = n => format().num.format(n);
// "5 emails": the word takes the right form for the number, see "forms" in texts.py.
const count = (n, what) => num(n) + " " + L.forms[what][format().form.select(n)];
const letters = n => count(n, "emails");
const people = n => count(n, "senders");
const size = bytes => bytes < 1048576
  ? L.kb(Math.max(1, Math.round(bytes / 1024)))
  : L.mb(format()[bytes < 1e7 ? "mb" : "num"].format(bytes / 1048576));

// A text with {} becomes a function that puts values in their places, see texts.py.
// {} is a plain value, {number} a number, {emails} a number with the word "emails" in the right form.
function write(text, values) {
  return text.replace(/\{(\w*)\}/g, (_, what) => {
    const value = values.shift();
    return what == "number" ? num(value) : what ? count(value, what) : value;
  });
}
function ready(texts) {
  if (typeof texts != "string") return Object.fromEntries(Object.entries(texts).map(([k, v]) => [k, ready(v)]));
  return texts.includes("{") ? (...values) => write(texts, values) : texts;
}
// [words](address) in a text becomes a link.
function links(text) {
  return text.split(/\[(.+?)\]\((.+?)\)/).map((part, i, all) =>
    i % 3 == 1 ? el("a", {href: all[i + 1], target: "_blank", rel: "noreferrer noopener"}, part) : i % 3 ? "" : part);
}

// Elements with data-t get a text, data-a a name for screen readers, data-p a hint inside the field.
function drawText() {
  L = ready(TEXTS[lang]);
  document.documentElement.lang = lang;
  document.title = L.title;
  for (const n of document.querySelectorAll("[data-t]")) n.replaceChildren(...links(L[n.dataset.t]));
  for (const n of document.querySelectorAll("[data-a]")) n.ariaLabel = L[n.dataset.a];
  for (const n of document.querySelectorAll("[data-p]")) n.placeholder = n.ariaLabel = L[n.dataset.p];
  drawUpdate();
  drawTheme();
  for (const n of document.querySelectorAll(".lang")) {
    for (const b of n.children) b.ariaPressed = String(b.lang == lang);
  }
}
async function setLang(to) {
  lang = to;
  drawText();
  drawMailInfo();
  try { await api("/api/lang", {lang}); } catch (e) { toast(e.message); }
  await refresh();
}


// ---------- What the page knows ----------

let services = [];      // the senders, as the app sends them
let messages = [];      // the emails of the open sender
let current = null;     // the key of the open sender
let account = "";       // the Gmail address
let busy = false;       // an action is running: the buttons wait
let reading = null;     // the opened email
let mailBody = null;    // its text, pictures and attachments
let mailNote = "";      // shown in place of the email: "opening", "empty" or an error
let tab = "";           // the Gmail tab: "" is all of them
let period = "";        // how far back: "30", "365", "1095" or "" for all time
let googleReady = false;  // Google sign-in is set up
let loading = false;    // the emails of the open sender are on their way
let asked = 0;          // the number of the last request for the state, see refresh()
let hits = new Map();   // sender -> how many of their subjects have the searched text
let toastTimer, findTimer;
let update = {}, updating = "";  // a new version, and how installing it goes
const picked = new Set();  // ticked senders
const chosen = new Set();  // ticked emails
const gone = new AbortController();  // the new version has started, this page is finished


// ---------- Talking to the app ----------

async function api(path, body) {
  if (gone.signal.aborted) return new Promise(() => {});
  let answer;
  try {
    answer = await fetch(path, {method: body ? "POST" : "GET", headers: {"X-Token": token}, body: body && JSON.stringify(body)});
  } catch {
    throw Error(L.closed);
  }
  const data = await answer.json();
  if (!answer.ok) throw Error(data.error);
  return data;
}

// el("b", {className: "x"}, "text") makes <b class="x">text</b>. Text is never read as HTML.
function el(tag, props = {}, ...kids) {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids);
  return n;
}
const date = time => time ? format().date.format(time * 1000) : L.noDate;
const label = key => key == "?" ? L.noAddress : key;
const topic = m => m.subject || L.noSubject;

// A note at the bottom. undo: what its Undo button does, if it has one.
function toast(text, undo) {
  const t = $("toast");
  t.replaceChildren(text);
  t.hidden = false;
  clearTimeout(toastTimer);
  if (undo) t.append(el("button", {type: "button", className: "main", onclick: undo}, L.undo));
  toastTimer = setTimeout(() => t.hidden = true, undo ? 15000 : 6000);
}

// One of three screens: sign-in, reading the mail, or the senders and emails.
function show(id) {
  for (const x of ["login", "scan", "app"]) $(x).hidden = x != id;
}

// Ask the app what it has now and draw it.
async function refresh() {
  const turn = ++asked;
  let s;
  try {
    s = await api("/api/state?tab=" + tab);
  } catch (e) {
    toast(e.message);
    if (!$("scan").hidden && turn == asked) setTimeout(refresh, 3000);
    return;
  }
  if (turn != asked) return;  // a newer request has been sent
  if (s.phase == "login") {
    show("login");
    $("loginErr").textContent = s.error;
    googleReady = s.google;
    $("warn").hidden = !s.google;
    return;
  }
  if (s.phase == "scanning") {
    show("scan");
    if (s.total) {
      $("bar").max = s.total;
      $("bar").value = s.done;
    } else {
      $("bar").removeAttribute("value");
    }
    $("scanText").textContent = s.total ? L.progress(s.done, s.total) : L.connecting;
    setTimeout(refresh, 400);
    return;
  }
  if (s.error) toast(s.error);
  period = $("period").value = s.period;
  for (const x of s.services) x.name = label(x.name);
  account = s.address;
  $("who").textContent = account;
  services = s.services;
  show("app");
  drawTabs(s.tabs);
  drawLimit(s.limited);
  const keys = new Set(services.map(x => x.key));
  for (const k of picked) if (!keys.has(k)) picked.delete(k);
  const all = services.reduce((a, x) => a + x.count, 0), bytes = services.reduce((a, x) => a + x.size, 0);
  $("totals").textContent = people(services.length) + ", " + letters(all);
  $("allCount").textContent = num(all);
  $("allSize").textContent = bytes ? size(bytes) : L.kb(0);
  drawServices();
  if (query()) searchMessages();
  if (current && keys.has(current)) {
    await openService(current);
  } else {
    current = null;
    messages = [];
    loading = false;
    chosen.clear();
    drawMessages();
  }
}


// ---------- Gmail tabs, the period and the limit note ----------

let tabCounts = {};
function drawTabs(counts) {
  tabCounts = counts;
  const all = Object.values(counts).reduce((a, n) => a + n, 0);
  const focused = $("tabs").contains(document.activeElement);
  // Tabs without emails are hidden, unless it is the chosen one.
  const shown = Object.entries(L.tabNames).filter(([id]) => !id || id == tab || counts[id]);
  $("tabs").replaceChildren(...shown.map(([id, name]) => {
    const b = el("button", {className: "chip", ariaPressed: String(id == tab)},
      name, el("span", {className: "num"}, num(id ? counts[id] || 0 : all)));
    b.onclick = () => pickTab(id);
    return b;
  }));
  if (focused) $("tabs").querySelector("[aria-pressed=true]").focus();
}
async function pickPeriod() {
  const to = $("period").value;
  picked.clear();
  clearList();
  drawMessages();
  try { await api("/api/period", {period: to}); } catch (e) { toast(e.message); }
  refresh();
}
const view = () => "tab=" + tab + "&period=" + period;
function pickTab(id) {
  if (id == tab) return;
  tab = id;
  drawTabs(tabCounts);
  picked.clear();
  clearList();
  drawMessages();
  refresh();
}
// Gmail may be set to show only the first 1000-10000 emails of a folder: say so, with a link to the setting.
function drawLimit(n) {
  $("limit").hidden = !n;
  if (!n) return;
  const settings = "https://mail.google.com/mail/?authuser=" + encodeURIComponent(account) + "#settings/fwdandpop";
  $("limit").replaceChildren(...links(L.limit(n, settings)));
}


// ---------- The senders on the left ----------

// Search: by sender and by subject. The app searches subjects, hits = matches per sender.
const query = () => $("find").value.trim().toLowerCase();
const named = (s, q) => (s.name + " " + s.key).toLowerCase().includes(q);
const byMail = s => { const q = query(); return !!q && hits.has(s.key) && !named(s, q); };  // found only by subject
async function searchMessages() {
  const q = query(), from = view();
  let found = {};
  if (q) {
    try { found = await api("/api/search?" + from + "&q=" + encodeURIComponent(q)); } catch (e) { toast(e.message); }
  }
  if (q == query() && from == view()) {  // nothing changed while the app searched
    hits = new Map(Object.entries(found));
    drawServices();
  }
}

// The badge color depends only on the address, so a sender always keeps the same one.
function avatar(s) {
  let hue = 0;
  for (const c of s.key) hue = (hue * 31 + c.codePointAt(0)) % 360;
  const letter = (s.name.match(/[\p{L}\p{N}]/u) || ["?"])[0].toUpperCase();
  const a = el("span", {className: "ava", ariaHidden: "true"}, letter);
  a.style.setProperty("--h", hue);
  return a;
}

// Long lists are drawn in parts: the next part appears on scrolling to the end.
const PART = 100, watchers = {};
function fill(id, rows, make) {
  const box = $(id), want = box.querySelectorAll(".row").length, end = el("div", {className: "end"});
  let n = 0;
  const add = () => {
    end.before(...rows.slice(n, n + PART).map(make));
    n += PART;
    if (n >= rows.length) {
      watchers[id].disconnect();
      end.remove();
    }
  };
  watchers[id]?.disconnect();
  watchers[id] = new IntersectionObserver(seen => {
    if (seen.some(x => x.isIntersecting)) {
      add();
      watchers[id].unobserve(end);
      if (end.isConnected) watchers[id].observe(end);
    }
  });
  box.replaceChildren(end);
  do add(); while (n < want && end.isConnected);  // as many rows as before, so the list doesn't jump
  if (end.isConnected) watchers[id].observe(end);
}

function drawServices() {
  const q = query(), by = $("sort").value;
  const rows = services
    .filter(s => (!$("onlyBulk").checked || s.bulk) && (named(s, q) || hits.has(s.key)))
    .sort((a, b) => b[by] - a[by]);
  // The bar under each sender compares them by the chosen sort order.
  const weigh = by == "last" ? "count" : by, most = Math.max(1, ...rows.map(s => s[weigh]));
  fill("services", rows, s => {
    const share = el("span", {className: "share"});
    share.style.width = s[weigh] / most * 100 + "%";
    const box = el("input", {type: "checkbox", checked: picked.has(s.key), ariaLabel: L.pick(s.name)});
    box.onchange = () => {
      box.checked ? picked.add(s.key) : picked.delete(s.key);
      drawPicked();
    };
    const tag = s.unsubscribed ? [el("span", {className: "tag ok"}, L.unsubSent)] : s.bulk ? [el("span", {className: "tag"}, L.bulk)] : [];
    const found = q && hits.has(s.key);
    const open = el("button", {className: "svc"},
      el("span", {className: "cut new"}, s.name, ...tag),
      el("span", {className: "cut small dim"},
        found ? el("b", {className: "hit"}, L.found(hits.get(s.key))) : "",
        (found ? " · " : "") + label(s.key) + " · " + date(s.last)),
      share);
    open.onclick = () => openService(s.key, true, byMail(s) ? $("find").value.trim() : "");
    const unread = s.unread ? [L.unread(s.unread), el("span", {className: "sep"}, " · ")] : [];
    return el("div", {className: "row" + (s.key == current ? " on" : ""), key: s.key},
      box, avatar(s), open,
      el("div", {className: "right num"},
        el("span", {className: "big"}, num(s.count)),
        el("span", {className: "small dim"}, ...unread, size(s.size))));
  });
  if (!rows.length) $("services").replaceChildren(el("div", {className: "empty"}, services.length ? L.nothing : L.noMail));
  drawPicked();
}

// What the ticked senders have: the buttons under the list depend on it. Starred emails are never moved.
function pickedStats() {
  const list = services.filter(s => picked.has(s.key));
  const total = what => list.reduce((a, s) => a + what(s), 0);
  return {
    n: list.length,
    count: total(s => s.count - s.starred),
    starred: total(s => s.starred),
    unsub: total(s => s.unsub || (s.search ? 1 : 0)),
    unread: total(s => s.unread),
    inbox: total(s => s.inbox),
  };
}
function drawPicked() {
  const p = pickedStats();
  $("period").disabled = busy;
  $("trashServices").disabled = $("spamServices").disabled = busy || !p.count;
  $("unsubServices").disabled = busy || !p.unsub;
  $("readServices").disabled = busy || !p.unread;
  $("archiveServices").disabled = busy || !p.inbox;
  $("keepServices").disabled = busy || !p.count;
  $("pickedText").textContent = p.n ? people(p.n) + "\n" + letters(p.count) : L.pickHint;
}


// ---------- The emails of a sender on the right ----------

// Clear the old list at once, so that another sender's emails can't be ticked.
function clearList() {
  messages = [];
  chosen.clear();
  reading = null;
  loading = true;
}
// reset: a new sender was clicked. text: the subject search to start with.
async function openService(key, reset, text = "") {
  current = key;
  if (reset) {
    clearList();
    $("findMsg").value = text;
    $("messages").replaceChildren();
    drawMessages();
  }
  for (const row of $("services").children) row.classList.toggle("on", row.key == key);
  const from = view();
  let list;
  try {
    list = await api("/api/messages?" + from + "&key=" + encodeURIComponent(key));
  } catch (e) {
    if (current == key && view() == from) {
      loading = false;
      drawMessages();
    }
    toast(e.message);
    return;
  }
  if (current != key || view() != from) return;  // the user went elsewhere meanwhile
  messages = list;
  loading = false;
  const can = new Set(list.filter(m => !m.starred).map(m => m.uid));
  for (const u of chosen) if (!can.has(u)) chosen.delete(u);
  drawMessages();
  findLink(key);
}

// No unsubscribe header from this sender: look for a link in the text of the latest emails.
const finding = new Set();
const host = link => { try { return new URL(link).hostname; } catch { return L.site; } };
async function findLink(key) {
  const s = services.find(x => x.key == key);
  if (!s?.search || s.searched || finding.has(key)) return;
  finding.add(key);
  drawMessages();
  let link = null;
  try { link = (await api("/api/find", {key})).link; } catch {}
  finding.delete(key);
  const now = services.find(x => x.key == key);
  if (now && link !== null) {
    now.searched = true;
    now.link = link;
    now.search = !!link;
  }
  if (current == key) drawMessages();
  drawPicked();
}

// The emails that match the search above the list.
function visible() {
  const q = $("findMsg").value.trim().toLowerCase();
  return messages.filter(m => (topic(m) + " " + m.addr).toLowerCase().includes(q));
}
function drawMessages() {
  const s = services.find(x => x.key == current);
  if (reading && !messages.some(m => m.uid == reading.uid)) reading = null;
  for (const id of ["head", "tools", "foot", "messages"]) $(id).hidden = !s || !!reading;
  $("reader").hidden = !s || !reading;
  $("noService").hidden = !!s;
  if (!s) return;
  $("trashOne").disabled = busy || !!reading?.starred;
  $("title").textContent = s.name;
  $("sub").textContent = letters(s.count) + ", " + size(s.size);
  $("unsub").hidden = !s.unsub && !s.unsubscribed;
  $("unsub").disabled = busy || !s.unsub;
  $("unsub").textContent = s.unsub ? L.unsub : L.unsubDone;
  $("siteUnsub").hidden = !s.link;
  if (s.link) {
    $("siteUnsub").href = $("siteUnsub").title = s.link;
    $("siteUnsub").textContent = L.unsubAt(host(s.link));
  }
  $("noUnsub").textContent = finding.has(s.key) ? L.searching : s.searched && !s.link ? L.noLink : "";
  $("spamOne").disabled = busy || s.count == s.starred;
  const rows = visible();
  if (!reading) fill("messages", rows, m => {
    const box = el("input", {type: "checkbox", value: m.uid, checked: chosen.has(m.uid), disabled: m.starred, ariaLabel: L.pick(topic(m))});
    box.onchange = () => {
      box.checked ? chosen.add(m.uid) : chosen.delete(m.uid);
      drawChosen();
    };
    const link = el("button", {className: "subj cut" + (m.unread ? " new" : ""), title: topic(m)}, topic(m));
    link.onclick = () => readMail(m);
    return el("div", {className: "row"},
      box,
      el("span", {className: "dot" + (m.unread ? " on" : "")}),
      el("div", {className: "grow"}, link, el("span", {className: "cut small dim"}, m.addr + (m.starred ? L.starred : ""))),
      el("div", {className: "right small dim num"}, date(m.date)));
  });
  if (!rows.length) $("messages").replaceChildren(el("div", {className: "empty"}, loading ? L.loading : L.nothing));
  drawChosen();
}
// The "All" box and the buttons under the emails depend on which emails are ticked.
function drawChosen() {
  const can = visible().filter(m => !m.starred), on = can.filter(m => chosen.has(m.uid)).length;
  $("all").checked = can.length > 0 && on == can.length;
  $("all").indeterminate = on > 0 && on < can.length;
  $("all").disabled = !can.length;
  $("msgText").textContent = chosen.size ? L.picked(chosen.size) : L.readHint;
  $("trashMessages").disabled = busy || !chosen.size;
  const some = field => messages.some(m => chosen.has(m.uid) && m[field]);
  $("readMessages").disabled = busy || !some("unread");
  $("archiveMessages").disabled = busy || !some("inbox");
}


// ---------- An opened email ----------

function drawMailInfo() {
  if (!reading) return;
  const files = mailBody?.files || [];
  $("mailSubject").textContent = topic(reading);
  $("mailInfo").textContent = reading.addr + " · " + date(reading.date);
  $("mailFiles").textContent = files.length ? L.files(files.map(f => f == "?" ? L.noName : f).join(", ")) : "";
  $("mailWait").hidden = !mailNote;
  $("mailWait").textContent = L[mailNote] || mailNote;
}
async function readMail(m) {
  reading = m;
  mailBody = null;
  mailNote = "opening";
  const top = $("messages").scrollTop;
  $("back").onclick = () => {
    reading = null;
    drawMessages();
    $("messages").scrollTop = top;  // back to the same place in the list
  };
  $("inGmail").href = `https://mail.google.com/mail/?authuser=${encodeURIComponent(account)}#all/${m.gid}`;
  $("mail")?.remove();
  $("pics").hidden = true;
  drawMailInfo();
  drawMessages();
  $("back").focus();
  let body;
  try {
    body = await api("/api/message?uid=" + m.uid);
  } catch (e) {
    if (reading == m) {
      mailNote = e.message;
      drawMailInfo();
    }
    return;
  }
  if (reading != m) return;  // another email was opened meanwhile
  mailBody = body;
  mailNote = body.html || body.text.trim() ? "" : "empty";
  drawMailInfo();
  if (!mailNote) showMail(false);
}

// The email is shown in an isolated frame: scripts don't run, and remote pictures load only
// on request, because they tell the sender that the email was opened.
function showMail(pictures) {
  const doc = new DOMParser().parseFromString(mailBody.html || "<pre></pre>", "text/html");
  if (!mailBody.html) {  // plain text: keep its lines and make its addresses clickable
    const pre = doc.querySelector("pre");
    pre.style.cssText = "white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.5 'Segoe UI',sans-serif";
    mailBody.text.split(/(https?:\/\/[^\s<>"]+)/).forEach((part, i) =>
      pre.append(i % 2 ? Object.assign(doc.createElement("a"), {href: part, textContent: part}) : part));
  }
  const remote = /(?:(?:src|srcset|background)\s*=|url\()["'\s]*(?:https?:)?\/\//i.test(mailBody.html);
  doc.querySelectorAll("script,base,meta,link,iframe,frame,object,embed,template").forEach(n => n.remove());
  // No website may learn the address of this page.
  doc.querySelectorAll("[referrerpolicy]").forEach(n => n.removeAttribute("referrerpolicy"));
  // Links open in a new tab, and only web and mail links work.
  doc.querySelectorAll("a,area").forEach(a => {
    if (!/^\s*(https?:|mailto:)/i.test(a.getAttribute("href") || "")) a.removeAttribute("href");
    a.removeAttribute("xlink:href");
    a.setAttribute("target", "_blank");
    a.setAttribute("rel", "noreferrer noopener");
  });
  const policy = `default-src 'none'; style-src 'unsafe-inline'; img-src data:${pictures ? " https:; upgrade-insecure-requests" : ""}`;
  doc.head.prepend(
    Object.assign(doc.createElement("meta"), {httpEquiv: "Content-Security-Policy", content: policy}),
    Object.assign(doc.createElement("meta"), {httpEquiv: "x-dns-prefetch-control", content: "off"}),
    Object.assign(doc.createElement("style"), {textContent: ":root{color-scheme:light}body{margin:16px;font-family:'Segoe UI',sans-serif;overflow-wrap:break-word}img{max-width:100%}"}));
  $("pics").hidden = pictures || !remote;
  // Always a new frame: changing the content of the old one sometimes leaves it blank.
  const frame = el("iframe", {id: "mail", title: L.frame, srcdoc: "<!DOCTYPE html>" + doc.documentElement.outerHTML});
  frame.setAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox");
  $("mail")?.remove();
  $("reader").append(frame);
}


// ---------- Actions: questions, moving, marking, unsubscribing, undoing ----------

// Ask before a change. Resolves to true if the user agreed.
function confirmAsk(title, text, action) {
  $("askTitle").textContent = title;
  $("askText").textContent = text;
  $("yes").textContent = action;
  $("ask").showModal();
  $("no").focus();
  // The close event is not used: it comes late and could cancel the next question.
  return new Promise(done => {
    const end = answer => {
      $("ask").close();
      done(answer);
    };
    $("yes").onclick = () => end(true);
    $("no").onclick = () => end(false);
    $("ask").oncancel = e => {
      e.preventDefault();
      end(false);
    };
  });
}

// Every change in the mailbox goes through here and ends with a note on what was done, which can undo it.
// working: the note while it runs. done(result): the note after it.
async function act(path, body, working, done, undoable = true) {
  busy = true;
  drawPicked();
  drawMessages();
  toast(working);
  clearTimeout(toastTimer);
  let text, undo;
  try {
    const result = await api(path, {...body, tab, period});
    text = done(result);
    if (undoable && (result.moved || result.done)) undo = undoLast;
  } catch (e) {
    text = e.message;
  }
  await refresh();
  busy = false;
  drawPicked();
  drawMessages();
  toast(text, undo);
}
const undoLast = () => busy || act("/api/undo", {}, L.undoing, r => L.undone(r.done) + (r.failed ? L.notUndone(r.failed) : ""), false);

// The note after moving. The senders are unticked, so that the next button can't take the rest of their emails.
const moved = (place, keys = []) => result => {
  for (const k of keys) picked.delete(k);
  return L.places[place].done + letters(result.moved) + (result.failed ? L.failed(result.failed) : "");
};
// place: "trash" or "spam". count: how many emails, for the question.
async function move(place, body, count, note = "") {
  const say = L.places[place];
  if (busy || !await confirmAsk(say.ask(count), say.about + note, place == "trash" ? L.toTrash : L.toSpam)) return;
  act("/api/" + place, body, L.moving, moved(place, body.keys));
}
async function keepLatest() {
  const keys = [...picked], count = () => Math.floor($("keepCount").value);
  $("keepRow").hidden = false;
  // Without a number the button would do nothing, so it can't be pressed.
  ($("keepCount").oninput = () => $("yes").disabled = !(count() > 0))();
  const yes = await confirmAsk(L.keepAsk, L.keepAbout + pickedNames(), L.toTrash);
  $("keepRow").hidden = true;
  $("yes").disabled = false;
  if (yes) act("/api/keep", {keys, count: count()}, L.moving, moved("trash", keys));
}
// "read" or "archive": nothing to confirm, these change only how Gmail shows the emails.
const mark = (what, body) => busy || act("/api/" + what, body, L.saving, r => L[what + "Done"](r.done));

async function unsubscribe(keys, count) {
  if (busy || !await confirmAsk(L.askUnsub(count), L.aboutUnsub, L.unsub)) return;
  busy = true;
  drawPicked();
  drawMessages();
  toast(L.unsubbing);
  clearTimeout(toastTimer);
  let list, error;
  try { list = await api("/api/unsubscribe", {keys, tab, period}); } catch (e) { error = e.message; }
  await refresh();
  busy = false;
  drawPicked();
  drawMessages();
  if (error) {
    toast(error);
    return;
  }
  $("toast").hidden = true;
  if (!list.length) {
    toast(L.unsubAlready);
    return;
  }
  // A report: how many were unsubscribed, and links for those that must be done by hand.
  const ok = list.filter(x => x.status == "done" || x.status == "mail").length;
  const rest = list.filter(x => x.status == "manual" || x.status == "failed");
  $("reportText").textContent = L.unsubSentTo(ok, list.length) + (ok ? L.unsubSlow : "")
    + (rest.some(x => x.link) ? L.unsubLinks : "") + (rest.some(x => !x.link) ? L.unsubNoLinks : "");
  $("reportList").replaceChildren(...rest.map(x => el("li", {},
    x.link ? el("a", {href: x.link, target: "_blank", rel: "noreferrer noopener", title: x.link}, label(x.name)) : label(x.name),
    el("span", {className: "dim small"}, " " + label(x.addr) + " · " + (x.link ? host(x.link) : L.noLink)))));
  $("report").showModal();
}

// Search may hide some of the ticked senders, so the question names them.
function pickedNames() {
  const names = services.filter(s => picked.has(s.key)).map(s => s.name);
  const first = names.slice(0, 6).join(", ");
  const whole = services.some(s => picked.has(s.key) && byMail(s)) ? L.wholeSender : "";
  return (names.length > 6 ? L.namesMore(first, names.length - 6) : L.names(first)) + whole;
}
const starNote = n => n ? L.keepStars(n) : "";


// ---------- Signing in ----------

// Run a sign-in step and show its error under the title.
async function loginTry(step) {
  $("loginErr").textContent = "";
  try {
    await step();
  } catch (e) {
    $("loginErr").textContent = e.message;
    $("loginErr").scrollIntoView({block: "center"});
  }
}
$("passForm").onsubmit = e => {
  e.preventDefault();
  loginTry(async () => {
    await api("/api/login", {address: $("address").value, password: $("password").value});
    $("password").value = "";
    refresh();
  });
};
$("google").onclick = () => loginTry(async () => {
  if (!googleReady) {
    $("setup").open = true;
    $("setup").scrollIntoView({behavior: "smooth"});
    throw Error(L.needSetup);
  }
  location.href = (await api("/api/google", {})).url;
});
// The Google key: a downloaded file, or the Client ID and secret typed in.
const saveClient = data => loginTry(async () => {
  await api("/api/client", data);
  $("clientForm").reset();
  $("setup").open = false;
  await refresh();
  toast(L.saved);
});
$("clientForm").onsubmit = e => {
  e.preventDefault();
  saveClient({client_id: $("clientId").value, client_secret: $("clientSecret").value});
};
$("clientFile").onchange = async e => {
  const file = e.target.files[0];
  if (!file) return;
  let data = null;
  try { data = JSON.parse(await file.text()); } catch {}
  e.target.value = "";
  saveClient(data || {client_id: ""});
};
$("logout").onclick = async () => {
  try {
    await api("/api/logout", {});
    picked.clear();
    chosen.clear();
    current = null;
    tab = "";
    refresh();
  } catch (e) {
    toast(e.message);
  }
};


// ---------- Buttons and fields ----------

$("period").onchange = pickPeriod;
$("sort").onchange = $("onlyBulk").onchange = drawServices;
$("find").oninput = () => {
  clearTimeout(findTimer);
  findTimer = setTimeout(searchMessages, 150);  // wait until the user stops typing
};
$("findMsg").oninput = () => {
  chosen.clear();
  $("messages").replaceChildren();
  drawMessages();
};
$("all").onchange = () => {
  for (const m of visible()) if (!m.starred) $("all").checked ? chosen.add(m.uid) : chosen.delete(m.uid);
  for (const b of $("messages").querySelectorAll("input")) b.checked = chosen.has(+b.value);
  drawChosen();
};
$("unsubServices").onclick = () => unsubscribe([...picked], pickedStats().unsub);
$("unsub").onclick = () => unsubscribe([current], services.find(s => s.key == current).unsub);
$("pics").onclick = () => showMail(true);
$("trashOne").onclick = () => move("trash", {uids: [reading.uid]}, 1);
$("reportClose").onclick = () => $("report").close();
for (const place of ["trash", "spam"]) {
  $(place + "Services").onclick = () => {
    const p = pickedStats();
    move(place, {keys: [...picked]}, p.count, pickedNames() + starNote(p.starred));
  };
}
$("spamOne").onclick = () => {
  const s = services.find(x => x.key == current);
  move("spam", {keys: [current]}, s.count - s.starred, starNote(s.starred));
};
$("trashMessages").onclick = () => move("trash", {uids: [...chosen]}, chosen.size);
$("keepServices").onclick = () => busy || keepLatest();
for (const what of ["read", "archive"]) {
  $(what + "Services").onclick = () => mark(what, {keys: [...picked]});
  $(what + "Messages").onclick = () => mark(what, {uids: [...chosen]});
}
// The language buttons: one for each language in texts.py.
for (const n of document.querySelectorAll(".lang")) {
  for (const [id, {language: name}] of Object.entries(TEXTS)) {
    const b = el("button", {type: "button", lang: id, title: name, ariaLabel: name}, id.toUpperCase());
    b.onclick = () => setLang(id);
    n.append(b);
  }
}


// ---------- The theme ----------

// The theme follows the system until the user picks one. The app remembers it.
let theme = document.documentElement.dataset.theme;
const systemDark = matchMedia("(prefers-color-scheme: dark)");
const isDark = () => theme ? theme == "dark" : systemDark.matches;
function drawTheme() {
  for (const b of document.querySelectorAll(".mode")) {
    b.title = b.ariaLabel = isDark() ? L.toLight : L.toDark;
    b.querySelector("use").setAttribute("href", isDark() ? "#sun" : "#moon");
  }
}
async function switchTheme() {
  theme = isDark() ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  drawTheme();
  try { await api("/api/theme", {theme}); } catch (e) { toast(e.message); }
}
systemDark.onchange = drawTheme;
for (const b of document.querySelectorAll(".mode")) b.onclick = switchTheme;


// ---------- A new version ----------

function drawUpdate() {
  const [text, button, later] = $("update").children;
  $("update").hidden = !update.version;
  if (!update.version) return;
  text.textContent = updating ? L[updating] : update.install ? L.updateAsk(update.version) : L.updateLink(update.version);
  button.hidden = later.hidden = updating == "updateWait";
  // The packed app can replace itself, otherwise the button opens the release page.
  button.textContent = update.install && !updating ? L.updateNow : L.updateOpen;
  button.onclick = update.install && !updating ? installUpdate : () => open(update.link, "_blank", "noreferrer");
  later.onclick = () => {
    update = {};
    drawUpdate();
  };
}
async function installUpdate() {
  if (busy) return toast(L.updateBusy);
  updating = "updateWait";
  drawUpdate();
  try {
    await api("/api/update", {});
  } catch {
    updating = "updateFailed";
    drawUpdate();
    return;
  }
  gone.abort();
  document.body.replaceChildren(el("main", {id: "login"}, el("h1", {}, L.updateDone), el("p", {className: "dim"}, L.updateDoneText)));
}


// ---------- Start ----------

// The app has no window of its own: it quits when no page keeps this request open.
async function stayOpen() {
  while (!gone.signal.aborted) {
    try {
      await (await fetch("/api/open", {headers: {"X-Token": token}, signal: gone.signal})).text();
    } catch {}
    await new Promise(wait => setTimeout(wait, 2000));
  }
}

drawText();
refresh();
stayOpen();
api("/api/update").then(x => { update = x; drawUpdate(); }).catch(() => {});
