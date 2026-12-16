"""Fenetre de chat (pywebview). Lancee par : chat.exe, chat.bat, ou python -m app"""
import json
import logging
import os
import sys
import time
import webbrowser

from . import store

# pythonw n'a pas de console : evite les plantages sur print().
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

store.setup_logging()

import webview  # noqa: E402  (apres la configuration des logs)

from . import weblogin  # noqa: E402
from .server import UiServer  # noqa: E402

log = logging.getLogger("chat")


class Api:
    """Methodes appelables depuis l'interface : window.pywebview.api.<nom>(...).
    Les attributs prives (_x) ne sont pas exposes au JavaScript."""

    def __init__(self, backend_factory):
        self._window = None
        self._web_window = None
        self._ig = backend_factory(self._notify)

    def _notify(self, event: str, data: dict):
        if self._window:
            self._window.evaluate_js(f"window.chatEvent({json.dumps(event)}, {json.dumps(data)})")

    def init(self):
        return self._ig.restore()

    def login(self, username, password):
        return self._ig.login(username, password)

    def login_2fa(self, code):
        return self._ig.login_2fa(code)

    def login_web(self):
        """Ouvre la vraie page de connexion d'Instagram dans une fenetre a part
        (comme Beeper). Des que l'utilisateur est connecte, on recupere le
        cookie de session et on ferme la fenetre. La 2FA et les verifications
        se font directement sur la page d'Instagram."""
        if getattr(self._ig, "demo", False):
            time.sleep(1)
            return self._ig.login_2fa("demo")
        if self._web_window:
            return {"status": "error", "code": "busy", "message": "La fenêtre de connexion est déjà ouverte."}

        win, closed = weblogin.open_window()
        self._web_window = win
        try:
            sessionid = weblogin.wait_for_sessionid(win, closed)
        finally:
            self._web_window = None
        if not sessionid:
            return {"status": "error", "code": "cancelled", "message": ""}
        return self._ig.login_sessionid(sessionid)

    def submit_code(self, code):
        return self._ig.submit_code(code)

    def cancel_login(self):
        return self._ig.cancel_login()

    def logout(self):
        return self._ig.logout()

    def inbox(self, cursor=None):
        return self._ig.inbox(cursor)

    def thread(self, thread_id, cursor=None):
        return self._ig.thread(thread_id, cursor)

    def send(self, thread_id, text):
        return self._ig.send(thread_id, text)

    def get_prefs(self):
        return self._ig.get_prefs()

    def set_pref(self, name, value):
        return self._ig.set_pref(name, value)

    def open_url(self, url):
        if isinstance(url, str) and url.startswith(("https://", "http://")):
            webbrowser.open(url)
        return {"status": "ok"}


def main():
    demo = "--demo" in sys.argv
    if demo:
        from .demo import DemoInstagram as backend
    else:
        from .instagram import Instagram as backend

    server = UiServer()
    api = Api(backend)
    window = webview.create_window(
        "chat (démo)" if demo else "chat",
        server.url,
        js_api=api,
        width=1120,
        height=740,
        min_size=(760, 520),
        background_color="#0f1115",
        text_select=True,
    )
    api._window = window
    window.events.closing += lambda: api._ig.save()
    log.info("demarrage (demo=%s)", demo)
    webview.start(debug="--debug" in sys.argv, private_mode=True)
    server.shutdown()


if __name__ == "__main__":
    main()
