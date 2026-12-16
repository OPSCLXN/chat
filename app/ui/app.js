"use strict";

/* Interface de chat. Le Python est appele via window.pywebview.api.<methode>.
   Tout le contenu venant d'Instagram est insere avec textContent (jamais
   innerHTML) pour qu'aucun message ne puisse injecter de code. */

const KEY = new URLSearchParams(location.search).get("k") || "";
const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const POLL = {
  threadFocused: 8000,     // conversation ouverte, fenetre active
  threadBlurred: 25000,    // fenetre en arriere-plan
  inbox: 30000,
  hidden: 120000,          // fenetre reduite
};

let api = null;
const state = {
  loggedIn: false,
  gen: 0,                  // incremente a chaque (de)connexion : stoppe les anciennes boucles
  viewer: null,
  threads: [],
  inboxCursor: null,
  loadingMoreThreads: false,
  filter: "",
  current: null,           // id de la conversation ouverte
  info: null,              // resume de la conversation ouverte
  messages: [],
  threadCursor: null,
  loadingOlder: false,
  signature: "",
  lastThreadPoll: 0,
  codeMode: null,          // "2fa" | "challenge"
  prefs: { mark_seen: true },
};

/* ------------------------------------------------------------------ */
/* Outils                                                              */
/* ------------------------------------------------------------------ */

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function proxied(url) {
  if (!url) return null;
  if (url.startsWith("data:") || url.startsWith("/")) return url;
  return `/proxy?k=${encodeURIComponent(KEY)}&u=${encodeURIComponent(url)}`;
}

const PALETTE = ["#7b61ff", "#c046d8", "#e0577d", "#e98b3a", "#3fb68b", "#3a9be9", "#8a6df0", "#d9544f"];
function colorFor(s) {
  let h = 0;
  for (const c of s || "?") h = (h * 31 + c.codePointAt(0)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

function initials(name) {
  const parts = (name || "?").replace(/^@/, "").trim().split(/\s+/);
  const a = Array.from(parts[0] || "?")[0] || "?";
  const b = parts.length > 1 ? Array.from(parts[1])[0] || "" : "";
  return (a + b).toUpperCase();
}

function avatar(url, name, size) {
  const box = el("div", "avatar" + (size ? " " + size : ""), initials(name));
  box.style.background = colorFor(name);
  if (url) {
    const img = new Image();
    img.alt = "";
    img.decoding = "async";
    img.onload = () => { box.textContent = ""; box.style.background = "none"; box.appendChild(img); };
    img.src = proxied(url);
  }
  return box;
}

function threadAvatar(t, size) {
  if (t.group && t.users.length > 1) {
    const pair = el("div", "avatar-pair");
    pair.appendChild(avatar(t.users[0].pic, t.users[0].name));
    pair.appendChild(avatar(t.users[1].pic, t.users[1].name));
    return pair;
  }
  const u = t.users[0] || {};
  return avatar(u.pic, t.title, size);
}

function sameDay(a, b) { return a.toDateString() === b.toDateString(); }

function shortTime(ms) {
  if (!ms) return "";
  const d = new Date(ms), now = new Date();
  if (sameDay(d, now)) return d.toLocaleTimeString("fr-FR", { hour: "2-digit", minute: "2-digit" });
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (sameDay(d, y)) return "Hier";
  if (now - d < 6 * 864e5) return d.toLocaleDateString("fr-FR", { weekday: "short" });
  return d.toLocaleDateString("fr-FR", { day: "2-digit", month: "2-digit", year: "2-digit" });
}

function dayLabel(ms) {
  const d = new Date(ms), now = new Date();
  if (sameDay(d, now)) return "Aujourd'hui";
  const y = new Date(now); y.setDate(now.getDate() - 1);
  if (sameDay(d, y)) return "Hier";
  const opts = { weekday: "long", day: "numeric", month: "long" };
  if (d.getFullYear() !== now.getFullYear()) opts.year = "numeric";
  const s = d.toLocaleDateString("fr-FR", opts);
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function fullDate(ms) {
  return new Date(ms).toLocaleString("fr-FR", { dateStyle: "full", timeStyle: "short" });
}

const EMOJI_ONLY = /^(?:\p{Extended_Pictographic}|\p{Emoji_Component}|‍|️|\s)+$/u;
function isBigEmoji(text) {
  if (!text || !EMOJI_ONLY.test(text) || /^[\d#*\s]+$/.test(text)) return false;
  return Array.from(text.replace(/\s/g, "")).length <= 8;
}

function openUrl(url) { if (url) api.open_url(url); }

function richText(parent, text) {
  const re = /https?:\/\/[^\s<>"]+/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    if (m.index > last) parent.appendChild(document.createTextNode(text.slice(last, m.index)));
    const url = m[0].replace(/[.,;:!?)\]]+$/, "");
    const a = el("a", "link", url);
    a.href = "#";
    a.addEventListener("click", (e) => { e.preventDefault(); openUrl(url); });
    parent.appendChild(a);
    last = m.index + url.length;
    re.lastIndex = last;
  }
  if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
}

let toastTimer = null;
function toast(message, kind) {
  const t = $("toast");
  t.textContent = message;
  t.className = "toast" + (kind === "info" ? " info" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 5000);
}

async function call(name, ...args) {
  let r;
  try {
    r = await api[name](...args);
  } catch (e) {
    r = { status: "error", code: "internal", message: "Erreur interne : " + (e && e.message ? e.message : e) };
  }
  if (!r) r = { status: "error", code: "internal", message: "Pas de réponse." };
  if (r.status === "error" && r.code === "login_required" && state.loggedIn) {
    showLogin(state.viewer ? state.viewer.username : "", r.message);
  }
  return r;
}

/* ------------------------------------------------------------------ */
/* Connexion                                                           */
/* ------------------------------------------------------------------ */

function showLogin(username, message) {
  state.loggedIn = false;
  state.gen++;
  state.current = null;
  $("main").classList.add("hidden");
  $("menu").classList.add("hidden");
  $("login").classList.remove("hidden");
  $("code-form").classList.add("hidden");
  $("login-form").classList.remove("hidden");
  setLoginBusy(false);
  $("login-error").textContent = message || "";
  $("web-btn").classList.remove("highlight");
  if (username) $("username").value = username;
  ($("username").value ? $("password") : $("username")).focus();
}

function showCode(text, mode) {
  state.codeMode = mode;
  $("login-form").classList.add("hidden");
  $("code-form").classList.remove("hidden");
  $("code-text").textContent = text;
  $("code-error").textContent = "";
  $("code").value = "";
  $("code-btn").disabled = false;
  $("code").focus();
}

function handleLoginResult(r) {
  if (r.status === "ok") {
    $("password").value = "";
    startMain();
  } else if (r.status === "2fa") {
    if (state.codeMode === "2fa" && !$("code-form").classList.contains("hidden")) {
      $("code-error").textContent = r.message;
      $("code-btn").disabled = false;
      $("code").select();
    } else {
      showCode(r.message, "2fa");
    }
  } else {
    $("code-form").classList.add("hidden");
    $("login-form").classList.remove("hidden");
    $("login-error").textContent = r.message || "Connexion impossible.";
    $("web-btn").classList.toggle("highlight", ["use_web_login", "bad_password", "challenge"].includes(r.code));
    setLoginBusy(false);
  }
}

function setLoginBusy(busy, via) {
  $("login-btn").disabled = busy;
  $("web-btn").disabled = busy;
  $("login-btn").textContent = busy && via !== "web" ? "Connexion…" : "Se connecter";
  $("web-hint").textContent = busy && via === "web"
    ? "Connecte-toi dans la fenêtre Instagram qui vient de s'ouvrir (codes et vérifications compris). "
      + "Elle se fermera toute seule."
    : "";
}

$("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("login-error").textContent = "";
  setLoginBusy(true, "password");
  state.codeMode = null;
  const r = await call("login", $("username").value, $("password").value);
  handleLoginResult(r);
});

$("web-btn").addEventListener("click", async () => {
  $("login-error").textContent = "";
  $("web-btn").classList.remove("highlight");
  setLoginBusy(true, "web");
  state.codeMode = null;
  const r = await call("login_web");
  if (r.status === "error" && r.code === "cancelled") { setLoginBusy(false); return; }
  handleLoginResult(r);
});

$("code-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const code = $("code").value.trim();
  if (!code) return;
  $("code-error").textContent = "";
  $("code-btn").disabled = true;
  if (state.codeMode === "challenge") {
    // La connexion en cours (deja lancee) reprend avec ce code.
    await call("submit_code", code);
    $("code-text").textContent = "Vérification en cours…";
  } else {
    handleLoginResult(await call("login_2fa", code));
  }
});

$("code-cancel").addEventListener("click", async () => {
  await call("cancel_login");
  state.codeMode = null;
  showLogin($("username").value, "");
});

$("pw-toggle").addEventListener("click", () => {
  const p = $("password");
  p.type = p.type === "password" ? "text" : "password";
});

/* Evenements envoyes par le Python (window.chatEvent). */
window.chatEvent = (event, data) => {
  if (event === "code_required") {
    showCode(`Instagram t'a envoyé un code de sécurité ${data.where}. Entre-le ici :`, "challenge");
  }
};

/* ------------------------------------------------------------------ */
/* Boite de reception                                                  */
/* ------------------------------------------------------------------ */

async function startMain() {
  state.loggedIn = true;
  const gen = ++state.gen;
  $("login").classList.add("hidden");
  $("main").classList.remove("hidden");
  $("threads").replaceChildren(el("div", "list-note", "Chargement des conversations…"));
  closeThread();
  const prefs = await call("get_prefs");
  if (prefs && prefs.status !== "error") state.prefs = prefs;
  await refreshInbox();
  inboxLoop(gen);
  threadLoop(gen);
}

function renderMe() {
  const v = state.viewer;
  if (!v) return;
  $("me-avatar").replaceChildren(avatar(v.pic, v.name || v.username, "sm"));
  $("me-name").textContent = v.name || v.username;
  $("me-user").textContent = "@" + v.username;
}

function mergeThreads(fresh, append) {
  const byId = new Map(state.threads.map((t) => [t.id, t]));
  for (const t of fresh) {
    // Ne pas re-marquer "non lu" la conversation qu'on est en train de lire.
    if (t.id === state.current) t.unread = false;
    byId.set(t.id, t);
  }
  const list = Array.from(byId.values());
  if (!append) list.sort((a, b) => b.ts - a.ts);
  state.threads = list;
}

async function refreshInbox() {
  const r = await call("inbox");
  if (r.status !== "ok") {
    if (r.code !== "login_required") {
      if (!state.threads.length) $("threads").replaceChildren(el("div", "list-note", r.message));
      else toast(r.message);
    }
    return;
  }
  state.viewer = r.viewer;
  if (state.inboxCursor === null || !state.threads.length) state.inboxCursor = r.cursor;
  mergeThreads(r.threads, false);
  renderMe();
  renderThreads();
  const p = $("pending");
  p.textContent = r.pending ? `${r.pending} demande(s) de message en attente (à accepter dans l'appli)` : "";
  p.classList.toggle("hidden", !r.pending);
}

async function loadMoreThreads() {
  if (!state.inboxCursor || state.loadingMoreThreads) return;
  state.loadingMoreThreads = true;
  const r = await call("inbox", state.inboxCursor);
  state.loadingMoreThreads = false;
  if (r.status !== "ok") return;
  state.inboxCursor = r.cursor;
  const known = new Set(state.threads.map((t) => t.id));
  state.threads = state.threads.concat(r.threads.filter((t) => !known.has(t.id)));
  renderThreads();
}

function renderThreads() {
  const box = $("threads");
  const q = state.filter.toLowerCase();
  const list = state.threads.filter((t) =>
    !q || t.title.toLowerCase().includes(q) || t.users.some((u) => u.username.toLowerCase().includes(q)));
  if (!list.length) {
    box.replaceChildren(el("div", "list-note", q ? "Aucun résultat" : "Aucune conversation"));
    return;
  }
  const scroll = box.scrollTop;
  const nodes = list.map((t) => {
    const row = el("div", "thread" + (t.id === state.current ? " active" : "") + (t.unread ? " unread" : ""));
    row.dataset.id = t.id;
    row.appendChild(threadAvatar(t));
    const body = el("div", "thread-body");
    const top = el("div", "thread-top");
    top.appendChild(el("div", "thread-title", t.title));
    if (t.muted) top.appendChild(el("span", "muted-ico", "🔕"));
    top.appendChild(el("div", "thread-time", shortTime(t.ts)));
    const bottom = el("div", "thread-bottom");
    bottom.appendChild(el("div", "thread-preview", t.preview || ""));
    if (t.unread) bottom.appendChild(el("span", "dot"));
    body.append(top, bottom);
    row.appendChild(body);
    row.addEventListener("click", () => openThread(t.id));
    return row;
  });
  box.replaceChildren(...nodes);
  box.scrollTop = scroll;
}

$("threads").addEventListener("scroll", () => {
  const b = $("threads");
  if (b.scrollTop + b.clientHeight > b.scrollHeight - 200) loadMoreThreads();
});

$("search").addEventListener("input", (e) => { state.filter = e.target.value.trim(); renderThreads(); });

async function inboxLoop(gen) {
  while (state.gen === gen) {
    await sleep(document.hidden ? POLL.hidden : POLL.inbox);
    if (state.gen !== gen) return;
    await refreshInbox();
  }
}

/* ------------------------------------------------------------------ */
/* Conversation                                                        */
/* ------------------------------------------------------------------ */

function closeThread() {
  state.current = null;
  state.info = null;
  state.messages = [];
  $("empty").classList.remove("hidden");
  for (const id of ["conv-head", "messages", "composer", "jump"]) $(id).classList.add("hidden");
}

function renderHead(info) {
  $("conv-avatar").replaceChildren(threadAvatar(info, "sm"));
  $("conv-title").textContent = info.title;
  $("conv-handle").textContent = info.handle || "";
  $("conv-open").classList.toggle("hidden", info.group || !info.users[0]);
}

$("conv-open").addEventListener("click", () => {
  const u = state.info && state.info.users[0];
  if (u && u.username) openUrl(`https://www.instagram.com/${encodeURIComponent(u.username)}/`);
});

async function openThread(id) {
  if (state.current === id) return;
  state.current = id;
  state.messages = [];
  state.threadCursor = null;
  state.signature = "";
  const summary = state.threads.find((t) => t.id === id);
  if (summary) { summary.unread = false; state.info = summary; renderHead(summary); }
  renderThreads();
  $("empty").classList.add("hidden");
  $("conv-head").classList.remove("hidden");
  $("messages").classList.remove("hidden");
  $("composer").classList.remove("hidden");
  $("jump").classList.add("hidden");
  $("messages").replaceChildren(el("div", "loader", "Chargement…"));
  $("input").focus();

  const r = await call("thread", id);
  if (state.current !== id) return;
  if (r.status !== "ok") {
    $("messages").replaceChildren(el("div", "loader", r.message));
    return;
  }
  state.info = r.thread;
  state.messages = r.messages;
  state.threadCursor = r.cursor;
  state.lastThreadPoll = Date.now();
  renderHead(r.thread);
  renderMessages("bottom");
}

async function pollThread() {
  const id = state.current;
  if (!id || state.loadingOlder) return;
  state.lastThreadPoll = Date.now();
  const r = await call("thread", id);
  if (state.current !== id || r.status !== "ok") return;
  state.info = r.thread;

  // Garde les messages plus anciens deja charges + messages locaux en attente.
  const fresh = r.messages;
  const freshIds = new Set(fresh.map((m) => m.id));
  const oldest = fresh.length ? fresh[0].ts : Infinity;
  const older = state.messages.filter((m) => !m.local && !freshIds.has(m.id) && m.ts < oldest);
  const locals = state.messages.filter((m) => m.local && !(m.sent && fresh.some(
    (f) => f.mine && f.text === m.text && f.ts >= m.ts - 120000)));
  const before = state.messages.filter((m) => !m.local).length;
  state.messages = older.concat(fresh, locals);
  const grew = state.messages.filter((m) => !m.local).length > before;

  const box = $("messages");
  const nearBottom = box.scrollTop + box.clientHeight > box.scrollHeight - 120;
  if (renderMessages(nearBottom ? "bottom" : "keep") && grew && !nearBottom) {
    $("jump").classList.remove("hidden");
  }
}

async function loadOlder() {
  const id = state.current;
  if (!id || !state.threadCursor || state.loadingOlder) return;
  state.loadingOlder = true;
  const r = await call("thread", id, state.threadCursor);
  state.loadingOlder = false;
  if (state.current !== id || r.status !== "ok") return;
  const known = new Set(state.messages.map((m) => m.id));
  state.messages = r.messages.filter((m) => !known.has(m.id)).concat(state.messages);
  state.threadCursor = r.cursor;
  const box = $("messages");
  const fromBottom = box.scrollHeight - box.scrollTop;
  renderMessages("none");
  box.scrollTop = box.scrollHeight - fromBottom;
}

$("messages").addEventListener("scroll", () => {
  const box = $("messages");
  if (box.scrollTop < 120) loadOlder();
  if (box.scrollTop + box.clientHeight > box.scrollHeight - 60) $("jump").classList.add("hidden");
});

$("jump").addEventListener("click", () => {
  const box = $("messages");
  box.scrollTop = box.scrollHeight;
  $("jump").classList.add("hidden");
});

async function threadLoop(gen) {
  while (state.gen === gen) {
    const wait = document.hidden ? POLL.hidden : (document.hasFocus() ? POLL.threadFocused : POLL.threadBlurred);
    await sleep(1000);
    if (state.gen !== gen) return;
    if (state.current && Date.now() - state.lastThreadPoll >= wait) await pollThread();
  }
}

window.addEventListener("focus", () => {
  if (state.loggedIn && state.current && Date.now() - state.lastThreadPoll > 3000) pollThread();
});

/* ---- rendu des messages ---- */

function nameOf(id) {
  if (state.viewer && id === state.viewer.id) return "Toi";
  const u = state.info && state.info.users.find((x) => x.id === id);
  return u ? (u.name || u.username) : "Quelqu'un";
}

function picOf(id) {
  const u = state.info && state.info.users.find((x) => x.id === id);
  return u ? u.pic : null;
}

function messageSignature() {
  return state.messages.map((m) =>
    `${m.id}:${m.reactions.length}:${m.local ? (m.failed ? "f" : m.sent ? "s" : "p") : ""}`).join("|")
    + "#" + (state.info ? state.info.seen_by_others : 0) + "#" + (state.threadCursor ? 1 : 0);
}

/** Reconstruit la liste. scroll : "bottom" | "keep" | "none". Renvoie false si rien n'a change. */
function renderMessages(scroll) {
  const sig = messageSignature();
  if (sig === state.signature && scroll !== "bottom") return false;
  state.signature = sig;

  const box = $("messages");
  const keep = box.scrollTop;
  const frag = document.createDocumentFragment();
  const group = state.info && state.info.group;

  if (state.threadCursor) frag.appendChild(el("div", "older", "Remonte pour voir les messages plus anciens"));
  else if (state.messages.length) frag.appendChild(el("div", "older", "Début de la conversation"));

  let prev = null;
  let lastMine = null;
  state.messages.forEach((m, i) => {
    if (!prev || !sameDay(new Date(prev.ts), new Date(m.ts))) {
      frag.appendChild(el("div", "day", dayLabel(m.ts)));
      prev = null;
    }
    if (m.system) {
      frag.appendChild(el("div", "system", m.text || m.note || ""));
      prev = null;
      return;
    }
    const next = state.messages[i + 1];
    const grouped = prev && prev.sender === m.sender && !prev.system && m.ts - prev.ts < 5 * 60000;
    const lastOfGroup = !next || next.sender !== m.sender || next.system || next.ts - m.ts >= 5 * 60000
      || !sameDay(new Date(next.ts), new Date(m.ts));

    const row = el("div", "row " + (m.mine ? "mine" : "theirs") + (grouped ? " grouped" : ""));
    if (!m.mine && group) {
      const slot = el("div", "avatar-slot");
      if (lastOfGroup) slot.appendChild(avatar(picOf(m.sender), nameOf(m.sender), "xs"));
      row.appendChild(slot);
    }
    const col = el("div", "col");
    if (!m.mine && group && !grouped) col.appendChild(el("div", "sender", nameOf(m.sender)));
    col.appendChild(renderBubble(m));
    if (m.reactions && m.reactions.length) {
      const rx = el("div", "reactions");
      for (const r of m.reactions.slice(0, 6)) {
        const s = el("span", "reaction", r.emoji);
        s.title = nameOf(r.sender);
        rx.appendChild(s);
      }
      col.appendChild(rx);
    }
    if (m.local && m.failed) col.appendChild(el("div", "status err", "Échec de l'envoi : clique pour réessayer"));
    row.appendChild(col);
    frag.appendChild(row);
    if (m.mine) lastMine = { m, col };
    prev = m;
  });

  // "Vu" sous mon dernier message s'il est le dernier de la conversation (discussion a deux).
  const last = state.messages[state.messages.length - 1];
  if (!group && lastMine && last === lastMine.m && !last.local && state.info
      && state.info.seen_by_others >= last.ts) {
    lastMine.col.appendChild(el("div", "status", "Vu"));
  }

  box.replaceChildren(frag);
  if (scroll === "bottom") box.scrollTop = box.scrollHeight;
  else if (scroll === "keep") box.scrollTop = keep;
  return true;
}

function renderBubble(m) {
  const b = el("div", "bubble");
  b.title = fullDate(m.ts);
  if (m.local && !m.sent && !m.failed) b.classList.add("pending");
  if (m.local && m.failed) {
    b.classList.add("failed");
    b.addEventListener("click", () => retry(m));
  }

  if (m.reply) {
    const who = m.reply.mine ? "toi" : nameOf(m.reply.sender);
    b.appendChild(el("div", "quote", `↪ ${who} : ${m.reply.text || "message"}`));
  }

  const onlyMedia = (m.image || m.video) && !m.text && !m.title && !m.note && !m.reply;
  if (m.image) {
    const wrap = el("div", "media-wrap");
    const img = new Image();
    img.className = "media";
    img.alt = "";
    img.loading = "lazy";
    img.src = proxied(m.image);
    img.addEventListener("load", () => {
      const box = $("messages");
      if (box.scrollTop + box.clientHeight > box.scrollHeight - img.height - 160) box.scrollTop = box.scrollHeight;
    }, { once: true });
    img.addEventListener("click", () => openUrl(m.link || m.video || m.image));
    wrap.appendChild(img);
    if (m.video) wrap.appendChild(el("div", "play", "▶"));
    b.appendChild(wrap);
  } else if (m.video) {
    const a = el("a", "link", "🎥 Ouvrir la vidéo");
    a.href = "#";
    a.addEventListener("click", (e) => { e.preventDefault(); openUrl(m.video); });
    b.appendChild(a);
  }

  if (m.title || m.subtitle) {
    const card = el("div", "share" + (m.link ? " clickable" : ""));
    if (m.title) card.appendChild(el("div", "share-title", m.title));
    if (m.subtitle) card.appendChild(el("div", "share-sub", m.subtitle));
    if (m.link) card.addEventListener("click", () => openUrl(m.link));
    b.appendChild(card);
  }

  if (m.audio) {
    const audio = document.createElement("audio");
    audio.controls = true;
    audio.preload = "none";
    audio.src = proxied(m.audio);
    b.appendChild(audio);
  }

  if (m.text) {
    const big = m.big || isBigEmoji(m.text);
    const t = el("div", "text" + (big ? " big" : ""));
    richText(t, m.text);
    b.appendChild(t);
    if (big && !m.reply) b.classList.add("bare");
  }
  if (m.note) b.appendChild(el("div", "note", m.note));
  if (onlyMedia) b.classList.add("bare");
  return b;
}

/* ---- envoi ---- */

const input = $("input");

function autosize() {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight + 2, 160) + "px";
  $("send").disabled = !input.value.trim();
}
input.addEventListener("input", autosize);
input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    sendMessage();
  }
});
$("composer").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });

function localMessage(text) {
  return {
    id: "local-" + Date.now() + "-" + Math.random().toString(36).slice(2),
    sender: state.viewer ? state.viewer.id : "", mine: true, ts: Date.now(), type: "text",
    text, image: null, video: null, audio: null, link: null, title: null, subtitle: null,
    note: null, system: false, big: false, reply: null, reactions: [], local: true,
  };
}

async function deliver(m, threadId) {
  const r = await call("send", threadId, m.text);
  if (r.status === "ok") {
    m.sent = true;
    const t = state.threads.find((x) => x.id === threadId);
    if (t) {
      t.preview = "Toi : " + m.text.replace(/\s+/g, " ");
      t.ts = Date.now();
      state.threads.sort((a, b) => b.ts - a.ts);
      renderThreads();
    }
    setTimeout(() => { if (state.current === threadId) pollThread(); }, 1500);
  } else {
    m.failed = true;
    if (r.code !== "login_required") toast(r.message);
  }
  if (state.current === threadId) renderMessages("bottom");
}

function sendMessage() {
  const text = input.value.trim();
  if (!text || !state.current) return;
  const m = localMessage(text);
  state.messages.push(m);
  input.value = "";
  autosize();
  renderMessages("bottom");
  deliver(m, state.current);
}

function retry(m) {
  state.messages = state.messages.filter((x) => x !== m);
  const again = localMessage(m.text);
  state.messages.push(again);
  renderMessages("bottom");
  deliver(again, state.current);
}

/* ------------------------------------------------------------------ */
/* Menu                                                                */
/* ------------------------------------------------------------------ */

$("menu-btn").addEventListener("click", (e) => {
  e.stopPropagation();
  const menu = $("menu");
  const rect = e.currentTarget.getBoundingClientRect();
  menu.style.top = rect.bottom + 6 + "px";
  menu.style.left = Math.max(8, rect.right - 270) + "px";
  $("pref-seen").checked = !!state.prefs.mark_seen;
  menu.classList.toggle("hidden");
});
document.addEventListener("click", (e) => {
  if (!$("menu").contains(e.target)) $("menu").classList.add("hidden");
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("menu").classList.add("hidden");
});
$("pref-seen").addEventListener("change", async (e) => {
  const r = await call("set_pref", "mark_seen", e.target.checked);
  if (r.status === "ok") {
    state.prefs = r.prefs;
    toast(r.prefs.mark_seen ? "Tes contacts verront « Vu » quand tu lis leurs messages."
                            : "Lecture discrète : tes contacts ne verront plus « Vu ».", "info");
  }
});
$("menu-refresh").addEventListener("click", async () => {
  $("menu").classList.add("hidden");
  await refreshInbox();
  if (state.current) await pollThread();
});
$("menu-logout").addEventListener("click", async () => {
  $("menu").classList.add("hidden");
  const name = state.viewer ? state.viewer.username : "";
  await call("logout");
  state.threads = [];
  state.viewer = null;
  showLogin(name, "");
});

/* ------------------------------------------------------------------ */
/* Demarrage                                                           */
/* ------------------------------------------------------------------ */

async function boot() {
  api = window.pywebview.api;
  autosize();
  const r = await call("init");
  if (r.status === "ok") startMain();
  else showLogin(r.username || "", r.message || "");
}

if (window.pywebview && window.pywebview.api) boot();
else window.addEventListener("pywebviewready", boot, { once: true });
