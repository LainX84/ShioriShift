"""Azioni di sistema a fine traduzione: spegnimento e sospensione del computer.

Qui si costruiscono ed eseguono solo i comandi del sistema operativo. «Chiudi ShioriShift» (``close``)
e «Nessuna» (``none``) non hanno comando: la chiusura dell'app spetta alla GUI. Prima di chiamare
``perform`` la GUI deve aver salvato tutto (memoria di traduzione, sessione, EPUB) e fermato il motore
integrato, e dovrebbe concedere all'utente qualche secondo per annullare.

Limiti noti:
* Windows, sospensione: ``rundll32 powrprof.dll,SetSuspendState`` NON è affidabile (non riceve i
  parametri e, con l'ibernazione attiva, iberna invece di sospendere). Si usa
  ``System.Windows.Forms.Application.SetSuspendState(Suspend, ...)`` via PowerShell, che chiede la vera
  sospensione; ``rundll32`` resta solo come ripiego. Con «Modern Standby» (S0) il PC entra in quello stato
  e un'app può risvegliarlo; se la sospensione è disattivata dai criteri di alimentazione il comando fallisce.
* Windows, spegnimento: senza ``/f``, un'applicazione con dati non salvati può bloccare lo spegnimento.
* Linux: serve systemd (``systemctl``); da utente normale funziona nelle sessioni grafiche locali
  (polkit), non via SSH senza sessione attiva.
* macOS: lo spegnimento passa da «System Events» e al primo uso il sistema chiede il consenso
  all'automazione; la sospensione usa ``pmset sleepnow``.
"""

from __future__ import annotations

from collections.abc import Callable
import logging
import subprocess
import sys

log = logging.getLogger(__name__)

#: azione -> etichetta (italiano; la GUI la passa a ``t()``)
END_ACTIONS: dict[str, str] = {
    "none": "Nessuna",
    "close": "Chiudi ShioriShift",
    "shutdown": "Spegni il computer",
    "sleep": "Sospendi il computer",
}

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

_WIN_SLEEP_PS = (
    "Add-Type -AssemblyName System.Windows.Forms; "
    "[void][System.Windows.Forms.Application]::SetSuspendState("
    "[System.Windows.Forms.PowerState]::Suspend, $false, $false)"
)


def _os_kind(platform: str | None) -> str:
    name = (platform or sys.platform).lower()
    if name.startswith("win"):
        return "windows"
    if name == "darwin" or name.startswith("mac"):
        return "macos"
    return "linux"


def _candidates(action: str, platform: str | None = None) -> list[list[str]]:
    """Comandi da provare in ordine (il primo che riesce basta). Lista vuota se l'azione non ha comando."""
    if action not in ("shutdown", "sleep"):
        return []
    kind = _os_kind(platform)
    if kind == "windows":
        if action == "shutdown":
            return [["shutdown", "/s", "/t", "0"]]
        return [
            ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", _WIN_SLEEP_PS],
            ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
        ]
    if kind == "macos":
        if action == "shutdown":
            return [
                ["osascript", "-e", 'tell application "System Events" to shut down'],
                ["osascript", "-e", 'tell application "loginwindow" to «event aevtrsdn»'],
            ]
        return [["pmset", "sleepnow"], ["osascript", "-e", 'tell application "System Events" to sleep']]
    return [["systemctl", "poweroff" if action == "shutdown" else "suspend"]]


def system_command(action: str, platform: str | None = None) -> list[str] | None:
    """Comando principale per ``action`` (``shutdown`` | ``sleep``) sul sistema indicato (default: quello in
    uso; accetta i valori di ``sys.platform``). ``None`` per ``none``, ``close`` e azioni sconosciute."""
    cands = _candidates(action, platform)
    return cands[0] if cands else None


def perform(action: str, runner: Callable[..., object] = subprocess.run) -> bool:
    """Esegue l'azione di sistema. True se un comando è stato accettato dal sistema; False se l'azione non
    ha comando (``none``/``close``/sconosciuta) o tutti i comandi falliscono. Mai eccezioni.

    ``runner`` ha la firma di ``subprocess.run`` (serve ai test: nei test non si esegue mai davvero).
    Se un comando non termina entro 30 s si considera comunque inviato (sospensione/spegnimento in corso)."""
    for cmd in _candidates(action):
        try:
            done = runner(cmd, capture_output=True, text=True, timeout=30, check=False, creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired:
            log.warning("Comando di sistema senza risposta entro 30 s (ritenuto inviato): %s", cmd[0])
            return True
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            log.warning("Comando %s non eseguibile: %s", cmd[0], exc)
            continue
        if getattr(done, "returncode", 0) == 0:
            log.info("Azione finale «%s» eseguita (%s)", action, cmd[0])
            return True
        log.warning("Comando %s terminato con codice %s", cmd[0], getattr(done, "returncode", "?"))
    return False
