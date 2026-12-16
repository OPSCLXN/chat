"""Construit chat.exe (un seul fichier) a la racine du projet.

    .venv\\Scripts\\python.exe packaging\\build.py
"""
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
BUILD = ROOT / "build"

def main() -> int:
    if not (PKG / "chat.ico").exists():
        subprocess.check_call([sys.executable, str(PKG / "make_icon.py")])
    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
        "--onefile", "--console", "--name", "chat",
        "--icon", str(PKG / "chat.ico"),
        "--add-data", f"{ROOT / 'app' / 'ui'};app/ui",
        "--exclude-module", "tkinter",
        "--distpath", str(BUILD / "dist"),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
        str(ROOT / "run.py"),
    ]
    subprocess.check_call(cmd, cwd=ROOT)
    exe = BUILD / "dist" / "chat.exe"
    shutil.copy2(exe, ROOT / "chat.exe")
    print(f"OK : {ROOT / 'chat.exe'}  ({exe.stat().st_size / 1e6:.1f} Mo)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
