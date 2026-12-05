"""ShioriShift - avvio / launcher.

Doppio clic su questo file per aprire il programma. Al primo avvio crea l'ambiente
virtuale (cartella ``venv``) e installa le dipendenze in automatico.
Double-click this file to start the program. On first run it creates the virtual
environment (``venv`` folder) and installs the dependencies automatically.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parent
VENV = ROOT / "venv"
WIN = sys.platform == "win32"
VENV_PY = VENV / ("Scripts/python.exe" if WIN else "bin/python")
VENV_PYW = VENV / ("Scripts/pythonw.exe" if WIN else "bin/python")
NO_WINDOW = 0x08000000 if WIN else 0
MIN_PY = (3, 11, 4)


def deps_available() -> bool:
    try:
        import lxml  # noqa: F401
        import PySide6  # noqa: F401
        import requests  # noqa: F401
    except ImportError:
        return False
    return True


def in_venv() -> bool:
    try:
        return Path(sys.prefix).resolve() == VENV.resolve()
    except OSError:
        return False


def start_app() -> None:
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    from app.main import run

    sys.exit(run())


def relaunch_in_venv() -> None:
    exe = VENV_PYW if VENV_PYW.exists() else VENV_PY
    subprocess.Popen([str(exe), str(Path(__file__).resolve()), *sys.argv[1:]], cwd=str(ROOT))
    sys.exit(0)


def message(title: str, text: str) -> None:
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror(title, text)
        root.destroy()
    except Exception:  # noqa: BLE001
        print(f"{title}: {text}", file=sys.stderr)


def first_setup() -> None:
    """Crea il venv e installa i requisiti mostrando l'avanzamento in una piccola finestra."""
    import tkinter
    from tkinter import scrolledtext

    win = tkinter.Tk()
    win.title("ShioriShift – setup")
    win.geometry("640x380")
    win.configure(bg="#0e1014")
    tkinter.Label(
        win,
        text="Prima configurazione: installazione dei componenti (qualche minuto)…\n"
        "First-time setup: installing components (a few minutes)…",
        bg="#0e1014", fg="#e8eaf0", font=("Segoe UI", 10, "bold"), justify="left",
    ).pack(anchor="w", padx=14, pady=(14, 6))
    log = scrolledtext.ScrolledText(win, bg="#171a21", fg="#9aa3b5", font=("Consolas", 9), relief="flat")
    log.pack(fill="both", expand=True, padx=14, pady=(0, 14))
    result: dict[str, object] = {}

    def write(line: str) -> None:
        win.after(0, lambda: (log.insert("end", line), log.see("end")))

    def run(cmd: list[str]) -> None:
        write("$ " + " ".join(cmd) + "\n")
        proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                creationflags=NO_WINDOW)
        assert proc.stdout is not None
        for line in proc.stdout:
            write(line)
        if proc.wait() != 0:
            raise RuntimeError(" ".join(cmd))

    def worker() -> None:
        try:
            base = sys.executable
            if WIN and base.lower().endswith("pythonw.exe"):
                base = base[:-5] + ".exe"  # python.exe per i comandi di installazione
            if not VENV_PY.exists():
                run([base, "-m", "venv", str(VENV)])
            run([str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check", "--upgrade", "pip"])
            run([str(VENV_PY), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(ROOT / "requirements.txt")])
            result["ok"] = True
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)
        win.after(0, win.destroy)

    threading.Thread(target=worker, daemon=True).start()
    win.mainloop()
    if result.get("ok"):
        relaunch_in_venv()
    message(
        "ShioriShift",
        "Installazione non riuscita / Setup failed.\n\n"
        f"{result.get('error', 'interrotta / cancelled')}\n\n"
        "Controlla la connessione a Internet e riprova. / Check your Internet connection and retry.",
    )
    sys.exit(1)


def main() -> None:
    if sys.version_info < MIN_PY:
        message("ShioriShift", "Serve Python 3.11.4 o superiore.\nPython 3.11.4 or newer is required.\n\nhttps://www.python.org/downloads/")
        sys.exit(1)
    if deps_available():
        start_app()
    if not in_venv() and VENV_PY.exists():
        # il venv esiste: verifica che abbia le dipendenze, altrimenti completa l'installazione
        check = subprocess.run([str(VENV_PY), "-c", "import PySide6, lxml, requests"], creationflags=NO_WINDOW,
                               capture_output=True)
        if check.returncode == 0:
            relaunch_in_venv()
    first_setup()


if __name__ == "__main__":
    main()
