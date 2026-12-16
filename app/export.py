"""Version texte des conversations et des messages, pour la ligne de commande
(--json) et le serveur MCP : ce qu'une IA qui pilote chat.exe peut voir.

Aucune adresse de photo, vidéo, vocal, GIF, photo de profil ou publication
partagée n'en sort. L'IA sait qu'il y a une image ([photo], [vidéo]...),
mais ne peut pas la récupérer. La fenêtre, elle, affiche tout.
"""
from datetime import datetime

MEDIA_NOTE = ("Les photos, vidéos, GIF et messages vocaux apparaissent sous forme d'étiquette "
              "([photo], [vidéo], [GIF], [message vocal]) : leur contenu n'est pas accessible.")


def iso(ms: int):
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000).astimezone().isoformat(timespec="seconds")


def thread_public(t: dict) -> dict:
    return {
        "id": t["id"],
        "nom": t["title"],
        "groupe": t["group"],
        "participants": ["@" + u["username"] for u in t["users"] if u["username"]],
        "non_lu": t["unread"],
        "dernier_message": t["preview"],
        "date": iso(t["ts"]),
    }


def names(thread: dict) -> dict:
    return {u["id"]: "@" + u["username"] for u in thread["users"] if u["username"]}


def media_label(m: dict):
    """Étiquette de la pièce jointe d'un message, ou None."""
    if m.get("audio") or m.get("type") == "voice_media":
        return "[message vocal]"
    if m.get("title"):
        return None                     # partage : décrit par son titre
    if m.get("video"):
        return "[vidéo]"
    if m.get("image"):
        return "[GIF]" if m.get("type") == "animated_media" else "[photo]"
    return None


def message_text(m: dict) -> str:
    """Texte d'un message, sans aucune adresse de média."""
    parts = []
    if m.get("text"):
        parts.append(m["text"])
    if m.get("title"):
        kind = "aperçu du lien" if m.get("type") == "link" else "partage"
        share = f"[{kind} : {m['title']}"
        if m.get("subtitle"):
            share += f" — {m['subtitle'][:200]}"
        parts.append(share + "]")
    elif m.get("subtitle"):
        parts.append(f"[{m['subtitle']}]")
    elif m.get("type") == "link" and m.get("link") and not m.get("text"):
        parts.append(m["link"])         # lien envoyé à la main (pas une image)
    label = media_label(m)
    if label and not (label == "[message vocal]" and m.get("note") == "Message vocal"):
        parts.append(label)
    if m.get("note"):
        parts.append(f"[{m['note']}]")
    return "\n".join(parts)


def message_public(m: dict, users: dict) -> dict:
    out = {
        "id": m["id"],
        "de": "moi" if m["mine"] else users.get(m["sender"], m["sender"]),
        "date": iso(m["ts"]),
        "texte": message_text(m),
    }
    if m.get("system"):
        out["evenement"] = True
    if m.get("reply"):
        out["en_reponse_a"] = m["reply"]["text"]
    if m.get("reactions"):
        out["reactions"] = [r["emoji"] for r in m["reactions"]]
    return out
