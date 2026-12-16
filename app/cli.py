"""chat en ligne de commande (sans fenetre).

  chat liste [-n N]                 conversations recentes (defaut : 20)
  chat lire <conv> [-n N]           les N derniers messages (defaut : 10)
  chat envoyer <conv> <message>     envoie un message
  chat moi                          compte connecte
  chat connexion [--mdp]            se connecter (page Instagram par defaut)
  chat deconnexion                  se deconnecter
  chat mcp [--lecture-seule]        serveur MCP pour une IA

<conv> : numero affiche par la derniere "chat liste", @pseudo, nom de la
conversation, ou identifiant.
"""
import argparse
import getpass
import json
import os
import shutil
import sys
from datetime import datetime

from . import store

store.setup_logging()

from . import export, lookup  # noqa: E402  (apres la configuration des logs)
from .instagram import Instagram  # noqa: E402

LAST_LIST = store.APP_DIR / "derniere_liste.json"

# --------------------------------------------------------------------------
# Affichage
# --------------------------------------------------------------------------


def _enable_ansi() -> bool:
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return False
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        k32.SetConsoleMode(handle, mode.value | 0x0004)   # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    return True


COLOR = False


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def dim(t): return _c("2", t)
def bold(t): return _c("1", t)
def accent(t): return _c("95", t)
def cyan(t): return _c("36", t)
def green(t): return _c("32", t)
def red(t): return _c("31", t)


def width() -> int:
    return max(40, shutil.get_terminal_size((100, 30)).columns)


def cut(text: str, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: max(0, n - 1)] + "…"


def short_time(ms: int) -> str:
    if not ms:
        return ""
    d, now = datetime.fromtimestamp(ms / 1000), datetime.now()
    if d.date() == now.date():
        return d.strftime("%H:%M")
    if (now.date() - d.date()).days == 1:
        return "hier"
    if (now - d).days < 6:
        return ["lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim."][d.weekday()]
    return d.strftime("%d/%m/%y")


DAYS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
          "septembre", "octobre", "novembre", "décembre"]


def day_label(ms: int) -> str:
    d, now = datetime.fromtimestamp(ms / 1000), datetime.now()
    if d.date() == now.date():
        return "Aujourd'hui"
    if (now.date() - d.date()).days == 1:
        return "Hier"
    label = f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"
    if d.year != now.year:
        label += f" {d.year}"
    return label.capitalize()


def error(r: dict) -> int:
    print(red("✗ " + (r.get("message") or "Erreur.")), file=sys.stderr)
    if r.get("code") == "login_required":
        print(dim("  Reconnecte-toi avec :  chat connexion"), file=sys.stderr)
    return 1


# --------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------


def make_client() -> Instagram:
    holder = {}

    def notify(event, data):
        if event == "code_required":
            code = input(f"Instagram t'a envoyé un code de sécurité {data['where']}. Code : ")
            holder["ig"].submit_code(code)

    ig = Instagram(notify)
    holder["ig"] = ig
    return ig


def require_session(ig: Instagram) -> bool:
    if ig.restore().get("status") == "ok":
        return True
    print(red("✗ Pas connecté."), "Lance d'abord :  chat connexion", file=sys.stderr)
    return False


def remember_list(threads) -> None:
    data = [{"id": t["id"], "title": t["title"]} for t in threads]
    try:
        store.ensure_dir()
        LAST_LIST.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def resolve(ig: Instagram, ref: str):
    try:
        saved = json.loads(LAST_LIST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = None
    return lookup.resolve(ig, ref, saved)


# --------------------------------------------------------------------------
# Commandes
# --------------------------------------------------------------------------


def cmd_liste(ig: Instagram, a) -> int:
    if not require_session(ig):
        return 1
    r, threads = lookup.fetch_threads(ig, max(1, min(a.n, 100)))
    if r["status"] != "ok":
        return error(r)
    remember_list(threads)
    if a.json:
        out = [dict({"numero": i}, **export.thread_public(t)) for i, t in enumerate(threads, 1)]
        print(json.dumps(out, ensure_ascii=False, indent=1))
        return 0

    w = width()
    print(dim(f"Conversations de @{r['viewer']['username']}"))
    for i, t in enumerate(threads, 1):
        mark = accent("●") if t["unread"] else " "
        head = f"{i:>3} {mark} {bold(t['title'])}"
        if t["handle"]:
            head += "  " + dim(t["handle"])
        head += "  " + dim(short_time(t["ts"]) + (" 🔕" if t["muted"] else ""))
        print(head)
        print("      " + (cut(t["preview"], w - 7) or dim("(vide)")))
    if r.get("pending"):
        print(dim(f"\n{r['pending']} demande(s) de message en attente (à accepter dans l'appli)."))
    print(dim("\nLire une conversation :  chat lire <numéro> [-n 10]"))
    return 0


def message_lines(m: dict) -> list:
    """Texte d'un message, en une ou plusieurs lignes."""
    parts = []
    if m.get("reply"):
        who = "toi" if m["reply"]["mine"] else m["reply"].get("name") or "message"
        parts.append(dim(f"↪ {who} : {cut(m['reply']['text'], 60)}"))
    if m.get("text"):
        parts.extend(m["text"].splitlines() or [""])
    if m.get("title"):                                # partage : titre, sans lien
        parts.append(f"[{m['title']}]")
        if m.get("subtitle"):
            parts.append(dim(cut(m["subtitle"], 100)))
    elif m.get("subtitle"):
        parts.append(dim(f"[{m['subtitle']}]"))
    elif m.get("type") == "link" and m.get("link") and not m.get("text"):
        parts.append(m["link"])
    label = export.media_label(m)                     # [photo], [vidéo]... jamais l'adresse
    if label and not (label == "[message vocal]" and m.get("note") == "Message vocal"):
        parts.append(dim(label))
    if m.get("note"):
        parts.append(dim(f"[{m['note']}]"))
    if m.get("reactions"):
        reactions = " ".join(r["emoji"] for r in m["reactions"][:6])
        parts[-1 if parts else 0:] = [(parts[-1] if parts else "") + "  " + reactions]
    return parts or [dim("[message vide]")]


def cmd_lire(ig: Instagram, a) -> int:
    if not require_session(ig):
        return 1
    thread_id, info = resolve(ig, a.conv)
    if not thread_id:
        return error({"message": info})
    n = max(1, min(a.n, 200))
    r = ig.recent_messages(thread_id, n, mark_seen=False if a.discret else None)
    if r["status"] != "ok":
        return error(r)
    t, msgs = r["thread"], r["messages"]
    if a.json:
        users = export.names(t)
        print(json.dumps({"conversation": export.thread_public(t),
                          "messages": [export.message_public(m, users) for m in msgs],
                          "plus_anciens_disponibles": bool(r.get("cursor"))}, ensure_ascii=False, indent=1))
        return 0

    names = {u["id"]: (u["name"] or u["username"]).split(" ")[0] if not t["group"] else (u["name"] or u["username"])
             for u in t["users"]}
    for m in msgs:                                    # nom de l'auteur du message cite
        if m.get("reply"):
            m["reply"]["name"] = names.get(m["reply"]["sender"])

    def sender(m):
        return "Toi" if m["mine"] else names.get(m["sender"], "?")

    col = min(14, max([len(sender(m)) for m in msgs if not m["system"]] or [3]))
    title = f"{t['title']}" + (f"  {t['handle']}" if t["handle"] else "")
    print(bold(title) + dim(f"  ·  {len(msgs)} dernier(s) message(s)"))

    prev_day = None
    for m in msgs:
        day = datetime.fromtimestamp(m["ts"] / 1000).date() if m["ts"] else None
        if day != prev_day:
            print(dim(f"\n  — {day_label(m['ts'])} —") if m["ts"] else "")
            prev_day = day
        hhmm = datetime.fromtimestamp(m["ts"] / 1000).strftime("%H:%M") if m["ts"] else "     "
        if m["system"]:
            print(f"  {dim(hhmm)}  {dim('· ' + (m.get('text') or m.get('note') or ''))}")
            continue
        who = sender(m)[:col].ljust(col)
        who = accent(who) if m["mine"] else cyan(who)
        lines = message_lines(m)
        print(f"  {dim(hhmm)}  {who}  {lines[0]}")
        for line in lines[1:]:
            print(" " * (col + 11) + line)

    last = msgs[-1] if msgs else None
    if last and last["mine"] and not t["group"] and t.get("seen_by_others", 0) >= last["ts"]:
        print(" " * (col + 11) + dim("Vu"))
    if r.get("cursor"):
        print(dim(f"\nMessages plus anciens :  chat lire {a.conv} -n {n + 20}"))
    if a.discret:
        print(dim("(lecture discrète : pas de « Vu » envoyé)"))
    return 0


def cmd_envoyer(ig: Instagram, a) -> int:
    if not require_session(ig):
        return 1
    text = " ".join(a.message)
    if text == "-":
        text = sys.stdin.read()
    text = text.strip()
    if not text:
        return error({"message": "Message vide."})

    thread_id, info = resolve(ig, a.conv)
    if thread_id:
        r = ig.send(thread_id, text)
        target = info or "la conversation"
    elif a.conv.startswith("@") and a.conv[1:].replace(".", "").replace("_", "").isalnum():
        r = ig.send_to_user(a.conv, text)       # nouvelle conversation a deux
        target = a.conv
    else:
        return error({"message": info + ("  (pour écrire à quelqu'un de nouveau : chat envoyer @pseudo \"…\")"
                                         if not a.conv.isdigit() else "")})
    if r["status"] != "ok":
        return error(r)
    print(green(f"✓ Envoyé à {target}"))
    return 0


def cmd_moi(ig: Instagram, a) -> int:
    data = store.load_session()
    if not data:
        print("Pas connecté.  chat connexion  pour te connecter.")
        return 1
    print(f"Connecté en tant que {bold('@' + str(data.get('username')))}")
    print(dim(f"Session : {store.SESSION_FILE} (chiffrée)"))
    return 0


def cmd_connexion(ig: Instagram, a) -> int:
    current = ig.restore()
    if current.get("status") == "ok" and not a.force:
        print(f"Déjà connecté en tant que @{current['username']}.")
        print(dim("Pour changer de compte :  chat deconnexion  puis  chat connexion"))
        return 0

    if a.mdp:
        username = input("Nom d'utilisateur : ").strip()
        password = getpass.getpass("Mot de passe (caché) : ")
        r = ig.login(username, password)
        while r["status"] == "2fa":
            code = input(r["message"] + "\nCode : ")
            if not code.strip():
                ig.cancel_login()
                return error({"message": "Connexion annulée."})
            r = ig.login_2fa(code)
    else:
        print("Une fenêtre Instagram s'ouvre : connecte-toi dedans (codes et vérifications compris).")
        print(dim("Elle se fermera toute seule une fois connecté. Ferme-la pour annuler."))
        from . import weblogin                  # charge la fenetre seulement si besoin
        sessionid = weblogin.standalone()
        if not sessionid:
            return error({"message": "Connexion annulée."})
        r = ig.login_sessionid(sessionid)
    if r["status"] != "ok":
        return error(r)
    print(green(f"✓ Connecté en tant que @{r['username']}"))
    return 0


def cmd_deconnexion(ig: Instagram, a) -> int:
    if ig.restore().get("status") != "ok":
        print("Déjà déconnecté.")
        return 0
    ig.logout()
    try:
        LAST_LIST.unlink()
    except OSError:
        pass
    print(green("✓ Déconnecté (session supprimée de ce PC et fermée chez Instagram)."))
    return 0


def cmd_mcp(ig: Instagram, a) -> int:
    from .mcp import serve
    return serve(ig, read_only=a.lecture_seule)


# --------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="chat",
        description="Tes messages privés Instagram dans le terminal.",
        epilog="<conv> = numéro de la dernière « chat liste », @pseudo, nom, ou identifiant.\n"
               "Sans commande (ou double-clic), chat ouvre la fenêtre.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", metavar="<commande>")

    s = sub.add_parser("liste", aliases=["list", "ls"], help="conversations récentes")
    s.add_argument("-n", type=int, default=20, help="nombre de conversations (défaut : 20)")
    s.add_argument("--json", action="store_true", help="sortie JSON")
    s.set_defaults(func=cmd_liste)

    s = sub.add_parser("lire", aliases=["read"], help="derniers messages d'une conversation")
    s.add_argument("conv", help="numéro, @pseudo, nom ou identifiant")
    s.add_argument("-n", type=int, default=10, help="nombre de messages, en partant du plus récent (défaut : 10)")
    s.add_argument("--discret", action="store_true", help="ne pas envoyer le « Vu »")
    s.add_argument("--json", action="store_true", help="sortie JSON")
    s.set_defaults(func=cmd_lire)

    s = sub.add_parser("envoyer", aliases=["send"], help="envoyer un message")
    s.add_argument("conv", help="numéro, @pseudo, nom ou identifiant")
    s.add_argument("message", nargs="+", help='texte du message (entre guillemets), ou "-" pour lire l\'entrée')
    s.set_defaults(func=cmd_envoyer)

    s = sub.add_parser("moi", aliases=["whoami"], help="compte connecté")
    s.set_defaults(func=cmd_moi)

    s = sub.add_parser("connexion", aliases=["login"], help="se connecter")
    s.add_argument("--mdp", action="store_true", help="pseudo + mot de passe dans le terminal")
    s.add_argument("--force", action="store_true", help="se reconnecter même si déjà connecté")
    s.set_defaults(func=cmd_connexion)

    s = sub.add_parser("deconnexion", aliases=["logout"], help="se déconnecter")
    s.set_defaults(func=cmd_deconnexion)

    s = sub.add_parser("mcp", help="serveur MCP pour une IA (Claude Code, Claude Desktop…)")
    s.add_argument("--lecture-seule", action="store_true", help="l'IA peut lire mais pas envoyer")
    s.set_defaults(func=cmd_mcp)
    return p


def main(argv=None) -> int:
    global COLOR
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    COLOR = _enable_ansi()

    parser = build_parser()
    a = parser.parse_args(argv)
    if not a.cmd:
        parser.print_help()
        return 2
    ig = make_client()
    try:
        return a.func(ig, a)
    except KeyboardInterrupt:
        print()
        return 130
    finally:
        ig.save()          # garde les cookies rafraichis par Instagram


if __name__ == "__main__":
    sys.exit(main())
