"""Point d'entree unique (utilise par chat.exe).

  chat.exe                      ouvre la fenetre
  chat.exe --demo               fenetre avec un faux compte
  chat.exe <commande> ...       ligne de commande (chat.exe -h)
  chat.exe mcp                  serveur MCP pour une IA
"""
import os
import subprocess
import sys

GUI_ARGS = {"--demo", "--debug", "fenetre"}
INTERNAL = "--interne"


def _frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _launch_gui_detached(args) -> int:
    """chat.exe est une appli console (pour la ligne de commande et MCP).
    Pour la fenetre, on relance chat.exe sans console et on rend la main
    tout de suite : pas de fenetre noire qui reste ouverte."""
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")   # nouvelle instance independante
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, *args, INTERNAL], env=env, creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] in GUI_ARGS or args[0] == INTERNAL:
        if _frozen() and INTERNAL not in args:
            return _launch_gui_detached(args)
        from . import gui
        gui.main()
        return 0
    from .cli import main as cli_main
    return cli_main(args)
