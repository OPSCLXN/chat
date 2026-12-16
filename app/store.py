"""Stockage local dans %APPDATA%\\chat.

- session.bin : session Instagram (cookies / jetons), chiffree avec DPAPI :
  seul ton compte Windows sur ce PC peut la dechiffrer.
- device.json : identite de l'appareil simule (ids, modele). On la garde
  apres une deconnexion pour qu'Instagram reconnaisse le meme "telephone"
  et ne demande pas de verification a chaque connexion.
- prefs.json  : preferences de l'interface.

Le mot de passe n'est jamais ecrit nulle part.
"""
import ctypes
import json
import logging
import os
from ctypes import wintypes
from pathlib import Path

APP_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "chat"
SESSION_FILE = APP_DIR / "session.bin"
DEVICE_FILE = APP_DIR / "device.json"
PREFS_FILE = APP_DIR / "prefs.json"
LOG_FILE = APP_DIR / "chat.log"

DEFAULT_PREFS = {"mark_seen": True}

# Cles de la session qui decrivent l'appareil (pas des secrets).
DEVICE_KEYS = (
    "uuids", "device_settings", "user_agent", "country", "country_code",
    "locale", "timezone_offset", "timezone_name",
)


def ensure_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)


def setup_logging() -> None:
    """Journal dans %APPDATA%\\chat\\chat.log (rien dans la console)."""
    from logging.handlers import RotatingFileHandler
    ensure_dir()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=2, encoding="utf-8")],
        force=True,
    )
    for noisy in ("instagrapi", "private_request", "public_request", "urllib3", "pywebview"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# --------------------------------------------------------------------------
# DPAPI (CryptProtectData / CryptUnprotectData)
# --------------------------------------------------------------------------

class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


_crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_crypt32.CryptProtectData.argtypes = [
    ctypes.POINTER(_Blob), wintypes.LPCWSTR, ctypes.POINTER(_Blob),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
_crypt32.CryptProtectData.restype = wintypes.BOOL
_crypt32.CryptUnprotectData.argtypes = [
    ctypes.POINTER(_Blob), ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(_Blob),
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
_crypt32.CryptUnprotectData.restype = wintypes.BOOL
_kernel32.LocalFree.argtypes = [ctypes.c_void_p]
_kernel32.LocalFree.restype = ctypes.c_void_p

_CRYPTPROTECT_UI_FORBIDDEN = 0x1


def _dpapi(data: bytes, protect: bool) -> bytes:
    buf = ctypes.create_string_buffer(data, len(data))
    blob_in = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _Blob()
    if protect:
        ok = _crypt32.CryptProtectData(ctypes.byref(blob_in), "chat", None, None, None,
                                       _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    else:
        ok = _crypt32.CryptUnprotectData(ctypes.byref(blob_in), None, None, None, None,
                                         _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _write_atomic(path: Path, data: bytes) -> None:
    ensure_dir()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


# --------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------

def save_session(username: str, settings: dict) -> None:
    payload = json.dumps({"username": username, "settings": settings}).encode("utf-8")
    _write_atomic(SESSION_FILE, _dpapi(payload, protect=True))
    save_device(settings, username)


def load_session():
    """Renvoie {"username", "settings"} ou None."""
    try:
        raw = SESSION_FILE.read_bytes()
        return json.loads(_dpapi(raw, protect=False).decode("utf-8"))
    except FileNotFoundError:
        return None
    except Exception:
        # Fichier corrompu ou cree par un autre compte Windows : on l'ignore.
        return None


def clear_session() -> None:
    try:
        SESSION_FILE.unlink()
    except FileNotFoundError:
        pass


# --------------------------------------------------------------------------
# Appareil et derniere identite utilisee
# --------------------------------------------------------------------------

def save_device(settings: dict, username: str = None) -> None:
    device = load_device()
    device.update({k: settings[k] for k in DEVICE_KEYS if k in settings})
    if username:
        device["last_username"] = username
    _write_atomic(DEVICE_FILE, json.dumps(device, indent=1).encode("utf-8"))


def load_device() -> dict:
    try:
        return json.loads(DEVICE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


# --------------------------------------------------------------------------
# Preferences
# --------------------------------------------------------------------------

def load_prefs() -> dict:
    prefs = dict(DEFAULT_PREFS)
    try:
        prefs.update(json.loads(PREFS_FILE.read_text(encoding="utf-8")))
    except Exception:
        pass
    return prefs


def save_prefs(prefs: dict) -> None:
    _write_atomic(PREFS_FILE, json.dumps(prefs, indent=1).encode("utf-8"))
