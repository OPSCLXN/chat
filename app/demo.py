"""Faux compte pour essayer l'interface sans Instagram :  chat.bat --demo"""
import time

_NOW = int(time.time() * 1000)
_MIN = 60_000

_PEOPLE = {
    "1": {"id": "1", "username": "lea.mrt", "name": "Léa Martin", "pic": None},
    "2": {"id": "2", "username": "tom_b", "name": "Tom Bernard", "pic": None},
    "3": {"id": "3", "username": "ines.photo", "name": "Inès", "pic": None},
}


def _msg(i, sender, text, ago, **extra):
    now = _NOW if ago else int(time.time() * 1000)      # ago=0 : message envoye a l'instant
    m = {"id": str(i), "sender": sender, "mine": sender == "me", "ts": now - ago * _MIN,
         "type": "text", "text": text, "image": None, "video": None, "audio": None,
         "link": None, "title": None, "subtitle": None, "note": None, "system": False,
         "big": False, "reply": None, "reactions": []}
    m.update(extra)
    return m


class DemoInstagram:
    demo = True

    def __init__(self, notify):
        self._logged = False
        self.prefs = {"mark_seen": True}
        self._threads = {
            "101": {"users": [_PEOPLE["1"]], "messages": [
                _msg(1, "1", "Salut ! Tu viens ce soir ?", 60 * 26),
                _msg(2, "me", "Oui, vers 20h 👍", 60 * 26 - 3),
                _msg(3, "1", "Trop bien. On se retrouve devant le ciné", 60 * 25),
                _msg(4, "1", None, 40, type="clip", title="Reel de @cinema.paris",
                     subtitle="Les sorties de la semaine 🎬", link="https://www.instagram.com/"),
                _msg(5, "me", "Haha j'ai vu, il a l'air ouf", 35,
                     reply={"sender": "1", "mine": False, "text": "Reel de @cinema.paris"},
                     reactions=[{"emoji": "😂", "sender": "1"}]),
                _msg(6, "1", "Tu prends les places ?\nJe te rembourse demain", 4),
            ]},
            "102": {"users": [_PEOPLE["2"], _PEOPLE["3"]], "title": "Projet chat 🚀", "messages": [
                _msg(10, "2", "J'ai poussé la nouvelle version", 60 * 5),
                _msg(11, "3", "Top, je teste ce soir", 60 * 4),
                _msg(12, "me", "Merci vous deux 🙏", 60 * 3, reactions=[{"emoji": "❤️", "sender": "2"}]),
                _msg(13, "2", None, 60 * 2, type="voice_media", audio=None, note="Message vocal"),
            ]},
            "103": {"users": [_PEOPLE["3"]], "messages": [
                _msg(20, "me", "Tu m'envoies les photos de samedi ?", 60 * 24 * 3),
                _msg(21, "3", "Oui je les trie et je t'envoie ça", 60 * 24 * 3 - 10),
            ]},
        }
        self._seen = {"101": False, "102": True, "103": True}
        self._next = 100

    def restore(self):
        return {"status": "login", "username": ""}

    def login(self, username, password):
        if not username or not password:
            return {"status": "error", "code": "input", "message": "Entre ton nom d'utilisateur et ton mot de passe."}
        return {"status": "2fa", "message": "Mode démo : entre n'importe quel code (ex. 123456)."}

    def login_2fa(self, code):
        self._logged = True
        return {"status": "ok", "username": "demo"}

    def cancel_login(self):
        return {"status": "ok"}

    def submit_code(self, code):
        return {"status": "ok"}

    def logout(self):
        self._logged = False
        return {"status": "ok"}

    def save(self):
        pass

    def _summary(self, tid):
        t = self._threads[tid]
        users = t["users"]
        last = t["messages"][-1]
        group = len(users) > 1
        preview = last["text"] or last["title"] or last["note"] or ""
        if last["mine"]:
            preview = "Toi : " + preview
        return {"id": tid, "title": t.get("title") or users[0]["name"],
                "handle": f"{len(users) + 1} participants" if group else "@" + users[0]["username"],
                "group": group, "users": users, "avatars": [], "preview": preview.replace("\n", " "),
                "ts": last["ts"], "unread": not self._seen[tid] and not last["mine"], "muted": False,
                "seen_by_others": last["ts"] if tid == "103" else 0}

    def inbox(self, cursor=None):
        threads = sorted((self._summary(t) for t in self._threads), key=lambda s: -s["ts"])
        return {"status": "ok", "viewer": {"id": "me", "username": "demo", "name": "Compte démo", "pic": None},
                "threads": threads, "cursor": None, "pending": 2}

    def thread(self, thread_id, cursor=None):
        if thread_id not in self._threads:
            return {"status": "error", "code": "not_found", "message": "Conversation introuvable."}
        self._seen[thread_id] = True
        return {"status": "ok", "thread": self._summary(thread_id),
                "messages": list(self._threads[thread_id]["messages"]), "cursor": None}

    def send(self, thread_id, text):
        self._next += 1
        self._threads[thread_id]["messages"].append(_msg(self._next, "me", text.strip(), 0))
        return {"status": "ok"}

    def get_prefs(self):
        return dict(self.prefs)

    def set_pref(self, name, value):
        self.prefs[name] = bool(value)
        return {"status": "ok", "prefs": dict(self.prefs)}
