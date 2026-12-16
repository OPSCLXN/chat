"""Couche Instagram : connexion, boite de reception, conversations, envoi.

S'appuie sur instagrapi (API privee de l'appli Android). Les reponses brutes
sont converties en dictionnaires simples pour l'interface ; on evite les
modeles pydantic d'instagrapi pour la lecture, car un seul type de message
inconnu suffit a les faire echouer.
"""
import json
import logging
import queue
import threading
import time

import pydantic
import requests
from instagrapi import Client
from instagrapi.exceptions import (
    AccountSuspended,
    BadCredentials,
    BadPassword,
    ChallengeError,
    ClientConnectionError,
    ClientError,
    ClientForbiddenError,
    ClientNeedsUpgradeError,
    ClientNotFoundError,
    ClientRequestTimeout,
    ClientThrottledError,
    DirectThreadNotFound,
    FeedbackRequired,
    LoginRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    ReloginAttemptExceeded,
    SentryBlock,
    TwoFactorRequired,
    UserNotFound,
)

from . import store

log = logging.getLogger("chat.instagram")

MAX_MESSAGE_LEN = 1000          # limite d'Instagram pour un message texte
SAVE_EVERY = 300                # sauvegarde periodique de la session (s)


class PasswordChangeRequired(Exception):
    pass


def explain_login_refusal(exc: Exception):
    """Quand la connexion moderne (CAA) echoue, instagrapi retente l'ancienne
    methode, qui repond "version obsolete" et masque la vraie raison. instagrapi
    garde la premiere reponse dans exc.caa_initial_outcome : on y cherche la
    vraie cause. Ces donnees restent locales (jamais journalisees ni affichees)."""
    outcome = getattr(exc, "caa_initial_outcome", None)
    if not outcome:
        return None
    try:
        text = json.dumps(outcome, ensure_ascii=False, default=str).lower()
    except Exception:
        return None
    if any(s in text for s in ("can't find account", "can\\u2019t find account", "cant_find_account",
                                "find your account", "introuvable", "ne trouvons pas votre compte")):
        return _error("bad_credentials", "Instagram ne trouve pas ce compte : vérifie le nom d'utilisateur.")
    if any(s in text for s in ("incorrect password", "password you entered is incorrect",
                                "mot de passe incorrect", "mot de passe que vous avez saisi",
                                "account_recovery")):
        return _error("bad_password", "Instagram a refusé le mot de passe. Vérifie-le (majuscules, "
                                      "caractères comme « ! »), ou utilise « Se connecter via la page "
                                      "Instagram » ci-dessous.")
    return None


# --------------------------------------------------------------------------
# Conversion des donnees brutes
# --------------------------------------------------------------------------

def _ts_ms(value) -> int:
    """Horodatage Instagram (souvent en microsecondes) -> millisecondes."""
    try:
        v = int(value)
    except (TypeError, ValueError):
        return 0
    if v > 10 ** 14:
        return v // 1000
    if v > 10 ** 11:
        return v
    return v * 1000


def _first(value):
    if isinstance(value, list):
        return value[0] if value else {}
    return value if isinstance(value, dict) else {}


def _best_image(media) -> str:
    if not isinstance(media, dict):
        return None
    candidates = (media.get("image_versions2") or {}).get("candidates") or []
    if candidates:
        best = min(candidates, key=lambda c: abs((c.get("width") or 0) - 640))
        return best.get("url")
    carousel = media.get("carousel_media") or []
    if carousel:
        return _best_image(carousel[0])
    return media.get("thumbnail_url") or media.get("display_url")


def _video_url(media) -> str:
    if not isinstance(media, dict):
        return None
    versions = media.get("video_versions") or []
    if versions:
        return versions[0].get("url")
    carousel = media.get("carousel_media") or []
    return _video_url(carousel[0]) if carousel else None


def _post_link(media) -> str:
    code = media.get("code") if isinstance(media, dict) else None
    if not code:
        return None
    kind = "reel" if media.get("product_type") == "clips" else "p"
    return f"https://www.instagram.com/{kind}/{code}/"


def _user_id(user: dict) -> str:
    return str(user.get("pk") or user.get("pk_id") or user.get("id") or user.get("strong_id__") or "")


def _fill_share(m: dict, media: dict, label: str) -> None:
    user = media.get("user") or {}
    caption = (media.get("caption") or {}).get("text") if isinstance(media.get("caption"), dict) else None
    m["image"] = _best_image(media)
    m["link"] = _post_link(media)
    m["title"] = f"{label} de @{user['username']}" if user.get("username") else label
    if caption:
        m["subtitle"] = caption[:160]


def normalize_message(item: dict, viewer_id: str) -> dict:
    t = item.get("item_type") or ""
    sender = str(item.get("user_id") or "")
    m = {
        "id": str(item.get("item_id") or item.get("id") or ""),
        "sender": sender,
        "mine": sender == str(viewer_id),
        "ts": _ts_ms(item.get("timestamp")),
        "type": t,
        "text": None, "image": None, "video": None, "audio": None,
        "link": None, "title": None, "subtitle": None, "note": None,
        "system": False, "big": False, "reply": None, "reactions": [],
    }

    if t == "text":
        m["text"] = item.get("text")
    elif t == "link":
        link = item.get("link") or {}
        ctx = link.get("link_context") or {}
        m["text"] = link.get("text")
        m["link"] = ctx.get("link_url")
        m["title"] = ctx.get("link_title")
        m["subtitle"] = ctx.get("link_summary")
        m["image"] = ctx.get("link_image_url")
    elif t == "media":
        media = item.get("media") or {}
        m["image"] = _best_image(media)
        m["video"] = _video_url(media)
    elif t in ("raven_media", "visual_media"):
        visual = item.get("visual_media") or item.get("raven_media") or {}
        media = visual.get("media") or visual
        m["image"] = _best_image(media)
        m["video"] = _video_url(media)
        if not m["image"]:
            m["note"] = "Photo ou vidéo éphémère (à ouvrir dans l'appli Instagram)"
    elif t == "media_share":
        _fill_share(m, item.get("media_share") or {}, "Publication")
    elif t == "clip":
        _fill_share(m, (item.get("clip") or {}).get("clip") or {}, "Reel")
    elif t == "felix_share":
        _fill_share(m, (item.get("felix_share") or {}).get("video") or {}, "Vidéo")
    elif t == "story_share":
        share = item.get("story_share") or {}
        if share.get("media"):
            _fill_share(m, share["media"], "Story")
            m["link"] = None
        else:
            m["note"] = share.get("message") or "Story indisponible"
    elif t == "reel_share":
        share = item.get("reel_share") or {}
        m["text"] = share.get("text")
        m["image"] = _best_image(share.get("media") or {})
        m["subtitle"] = {"reply": "A répondu à ta story", "mention": "T'a mentionné dans sa story",
                         "reaction": "A réagi à ta story"}.get(share.get("type"), "Story")
        if m["mine"]:
            m["subtitle"] = "Réponse à sa story" if share.get("type") == "reply" else "Story"
    elif t.startswith("xma") or t == "generic_xma":
        x = _first(item.get(t))
        if not x:
            for key in ("xma_media_share", "xma_clip", "xma_story_share", "xma_reel_share", "xma_link"):
                x = _first(item.get(key))
                if x:
                    break
        m["image"] = x.get("preview_url") or (x.get("preview_url_info") or {}).get("url")
        m["title"] = x.get("title_text") or x.get("header_title_text")
        m["subtitle"] = x.get("subtitle_text") or x.get("caption_body_text")
        m["link"] = x.get("target_url")
        if not (m["image"] or m["title"]):
            m["note"] = "Contenu partagé (à ouvrir dans l'appli Instagram)"
    elif t == "voice_media":
        media = (item.get("voice_media") or {}).get("media") or {}
        m["audio"] = (media.get("audio") or {}).get("audio_src")
        if not m["audio"]:
            m["note"] = "Message vocal"
    elif t == "animated_media":
        images = (item.get("animated_media") or {}).get("images") or {}
        m["image"] = (images.get("fixed_height") or {}).get("url")
    elif t == "like":
        m["text"] = item.get("like") or "❤️"
        m["big"] = True
    elif t == "action_log":
        m["system"] = True
        m["text"] = (item.get("action_log") or {}).get("description")
    elif t == "video_call_event":
        m["system"] = True
        m["text"] = (item.get("video_call_event") or {}).get("description") or "Appel vidéo"
    elif t == "placeholder":
        ph = item.get("placeholder") or {}
        m["note"] = ph.get("message") or ph.get("title") or "Message indisponible"
    elif t == "profile":
        p = item.get("profile") or {}
        if p.get("username"):
            m["title"] = p.get("full_name") or p["username"]
            m["subtitle"] = "@" + p["username"]
            m["image"] = p.get("profile_pic_url")
            m["link"] = f"https://www.instagram.com/{p['username']}/"

    if not any(m[k] for k in ("text", "image", "audio", "title", "note")):
        m["note"] = f"Message non pris en charge ({t or 'inconnu'}) : ouvre l'appli Instagram pour le voir"

    replied = item.get("replied_to_message")
    if isinstance(replied, dict) and replied:
        quoted = normalize_message({k: v for k, v in replied.items() if k != "replied_to_message"}, viewer_id)
        m["reply"] = {"sender": quoted["sender"], "mine": quoted["mine"], "text": preview_text(quoted)}

    reactions = item.get("reactions") or {}
    for r in reactions.get("emojis") or []:
        if r.get("emoji"):
            m["reactions"].append({"emoji": r["emoji"], "sender": str(r.get("sender_id") or "")})
    for r in reactions.get("likes") or []:
        m["reactions"].append({"emoji": "❤️", "sender": str(r.get("sender_id") or "")})
    return m


def preview_text(m: dict) -> str:
    if not m:
        return ""
    if m.get("text"):
        text = m["text"]
    elif m.get("audio"):
        text = "🎤 Message vocal"
    elif m.get("video") and not m.get("title"):
        text = "🎥 Vidéo"
    elif m.get("image") and not m.get("title"):
        text = "📷 Photo"
    else:
        text = m.get("title") or m.get("note") or ""
    text = " ".join(str(text).split())
    return text[:120]


def normalize_thread(t: dict, viewer_id: str) -> dict:
    users = [u for u in (t.get("users") or []) if isinstance(u, dict)]
    is_group = bool(t.get("is_group")) or len(users) > 1
    people = [{
        "id": _user_id(u),
        "username": u.get("username") or "",
        "name": u.get("full_name") or u.get("username") or "",
        "pic": u.get("profile_pic_url"),
    } for u in users]

    if is_group:
        title = t.get("thread_title") or ", ".join(p["name"] for p in people[:4]) or "Groupe"
        handle = f"{len(people) + 1} participants"
    elif people:
        title = people[0]["name"] or t.get("thread_title") or "Conversation"
        handle = "@" + people[0]["username"] if people[0]["username"] else ""
    else:
        title = t.get("thread_title") or "Conversation"
        handle = ""

    items = t.get("items") or []
    last_raw = items[0] if items else t.get("last_permanent_item")
    last = normalize_message(last_raw, viewer_id) if isinstance(last_raw, dict) and last_raw else None

    seen_at = t.get("last_seen_at") or {}
    my_seen = _ts_ms((seen_at.get(str(viewer_id)) or {}).get("timestamp"))
    others_seen = max((_ts_ms((v or {}).get("timestamp")) for k, v in seen_at.items()
                       if str(k) != str(viewer_id)), default=0)

    unread = False
    if last and not last["mine"]:
        unread = t.get("read_state") == 1 or (my_seen > 0 and last["ts"] > my_seen)

    preview = preview_text(last) if last else ""
    if last and last["mine"] and preview and not last["system"]:
        preview = "Toi : " + preview

    return {
        "id": str(t.get("thread_id") or ""),
        "title": title,
        "handle": handle,
        "group": is_group,
        "users": people,
        "avatars": [p["pic"] for p in people[:2] if p["pic"]],
        "preview": preview,
        "ts": _ts_ms(t.get("last_activity_at")) or (last["ts"] if last else 0),
        "unread": bool(unread),
        "last_mine": bool(last and last["mine"]),
        "muted": bool(t.get("muted")),
        "seen_by_others": others_seen,
    }


# --------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------

def _error(code: str, message: str) -> dict:
    return {"status": "error", "code": code, "message": message}


class Instagram:
    """Toutes les methodes renvoient des dictionnaires serialisables en JSON."""

    def __init__(self, notify):
        self._notify = notify            # notify(evenement, donnees) -> interface
        self._lock = threading.RLock()
        self._cl = None
        self._pending = None             # (username, password, client) pendant la 2FA
        self._codes = queue.Queue()
        self._last_save = 0.0
        self._seen_marked = {}
        self.username = None
        self.viewer_id = None
        self.prefs = store.load_prefs()

    # ---- fabrication du client ------------------------------------------

    def _challenge_code(self, username, choice):
        """Appele par instagrapi quand Instagram envoie un code de securite."""
        where = "par SMS" if getattr(choice, "name", "") == "SMS" else "par e-mail"
        while not self._codes.empty():
            self._codes.get_nowait()
        self._notify("code_required", {"where": where})
        try:
            return (self._codes.get(timeout=600) or "").strip()
        except queue.Empty:
            return ""

    def _change_password(self, username):
        raise PasswordChangeRequired()

    def _make_client(self, settings=None) -> Client:
        cl = Client(delay_range=[0.3, 1.0])
        if settings:
            cl.set_settings(settings)
        else:
            device = store.load_device()
            known = {k: device[k] for k in store.DEVICE_KEYS if k in device}
            if known:
                cl.set_settings(known)
            else:
                cl.set_locale("fr_FR")
                cl.set_country("FR")
                cl.set_country_code(33)
                cl.set_timezone_offset(time.localtime().tm_gmtoff)
                store.save_device(cl.get_settings())   # meme "telephone" aux prochains essais
        cl.challenge_code_handler = self._challenge_code
        cl.change_password_handler = self._change_password
        return cl

    def _save(self) -> None:
        if self._cl and self.username:
            try:
                store.save_session(self.username, self._cl.get_settings())
                self._last_save = time.time()
            except Exception:
                log.exception("sauvegarde de la session impossible")

    def _forget(self) -> None:
        self._cl = None
        self.viewer_id = None
        self._seen_marked.clear()
        store.clear_session()

    # ---- traduction des erreurs -----------------------------------------

    def _fail(self, e: Exception) -> dict:
        if isinstance(e, (LoginRequired, ReloginAttemptExceeded)):
            self._forget()
            return _error("login_required", "Ta session a expiré : reconnecte-toi.")
        if isinstance(e, BadPassword):
            return _error("bad_password", "Mot de passe incorrect.")
        if isinstance(e, (BadCredentials, UserNotFound)):
            return _error("bad_credentials", "Nom d'utilisateur ou mot de passe incorrect.")
        if isinstance(e, PasswordChangeRequired):
            return _error("challenge", "Instagram demande de changer ton mot de passe. "
                                       "Fais-le dans l'appli officielle, puis reconnecte-toi ici.")
        if isinstance(e, ChallengeError):
            return _error("challenge", "Instagram demande une vérification de sécurité. Ouvre l'appli "
                                       "Instagram sur ton téléphone, confirme que c'est bien toi "
                                       "(« C'était moi »), puis réessaie.")
        if isinstance(e, AccountSuspended):
            return _error("suspended", "Ce compte est suspendu par Instagram.")
        if isinstance(e, ClientNeedsUpgradeError):
            return _error("use_web_login", "Instagram a refusé la connexion directe depuis chat (le plus "
                                           "souvent : mot de passe incorrect). Vérifie le mot de passe, "
                                           "ou utilise « Se connecter via la page Instagram ».")
        if isinstance(e, (PleaseWaitFewMinutes, RateLimitError, ClientThrottledError, SentryBlock)):
            return _error("rate_limit", "Instagram limite les requêtes pour l'instant : attends quelques minutes.")
        if isinstance(e, FeedbackRequired):
            return _error("blocked", "Instagram a bloqué temporairement cette action. Réessaie plus tard.")
        if isinstance(e, (DirectThreadNotFound, ClientNotFoundError)):
            return _error("not_found", "Conversation introuvable.")
        if isinstance(e, ClientForbiddenError):
            self._forget()
            return _error("login_required", "Instagram a refusé l'accès : reconnecte-toi.")
        if isinstance(e, (ClientConnectionError, ClientRequestTimeout, requests.ConnectionError,
                          requests.Timeout)):
            return _error("network", "Pas de connexion à Instagram. Vérifie ta connexion internet.")
        log.exception("erreur Instagram")
        if isinstance(e, ClientError):
            return _error("instagram", f"Erreur Instagram : {e}")
        return _error("internal", f"Erreur inattendue : {e}")

    def _require(self) -> Client:
        if not self._cl:
            raise LoginRequired("pas de session")
        return self._cl

    # ---- session ----------------------------------------------------------

    def restore(self) -> dict:
        data = store.load_session()
        last = store.load_device().get("last_username", "")
        if not data or not data.get("settings"):
            return {"status": "login", "username": last}
        with self._lock:
            try:
                cl = self._make_client(data["settings"])
            except Exception:
                log.exception("session illisible")
                store.clear_session()
                return {"status": "login", "username": last}
            if not cl.user_id:
                store.clear_session()
                return {"status": "login", "username": last}
            self._cl = cl
            self.username = data.get("username") or last
            self.viewer_id = str(cl.user_id)
        return {"status": "ok", "username": self.username}

    def login(self, username: str, password: str) -> dict:
        username = (username or "").strip().lstrip("@").lower()
        if not username or not password:
            return _error("input", "Entre ton nom d'utilisateur et ton mot de passe.")
        with self._lock:
            cl = self._make_client()
            return self._do_login(cl, username, password, "")

    def login_2fa(self, code: str) -> dict:
        code = "".join((code or "").split())
        if not self._pending:
            return _error("input", "Recommence la connexion.")
        if not code:
            return _error("input", "Entre le code reçu.")
        username, password, cl = self._pending
        with self._lock:
            return self._do_login(cl, username, password, code)

    def _do_login(self, cl: Client, username: str, password: str, code: str) -> dict:
        try:
            logged = cl.login(username, password, verification_code=code)
        except TwoFactorRequired:
            self._pending = (username, password, cl)
            if code:
                return {"status": "2fa", "message": "Code incorrect ou expiré, réessaie."}
            return {"status": "2fa", "message": "Entre le code de double authentification "
                                                "(SMS ou appli d'authentification)."}
        except Exception as e:
            not_about_code = (ChallengeError, ClientConnectionError, ClientRequestTimeout,
                              PleaseWaitFewMinutes, RateLimitError, ClientThrottledError,
                              SentryBlock, AccountSuspended)
            if code and isinstance(e, ClientError) and not isinstance(e, not_about_code):
                self._pending = (username, password, cl)
                return {"status": "2fa", "message": "Code refusé par Instagram, réessaie."}
            self._pending = None
            explained = explain_login_refusal(e)
            if explained:
                log.warning("connexion refusee : %s (%s)", explained["code"], type(e).__name__)
                return explained
            return self._fail(e)
        if not logged or not cl.user_id:
            self._pending = None
            return _error("instagram", "Instagram a refusé la connexion. Réessaie dans quelques minutes.")
        self._pending = None
        self._cl = cl
        self.username = username
        self.viewer_id = str(cl.user_id)
        self._seen_marked.clear()
        self._save()
        return {"status": "ok", "username": username}

    def login_sessionid(self, sessionid: str) -> dict:
        """Connexion a partir du cookie de session obtenu sur la vraie page
        de connexion d'Instagram (fenetre "Se connecter via la page Instagram")."""
        if not sessionid or not sessionid[:1].isdigit():
            return _error("instagram", "Instagram n'a pas fourni de session. Réessaie.")
        with self._lock:
            cl = self._make_client()
            try:
                cl.login_by_sessionid(sessionid)
            except Exception as e:
                return self._fail(e)
            if not cl.user_id:
                return _error("instagram", "Instagram n'a pas accepté la session. Réessaie.")
            self._pending = None
            self._cl = cl
            self.username = (cl.username or "").lower() or None
            self.viewer_id = str(cl.user_id)
            self._seen_marked.clear()
            self._save()
        return {"status": "ok", "username": self.username}

    def cancel_login(self) -> dict:
        self._pending = None
        self._codes.put("")
        return {"status": "ok"}

    def submit_code(self, code: str) -> dict:
        self._codes.put("".join((code or "").split()))
        return {"status": "ok"}

    def logout(self) -> dict:
        with self._lock:
            cl = self._cl
            self._forget()
            self.username = None
        if cl:
            try:
                cl.logout()                 # invalide aussi la session chez Instagram
            except Exception:
                pass
        return {"status": "ok"}

    def save(self) -> None:
        with self._lock:
            self._save()

    # ---- messages -------------------------------------------------------

    def inbox(self, cursor: str = None, limit: int = 20) -> dict:
        limit = max(1, min(int(limit or 20), 20))
        with self._lock:
            try:
                cl = self._require()
                params = {
                    "eb_device_id": "0",
                    "igd_request_log_tracking_id": cl.generate_uuid(),
                    "visual_message_return_type": "unseen",
                    "thread_message_limit": "10",
                    "persistentBadging": "true",
                    "limit": str(limit),
                    "is_prefetching": "false",
                    "fetch_reason": "manual_refresh",
                    "include_old_mrs": "false",
                    "no_pending_badge": "true",
                    "push_disabled": "true" if cl.push_disabled else "false",
                }
                if cursor:
                    params.update({"cursor": cursor, "direction": "older", "fetch_reason": "page_scroll"})
                result = cl.private_request("direct_v2/inbox/", params=params)
            except Exception as e:
                return self._fail(e)
            if time.time() - self._last_save > SAVE_EVERY:
                self._save()

        viewer = result.get("viewer") or {}
        vid = _user_id(viewer) or self.viewer_id
        self.viewer_id = vid
        inbox = result.get("inbox") or {}
        threads = [normalize_thread(t, vid) for t in inbox.get("threads") or [] if isinstance(t, dict)]
        return {
            "status": "ok",
            "viewer": {
                "id": vid,
                "username": viewer.get("username") or self.username,
                "name": viewer.get("full_name") or viewer.get("username") or self.username,
                "pic": viewer.get("profile_pic_url"),
            },
            "threads": threads,
            "cursor": inbox.get("oldest_cursor") if inbox.get("has_older") else None,
            "pending": int(result.get("pending_requests_total") or 0),
        }

    def thread(self, thread_id: str, cursor: str = None, limit: int = 20, mark_seen: bool = None) -> dict:
        """Une page de messages (les plus recents d'abord cote Instagram).
        limit : nombre de messages demandes (20 max par page, comme l'appli).
        mark_seen : None = selon les preferences, False = lecture discrete."""
        limit = max(1, min(int(limit or 20), 20))
        if mark_seen is None:
            mark_seen = self.prefs.get("mark_seen", True)
        thread_id = str(thread_id or "")
        if not thread_id.isdigit():
            return _error("input", "Conversation invalide.")
        with self._lock:
            try:
                cl = self._require()
                params = {"visual_message_return_type": "unseen", "direction": "older",
                          "seq_id": "40065", "limit": str(limit)}
                if cursor:
                    params["cursor"] = cursor
                result = cl.private_request(f"direct_v2/threads/{thread_id}/", params=params)
            except Exception as e:
                return self._fail(e)

            t = result.get("thread") or {}
            vid = self.viewer_id or str(cl.user_id)
            items = [i for i in t.get("items") or [] if isinstance(i, dict)]

            # Accuse de lecture, comme l'appli officielle (desactivable).
            if not cursor and items and mark_seen:
                newest = items[0]
                newest_id = str(newest.get("item_id") or "")
                if (newest_id.isdigit() and str(newest.get("user_id")) != vid
                        and self._seen_marked.get(thread_id) != newest_id):
                    try:
                        cl.direct_message_seen(int(thread_id), int(newest_id))
                        self._seen_marked[thread_id] = newest_id
                    except Exception:
                        log.warning("accuse de lecture non envoye", exc_info=True)

        summary = normalize_thread(t, vid)
        summary["id"] = thread_id
        return {
            "status": "ok",
            "thread": summary,
            "messages": [normalize_message(i, vid) for i in reversed(items)],
            "cursor": t.get("oldest_cursor") if t.get("has_older") else None,
        }

    def recent_messages(self, thread_id: str, count: int = 20, mark_seen: bool = None) -> dict:
        """Les `count` messages les plus recents d'une conversation, du plus
        ancien au plus recent. Ne telecharge que ce qu'il faut : une page de
        `count` messages, ou plusieurs pages de 20 si count > 20."""
        count = max(1, int(count or 20))
        first = self.thread(thread_id, limit=min(count, 20), mark_seen=mark_seen)
        if first.get("status") != "ok":
            return first
        messages = first["messages"]
        cursor = first["cursor"]
        while cursor and len(messages) < count:
            page = self.thread(thread_id, cursor=cursor, limit=min(count - len(messages), 20),
                               mark_seen=False)
            if page.get("status") != "ok":
                break
            known = {m["id"] for m in messages}
            older = [m for m in page["messages"] if m["id"] not in known]
            if not older:
                break
            messages = older + messages
            cursor = page["cursor"]
        first["messages"] = messages[-count:]
        first["cursor"] = cursor
        return first

    def send_to_user(self, username: str, text: str) -> dict:
        """Message a quelqu'un sans conversation existante (par son @pseudo)."""
        username = (username or "").strip().lstrip("@")
        text = (text or "").strip()
        if not username or not text:
            return _error("input", "Pseudo ou message vide.")
        if len(text) > MAX_MESSAGE_LEN:
            return _error("input", f"Message trop long ({MAX_MESSAGE_LEN} caractères maximum).")
        with self._lock:
            try:
                cl = self._require()
                user_id = cl.user_id_from_username(username)
                cl.direct_send(text, user_ids=[int(user_id)])
            except pydantic.ValidationError:
                pass
            except Exception as e:
                return self._fail(e)
        return {"status": "ok"}

    def send(self, thread_id: str, text: str) -> dict:
        thread_id = str(thread_id or "")
        text = (text or "").strip()
        if not thread_id.isdigit():
            return _error("input", "Conversation invalide.")
        if not text:
            return _error("input", "Message vide.")
        if len(text) > MAX_MESSAGE_LEN:
            return _error("input", f"Message trop long ({MAX_MESSAGE_LEN} caractères maximum).")
        with self._lock:
            try:
                cl = self._require()
                cl.direct_send(text, thread_ids=[int(thread_id)])
            except pydantic.ValidationError:
                pass    # envoye ; seule la lecture de la reponse par instagrapi a echoue
            except Exception as e:
                return self._fail(e)
        return {"status": "ok"}

    # ---- preferences ----------------------------------------------------

    def get_prefs(self) -> dict:
        return dict(self.prefs)

    def set_pref(self, name: str, value) -> dict:
        if name not in store.DEFAULT_PREFS:
            return _error("input", "Préférence inconnue.")
        self.prefs[name] = bool(value)
        store.save_prefs(self.prefs)
        return {"status": "ok", "prefs": dict(self.prefs)}
