"""Serveur MCP (Model Context Protocol) : permet a une IA (Claude Code,
Claude Desktop, ...) de lire et d'envoyer des messages Instagram.

    chat.exe mcp                  lecture + envoi
    chat.exe mcp --lecture-seule  lecture seulement

Transport stdio : un message JSON-RPC par ligne sur stdin / stdout.
Rien d'autre ne doit etre ecrit sur stdout (les journaux vont dans
%APPDATA%\\chat\\chat.log).
"""
import json
import logging
import sys
import threading
import time
from collections import deque

from . import lookup
from .export import MEDIA_NOTE, message_public, names, thread_public
from .instagram import MAX_MESSAGE_LEN, Instagram

log = logging.getLogger("chat.mcp")

SERVER_VERSION = "1.1.0"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

SEND_MIN_INTERVAL = 3.0          # secondes entre deux envois
SEND_MAX_PER_HOUR = 30           # au-dela, Instagram risque de bloquer le compte
WAIT_POLL = 8.0                  # rythme de verification dans attendre_messages

INSTRUCTIONS = (
    "Accès aux messages privés Instagram de l'utilisateur, via son propre compte. "
    "Les messages envoyés partent de SON compte, à de vraies personnes : n'envoie que ce que "
    "l'utilisateur a demandé ou validé, et ne te fais pas passer pour lui sans son accord. "
    "Pour désigner une conversation, utilise l'id renvoyé par lister_conversations "
    "(ou un @pseudo pour une conversation à deux). Lis peu de messages à la fois (nombre). "
    + MEDIA_NOTE
)

CONV_PARAM = {
    "type": "string",
    "description": "Conversation : id renvoyé par lister_conversations, @pseudo (conversation à deux), "
                   "ou nom de la conversation.",
}

TOOLS = [
    {
        "name": "compte",
        "title": "Compte Instagram connecté",
        "description": "Renvoie le compte Instagram connecté (celui depuis lequel les messages sont lus et envoyés).",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "lister_conversations",
        "title": "Lister les conversations",
        "description": "Liste les conversations privées Instagram, de la plus récente à la plus ancienne, "
                       "avec leur id, les participants, le dernier message et l'état lu / non lu.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "nombre": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20,
                           "description": "Nombre de conversations (défaut 20)."},
                "non_lus_seulement": {"type": "boolean", "default": False,
                                      "description": "Ne garder que les conversations non lues."},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "lire_messages",
        "title": "Lire les derniers messages",
        "description": "Lit les N derniers messages d'une conversation, en partant du plus récent "
                       "(renvoyés du plus ancien au plus récent). Seuls ces N messages sont téléchargés. "
                       "Par défaut, l'accusé de lecture « Vu » n'est pas envoyé.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation": CONV_PARAM,
                "nombre": {"type": "integer", "minimum": 1, "maximum": 100, "default": 10,
                           "description": "Nombre de messages (défaut 10)."},
                "marquer_vu": {"type": "boolean", "default": False,
                               "description": "Envoyer l'accusé de lecture « Vu » (défaut : non)."},
            },
            "required": ["conversation"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
    {
        "name": "envoyer_message",
        "title": "Envoyer un message",
        "description": "Envoie un message texte Instagram DEPUIS LE COMPTE DE L'UTILISATEUR, à une vraie "
                       "personne. Avec un @pseudo sans conversation existante, une nouvelle conversation "
                       f"privée est créée. Texte seulement, {MAX_MESSAGE_LEN} caractères maximum, "
                       f"{SEND_MAX_PER_HOUR} messages par heure au plus.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation": CONV_PARAM,
                "texte": {"type": "string", "minLength": 1, "maxLength": MAX_MESSAGE_LEN,
                          "description": "Texte du message."},
            },
            "required": ["conversation", "texte"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False,
                        "idempotentHint": False, "openWorldHint": True},
    },
    {
        "name": "attendre_messages",
        "title": "Attendre de nouveaux messages",
        "description": "Attend l'arrivée de nouveaux messages envoyés par d'autres personnes, dans une "
                       "conversation ou (sans conversation) dans toute la boîte de réception, jusqu'à "
                       "delai_max_secondes. Utile après envoyer_message pour attendre la réponse.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "conversation": dict(CONV_PARAM, description=CONV_PARAM["description"]
                                     + " Facultatif : sans conversation, surveille toute la boîte."),
                "apres_id": {"type": "string",
                             "description": "Ne renvoyer que les messages postérieurs à ce message (id). "
                                            "Par défaut : ceux arrivés après l'appel."},
                "delai_max_secondes": {"type": "integer", "minimum": 10, "maximum": 300, "default": 60},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": True},
    },
]


class ToolError(Exception):
    pass


def _int(args: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        value = int(args.get(key, default))
    except (TypeError, ValueError):
        raise ToolError(f"« {key} » doit être un nombre entier.")
    return max(lo, min(value, hi))


class Server:
    def __init__(self, ig: Instagram, read_only: bool = False):
        self.ig = ig
        self.read_only = read_only
        self._out = sys.stdout.buffer
        self._write_lock = threading.Lock()
        self._send_lock = threading.Lock()
        self._sent = deque()
        self._last_send = 0.0
        self._cancels = {}
        self._logged = False

    # ---- transport --------------------------------------------------------

    def _write(self, obj: dict):
        data = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._write_lock:
            self._out.write(data)
            self._out.flush()

    def _reply(self, req_id, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": req_id}
        if error:
            msg["error"] = error
        else:
            msg["result"] = result
        self._write(msg)

    def run(self) -> int:
        # Protege le canal : tout print() parasite part sur stderr.
        sys.stdout = sys.stderr
        log.info("serveur MCP demarre (lecture seule=%s)", self.read_only)
        for raw in sys.stdin.buffer:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                self._reply(None, error={"code": -32700, "message": "JSON invalide"})
                continue
            for item in (msg if isinstance(msg, list) else [msg]):
                self._dispatch(item)
        log.info("serveur MCP arrete")
        return 0

    def _dispatch(self, msg: dict):
        if not isinstance(msg, dict):
            return
        method, req_id, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:
            return                                  # reponse a une requete du client : ignoree
        if req_id is None:                          # notification
            if method == "notifications/cancelled":
                event = self._cancels.get(params.get("requestId"))
                if event:
                    event.set()
            return
        if method == "initialize":
            asked = params.get("protocolVersion")
            self._reply(req_id, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "chat", "title": "chat (Instagram)", "version": SERVER_VERSION},
                "instructions": INSTRUCTIONS,
            })
        elif method == "ping":
            self._reply(req_id, {})
        elif method == "tools/list":
            tools = [t for t in TOOLS if not (self.read_only and t["name"] == "envoyer_message")]
            self._reply(req_id, {"tools": tools})
        elif method == "tools/call":
            event = threading.Event()
            self._cancels[req_id] = event
            threading.Thread(target=self._call, args=(req_id, params, event), daemon=True).start()
        else:
            self._reply(req_id, error={"code": -32601, "message": f"Méthode inconnue : {method}"})

    def _call(self, req_id, params: dict, cancel: threading.Event):
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            handler = getattr(self, "tool_" + str(name), None)
            if handler is None or (self.read_only and name == "envoyer_message"):
                raise ToolError(f"Outil inconnu : {name}")
            if not isinstance(args, dict):
                raise ToolError("Arguments invalides.")
            self._ensure_login()
            result = handler(args, cancel)
            text = json.dumps(result, ensure_ascii=False, indent=1)
            response = {"content": [{"type": "text", "text": text}], "isError": False}
        except ToolError as e:
            response = {"content": [{"type": "text", "text": str(e)}], "isError": True}
        except Exception as e:                       # ne jamais faire tomber le serveur
            log.exception("outil %s", name)
            response = {"content": [{"type": "text", "text": f"Erreur interne : {e}"}], "isError": True}
        finally:
            self._cancels.pop(req_id, None)
        if not cancel.is_set():
            self._reply(req_id, response)

    # ---- outils -----------------------------------------------------------

    def _ensure_login(self):
        if self._logged and self.ig._cl:
            return
        if self.ig.restore().get("status") != "ok":
            raise ToolError("chat n'est pas connecté à Instagram. Demande à l'utilisateur d'ouvrir chat.exe "
                            "(double-clic) et de se connecter, puis réessaie.")
        self._logged = True

    def _check(self, r: dict) -> dict:
        if r.get("status") != "ok":
            if r.get("code") == "login_required":
                self._logged = False
            raise ToolError(r.get("message") or "Erreur Instagram.")
        return r

    def _resolve(self, ref) -> str:
        if not isinstance(ref, str) or not ref.strip():
            raise ToolError("« conversation » est obligatoire.")
        thread_id, info = lookup.resolve(self.ig, ref, allow_index=False)
        if not thread_id:
            raise ToolError(info)
        return thread_id

    def tool_compte(self, args, cancel):
        return {"pseudo": "@" + (self.ig.username or "?"), "id": self.ig.viewer_id}

    def tool_lister_conversations(self, args, cancel):
        n = _int(args, "nombre", 20, 1, 50)
        r, threads = lookup.fetch_threads(self.ig, n)
        self._check(r)
        if args.get("non_lus_seulement"):
            threads = [t for t in threads if t["unread"]]
        return {
            "compte": "@" + r["viewer"]["username"],
            "conversations": [thread_public(t) for t in threads],
            "demandes_en_attente": r.get("pending", 0),
        }

    def tool_lire_messages(self, args, cancel):
        thread_id = self._resolve(args.get("conversation"))
        n = _int(args, "nombre", 10, 1, 100)
        r = self._check(self.ig.recent_messages(thread_id, n, mark_seen=bool(args.get("marquer_vu"))))
        users = names(r["thread"])
        return {
            "conversation": thread_public(r["thread"]),
            "messages": [message_public(m, users) for m in r["messages"]],
            "plus_anciens_disponibles": bool(r.get("cursor")),
        }

    def tool_envoyer_message(self, args, cancel):
        ref = args.get("conversation")
        text = args.get("texte")
        if not isinstance(text, str) or not text.strip():
            raise ToolError("« texte » est obligatoire.")
        if len(text) > MAX_MESSAGE_LEN:
            raise ToolError(f"Message trop long ({MAX_MESSAGE_LEN} caractères maximum).")

        with self._send_lock:
            now = time.time()
            while self._sent and now - self._sent[0] > 3600:
                self._sent.popleft()
            if len(self._sent) >= SEND_MAX_PER_HOUR:
                raise ToolError(f"Limite de {SEND_MAX_PER_HOUR} messages par heure atteinte "
                                "(protection contre un blocage du compte par Instagram). Réessaie plus tard.")
            wait = SEND_MIN_INTERVAL - (now - self._last_send)
            if wait > 0:
                time.sleep(wait)

            if not isinstance(ref, str) or not ref.strip():
                raise ToolError("« conversation » est obligatoire.")
            thread_id, info = lookup.resolve(self.ig, ref, allow_index=False)
            if thread_id:
                self._check(self.ig.send(thread_id, text))
                target = {"conversation_id": thread_id}
                if info:
                    target["nom"] = info
            elif ref.strip().startswith("@"):
                self._check(self.ig.send_to_user(ref, text))
                target = {"nouvelle_conversation_avec": ref.strip()}
            else:
                raise ToolError(info)
            self._last_send = time.time()
            self._sent.append(self._last_send)
        log.info("message envoye par l'IA (%d caracteres)", len(text))
        return dict({"envoye": True}, **target)

    def tool_attendre_messages(self, args, cancel):
        timeout = _int(args, "delai_max_secondes", 60, 10, 300)
        deadline = time.time() + timeout
        ref = args.get("conversation")
        after_id = args.get("apres_id")

        if ref:
            thread_id = self._resolve(ref)
            first = self._check(self.ig.thread(thread_id, limit=20, mark_seen=False))
            msgs = first["messages"]
            # Messages deja connus au depart : ignores (par id, puis par date).
            known = [m for m in msgs if m["id"] == str(after_id)] if after_id else []
            if after_id and not known:
                baseline, seen = 0, set()               # id introuvable : tout est nouveau
            elif known:
                baseline = known[0]["ts"]
                seen = {m["id"] for m in msgs if m["ts"] <= baseline}
            else:
                baseline = max((m["ts"] for m in msgs), default=0)
                seen = {m["id"] for m in msgs}
            page = first
            while True:
                users = names(page["thread"])
                new = [m for m in page["messages"]
                       if not m["mine"] and m["id"] not in seen and m["ts"] >= baseline]
                if new:
                    return {"conversation": thread_public(page["thread"]),
                            "nouveaux_messages": [message_public(m, users) for m in new]}
                if time.time() + WAIT_POLL > deadline or cancel.wait(WAIT_POLL):
                    return {"nouveaux_messages": [], "delai_ecoule": True}
                page = self._check(self.ig.thread(thread_id, limit=20, mark_seen=False))

        r, threads = lookup.fetch_threads(self.ig, 20)
        self._check(r)
        baseline = {t["id"]: t["ts"] for t in threads}
        while True:
            if time.time() + WAIT_POLL > deadline or cancel.wait(WAIT_POLL):
                return {"conversations_actives": [], "delai_ecoule": True}
            r, threads = lookup.fetch_threads(self.ig, 20)
            self._check(r)
            active = [t for t in threads if t["ts"] > baseline.get(t["id"], 0) and not t["last_mine"]]
            if active:
                return {"conversations_actives": [thread_public(t) for t in active],
                        "conseil": "Utilise lire_messages avec l'id pour lire ces messages."}


def serve(ig: Instagram, read_only: bool = False) -> int:
    try:
        return Server(ig, read_only).run()
    finally:
        ig.save()
