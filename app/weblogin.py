"""Connexion par la vraie page d'Instagram (comme Beeper).

On ouvre https://www.instagram.com/accounts/login/ dans une fenetre a part.
L'utilisateur s'y connecte normalement (2FA et verifications comprises) ; des
que le cookie "sessionid" apparait, on le recupere et on ferme la fenetre.
"""
import threading
import time

import webview

WEB_LOGIN_URL = "https://www.instagram.com/accounts/login/"
TIMEOUT = 15 * 60


def open_window():
    """Cree la fenetre de connexion (la boucle pywebview doit tourner)."""
    closed = threading.Event()
    win = webview.create_window("Connexion à Instagram", WEB_LOGIN_URL, width=500, height=780,
                                min_size=(380, 560), background_color="#ffffff")
    win.events.closed += closed.set
    return win, closed


def wait_for_sessionid(win, closed: threading.Event, timeout: float = TIMEOUT):
    """Attend la connexion. Renvoie le sessionid, ou None si la fenetre a ete
    fermee / le delai depasse. Ferme la fenetre dans tous les cas."""
    sessionid = None
    deadline = time.time() + timeout
    try:
        while not sessionid and not closed.is_set() and time.time() < deadline:
            closed.wait(1.0)
            if closed.is_set():
                break
            try:
                jars = win.get_cookies() or []
            except Exception:
                continue
            for jar in jars:
                morsel = jar.get("sessionid")
                if morsel and morsel.value and morsel.value[:1].isdigit():
                    sessionid = morsel.value
    finally:
        if not closed.is_set():
            try:
                win.destroy()
            except Exception:
                pass
    return sessionid


def standalone():
    """Pour la ligne de commande : ouvre seulement la fenetre de connexion
    et rend la main une fois connecte. Renvoie le sessionid ou None."""
    result = {}
    win, closed = open_window()

    def worker():
        result["sessionid"] = wait_for_sessionid(win, closed)

    webview.start(worker, private_mode=True)
    return result.get("sessionid")
