"""Monitor di sistema: CPU, RAM, GPU e processo llama-server, per la pagina «Monitor».

``SystemMonitor.sample()`` non solleva mai eccezioni e non blocca a lungo (ogni comando esterno ha un
timeout di ~2 s; le query lente di Windows girano in un thread di sfondo e il campione usa l'ultimo
valore noto). Va comunque chiamato da un thread secondario (``run_task``/timer + thread), non dal thread
della GUI. Fonti:

* CPU/RAM/processo: psutil;
* GPU NVIDIA: ``nvidia-smi --query-gpu`` (tutti i sistemi);
* GPU AMD: sysfs/hwmon (solo Linux);
* temperatura CPU: ``psutil.sensors_temperatures()`` (Linux); su Windows, in ordine: server web di
  LibreHardwareMonitor (``http://127.0.0.1:8085/data.json``, se attivato), WMI di LibreHardwareMonitor /
  OpenHardwareMonitor, contatore «Thermal Zone Information» (leggibile senza diritti di amministratore,
  ma su molti desktop assente o fisso) e infine ``MSAcpi_ThermalZoneTemperature`` (richiede l'amministratore);
  su macOS non disponibile. Se nessuna fonte risponde si riprova ogni 5 minuti (es. LibreHardwareMonitor
  avviato dopo ShioriShift); il server web di LibreHardwareMonitor, che costa poco, viene riprovato ogni 15 s.

Dove un dato non c'è il campo vale ``None``: la GUI deve mostrare «n/d».
"""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
_CMD_TIMEOUT = 2.0  # secondi per ogni comando esterno
_WIN_TEMP_INTERVAL = 10.0  # aggiornamento della temperatura CPU su Windows (PowerShell è lento)
_WIN_TEMP_RETRY = 300.0  # nessuna fonte di temperatura su Windows: nuova ricerca WMI (PowerShell, lenta) ogni 5 minuti
_WIN_TEMP_HTTP_RETRY = 15.0  # ...ma il server web di LibreHardwareMonitor (richiesta locale, veloce) ogni 15 s
_LHM_URL = "http://127.0.0.1:8085/data.json"  # server web di LibreHardwareMonitor (Opzioni → Remote Web Server)
_NVSMI_BACKOFF = 30.0  # dopo ripetuti errori di nvidia-smi si riprova solo ogni 30 s


@dataclass(slots=True)
class GpuSample:
    name: str
    util_percent: float | None = None
    vram_used_mb: float | None = None
    vram_total_mb: float | None = None
    temp_c: float | None = None
    power_w: float | None = None


@dataclass(slots=True)
class ProcessSample:
    """Processo del motore (llama-server). ``cpu_percent`` è rispetto a tutta la CPU (0-100, come il
    Task Manager); è ``None`` al primo campione di un nuovo processo (serve un intervallo di misura)."""

    pid: int
    cpu_percent: float | None
    rss_mb: float | None


@dataclass(slots=True)
class SystemSample:
    cpu_percent: float | None = None
    cpu_temp_c: float | None = None
    cpu_temp_source: str = ""  # da dove arriva la temperatura CPU (es. «LibreHardwareMonitor», «thermalzone»)
    ram_used_mb: float | None = None  # totale - disponibile (come «In uso» del Task Manager)
    ram_total_mb: float | None = None
    gpus: list[GpuSample] = field(default_factory=list)
    process: ProcessSample | None = None
    timestamp: float = 0.0


# --------------------------------------------------------------- esecuzione
def _run(cmd: list[str], timeout: float = _CMD_TIMEOUT) -> str:
    """Stdout del comando; stringa vuota se manca, fallisce o supera il timeout. Niente finestre su Windows."""
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW, check=False,
            encoding="utf-8", errors="replace",
        )
        return out.stdout or "" if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, ValueError):
        return ""


def _num(text: str) -> float | None:
    """«45», «45.2», «[N/A]», «[Not Supported]» → float | None."""
    try:
        return float(text.strip())
    except ValueError:
        return None


# ------------------------------------------------------------------- NVIDIA
_NVSMI_FIELDS = "name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw"


def parse_nvidia_smi(text: str) -> list[GpuSample]:
    """Righe CSV di ``nvidia-smi --query-gpu=<_NVSMI_FIELDS> --format=csv,noheader,nounits``."""
    gpus: list[GpuSample] = []
    for line in text.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            continue
        # il nome può contenere virgole: i 5 valori numerici sono sempre gli ultimi
        name = ", ".join(parts[:-5]).strip() or "NVIDIA GPU"
        util, used, total, temp, power = (_num(p) for p in parts[-5:])
        gpus.append(GpuSample(name, util, used, total, temp, power))
    return gpus


def _nvidia_smi_exe() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        exe = candidate if os.path.exists(candidate) else None
    return exe


# ---------------------------------------------------------------------- AMD
def read_amd_sysfs(drm_root: Path = Path("/sys/class/drm")) -> list[GpuSample]:
    """GPU AMD da sysfs (amdgpu): utilizzo, VRAM, temperatura, potenza. Vuoto se non Linux/AMD."""
    gpus: list[GpuSample] = []
    try:
        cards = sorted(p for p in drm_root.iterdir() if re.fullmatch(r"card\d+", p.name))
    except OSError:
        return gpus

    def read(path: Path) -> float | None:
        try:
            return _num(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    for card in cards:
        dev = card / "device"
        total = read(dev / "mem_info_vram_total")
        if total is None:
            continue
        used = read(dev / "mem_info_vram_used")
        util = read(dev / "gpu_busy_percent")
        temp = power = None
        try:
            hwmons = sorted((dev / "hwmon").iterdir())
        except OSError:
            hwmons = []
        for hw in hwmons:
            raw = read(hw / "temp1_input")
            if raw is not None and temp is None:
                temp = raw / 1000.0
            watts = read(hw / "power1_average")
            if watts is None:
                watts = read(hw / "power1_input")
            if watts is not None and power is None:
                power = watts / 1_000_000.0
        gpus.append(GpuSample(f"AMD GPU ({card.name})", util, used / 2**20 if used is not None else None,
                              total / 2**20, temp, power))
    return gpus


# ------------------------------------------------------------- temperatura CPU
_CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "cpu-thermal", "acpitz")


def pick_cpu_temp(sensors: dict[str, list[Any]] | None) -> float | None:
    """Temperatura da ``psutil.sensors_temperatures()``: sensore CPU noto, voce «package/Tctl/Tdie» o la più alta."""
    if not sensors:
        return None
    for name in _CPU_SENSORS:
        entries = [e for e in sensors.get(name, []) if getattr(e, "current", None) is not None]
        if not entries:
            continue
        for e in entries:
            label = (getattr(e, "label", "") or "").lower()
            if any(k in label for k in ("package", "tctl", "tdie", "cpu")):
                return float(e.current)
        return float(max(e.current for e in entries))
    return None


# Query WMI (PowerShell): una riga «sorgente|nome|valore» per sensore. Lo script prova le fonti in ordine
# e si ferma alla prima che risponde; con ``$only`` si interroga la sola fonte già scoperta.
_WIN_TEMP_SCRIPT = r"""
$ErrorActionPreference='SilentlyContinue'
$only='{only}'
foreach($ns in @('LibreHardwareMonitor','OpenHardwareMonitor')){{
  if($only -ne '' -and $only -ne $ns){{continue}}
  $r=Get-CimInstance -Namespace "root/$ns" -ClassName Sensor | Where-Object {{$_.SensorType -eq 'Temperature' -and $_.Identifier -match '/(intel|amd)cpu/'}}
  if($r){{$r | ForEach-Object {{Write-Output ($ns + '|' + $_.Name + '|' + $_.Value)}}; exit}}
}}
if($only -eq '' -or $only -eq 'thermalzone'){{
  $r=Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation
  if($r){{
    $r | ForEach-Object {{
      $k=[double]$_.HighPrecisionTemperature/10
      if($k -le 0){{$k=[double]$_.Temperature}}
      Write-Output ('thermalzone|' + $_.Name + '|' + ($k-273.15).ToString([Globalization.CultureInfo]::InvariantCulture))
    }}
    if($only -ne ''){{exit}}
  }}
}}
if($only -eq '' -or $only -eq 'acpi'){{
  $r=Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature
  if($r){{$r | ForEach-Object {{Write-Output ('acpi|' + $_.InstanceName + '|' + ([double]$_.CurrentTemperature/10-273.15).ToString([Globalization.CultureInfo]::InvariantCulture))}}}}
}}
"""


def pick_wmi_temp(text: str) -> tuple[str, float | None]:
    """Righe «sorgente|nome|valore» → (sorgente, °C). Valori fuori da 1-125 °C (sensori finti) scartati."""
    source = ""
    rows: list[tuple[str, float]] = []
    for line in text.strip().splitlines():
        parts = line.strip().split("|")
        if len(parts) < 3:
            continue
        try:
            value = float(parts[2].replace(",", "."))
        except ValueError:
            continue
        if 1.0 <= value <= 125.0:
            source = source or parts[0]
            if parts[0] == source:  # una sola fonte: la prima valida (l'ordine dello script è la priorità)
                rows.append((parts[1], value))
    if not rows:
        return "", None
    for name, value in rows:
        if re.search(r"package|tctl|tdie|average|total", name, re.IGNORECASE):
            return source, value
    return source, max(v for _, v in rows)


def _lhm_value(text: str) -> float | None:
    """«45,0 °C» / «45.0 °C» → 45.0."""
    m = re.search(r"-?\d+(?:[.,]\d+)?", text or "")
    return float(m.group(0).replace(",", ".")) if m else None


def pick_lhm_json(data: Any) -> float | None:
    """Temperatura CPU dall'albero ``data.json`` del server web di LibreHardwareMonitor.

    Si cercano i sensori di temperatura sotto un nodo CPU (``SensorId`` «/intelcpu/…» o «/amdcpu/…», oppure
    icona ``cpu.png`` nelle versioni che non hanno ``SensorId``); preferita la voce «Package/Tctl/Tdie»."""
    rows: list[tuple[str, float]] = []

    def walk(node: Any, in_cpu: bool, in_temps: bool) -> None:
        if not isinstance(node, dict):
            return
        text = str(node.get("Text") or "")
        sensor_id = str(node.get("SensorId") or "")
        image = str(node.get("ImageURL") or "").lower()
        cpu = in_cpu or "cpu.png" in image or bool(re.search(r"/(intel|amd)cpu/", sensor_id))
        temps = in_temps or text.lower() in ("temperatures", "temperature", "temperature (°c)")
        children = node.get("Children") or []
        if not children:
            is_temp = str(node.get("Type") or "").lower() == "temperature" or "/temperature/" in sensor_id or temps
            value = _lhm_value(str(node.get("Value") or ""))
            if cpu and is_temp and value is not None and 1.0 <= value <= 125.0:
                rows.append((text, value))
            return
        for child in children:
            walk(child, cpu, temps)

    walk(data, False, False)
    if not rows:
        return None
    for name, value in rows:
        if re.search(r"package|tctl|tdie|average|total", name, re.IGNORECASE):
            return value
    return max(v for _, v in rows)


def _read_lhm_http(url: str = _LHM_URL, timeout: float = 1.0) -> float | None:
    """Temperatura dal server web di LibreHardwareMonitor; None se spento, non attivato o senza sensori CPU.

    * niente proxy: ``requests`` userebbe anche il proxy di sistema di Windows, che per 127.0.0.1 può non
      essere escluso;
    * il corpo si decodifica con ``utf-8-sig``: con un BOM in testa ``resp.json()`` fallirebbe senza dirlo."""
    import json

    try:
        import requests

        with requests.Session() as session:
            session.trust_env = False  # variabili HTTP(S)_PROXY e proxy di sistema ignorati
            resp = session.get(url, timeout=timeout)
        if resp.status_code != 200:
            _lhm_note(f"risposta HTTP {resp.status_code}")
            return None
        value = pick_lhm_json(json.loads(resp.content.decode("utf-8-sig", errors="replace")))
        _lhm_note("" if value is not None else "nessun sensore di temperatura della CPU nella risposta")
        return value
    except Exception as exc:  # noqa: BLE001 - server non attivo, JSON diverso...
        _lhm_note(f"{type(exc).__name__}: {str(exc)[:160]}")
        return None


_lhm_last_note: list[str] = [""]  # ultimo esito registrato: nel log solo i cambiamenti, non ogni 15 s


def _lhm_note(reason: str) -> None:
    """Scrive nel log perché il server web di LibreHardwareMonitor non dà la temperatura (una volta per motivo)."""
    if reason == _lhm_last_note[0]:
        return
    _lhm_last_note[0] = reason
    if reason:
        log.info("Temperatura CPU: server web di LibreHardwareMonitor (%s) non utilizzabile: %s", _LHM_URL, reason)
    else:
        log.info("Temperatura CPU: letta dal server web di LibreHardwareMonitor")


class _WindowsTempProbe:
    """Temperatura CPU su Windows in un thread di sfondo: ``value()`` non blocca mai.

    Alla prima richiesta cerca una fonte (server web di LibreHardwareMonitor, poi le query WMI); con una fonte
    valida si aggiorna ogni 10 s. Se nessuna risponde il fallimento viene ricordato e si riprova solo ogni
    5 minuti (niente PowerShell a ogni campione), così una fonte avviata più tardi viene comunque trovata."""

    def __init__(self, runner: Callable[[list[str], float], str] | None = None,
                 http_reader: Callable[[], float | None] | None = None) -> None:
        self._run = runner or _run
        self._http = http_reader or _read_lhm_http
        self._source: str | None = None  # None = da scoprire; "" = nessuna fonte (si riprova dopo _WIN_TEMP_RETRY)
        self._value: float | None = None
        self._last = 0.0
        self._last_wmi = float("-inf")  # ultima ricerca con PowerShell (lenta): al massimo ogni _WIN_TEMP_RETRY
        self._busy = False
        self._lock = threading.Lock()

    @property
    def source(self) -> str:
        return self._source or ""

    def value(self) -> float | None:
        with self._lock:
            elapsed = time.monotonic() - self._last
            if self._source is None:
                due = True
            elif self._source == "":
                due = elapsed >= min(_WIN_TEMP_RETRY, _WIN_TEMP_HTTP_RETRY)
            else:
                due = elapsed >= _WIN_TEMP_INTERVAL
            due = due and not self._busy
            if due:
                self._busy = True
        if due:
            threading.Thread(target=self._refresh, name="cpu-temp-probe", daemon=True).start()
        return self._value

    def _refresh(self) -> None:
        try:
            source, value = "", None
            if self._source in (None, "", "lhm-web"):
                value = self._http()
                source = "lhm-web" if value is not None else ""
            # senza fonte il server web si riprova spesso, PowerShell solo ogni _WIN_TEMP_RETRY
            wmi_due = self._source not in ("", "lhm-web") or time.monotonic() - self._last_wmi >= _WIN_TEMP_RETRY
            if value is None and wmi_due:
                only = "" if self._source in (None, "", "lhm-web") else self._source
                self._last_wmi = time.monotonic()
                out = self._run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                 _WIN_TEMP_SCRIPT.format(only=only)], 8.0)
                source, value = pick_wmi_temp(out)
            with self._lock:
                if value is None:
                    self._source = ""  # nessuna fonte (o quella trovata non risponde più): nuova ricerca più tardi
                    self._value = None
                else:
                    self._source, self._value = source, value
        except Exception:  # noqa: BLE001
            log.debug("Temperatura CPU (WMI) non disponibile", exc_info=True)
            with self._lock:
                self._source = ""
                self._value = None
        finally:
            with self._lock:
                self._last = time.monotonic()
                self._busy = False


# ------------------------------------------------------------------ monitor
class SystemMonitor:
    """Campiona lo stato del sistema. ``pid_provider`` ritorna il PID di llama-server (o None)."""

    def __init__(self, pid_provider: Callable[[], int | None] | None = None) -> None:
        self._pid_provider = pid_provider
        self._lock = threading.Lock()
        self._last = SystemSample(timestamp=time.time())
        self._psutil: Any = None
        self._cores = os.cpu_count() or 1
        self._proc: Any = None
        self._proc_pid: int | None = None
        self._nvsmi: str | None = None
        self._nvsmi_checked = False
        self._nvsmi_fails = 0
        self._nvsmi_retry_at = 0.0
        self._win_temp = _WindowsTempProbe() if sys.platform == "win32" else None
        # False = temperatura CPU disattivata dall'utente: nessuna ricerca (niente PowerShell né richieste locali)
        self.cpu_temp_enabled = True
        try:
            import psutil

            self._psutil = psutil
            self._cores = psutil.cpu_count(logical=True) or self._cores
            psutil.cpu_percent(None)  # la prima chiamata restituisce sempre 0: serve solo a inizializzare
        except Exception:  # noqa: BLE001
            log.debug("psutil non disponibile", exc_info=True)

    def sample(self) -> SystemSample:
        """Campione corrente. Mai eccezioni; se un altro thread sta già campionando ritorna l'ultimo valore."""
        if not self._lock.acquire(timeout=0.5):
            return self._last
        try:
            sample = SystemSample(timestamp=time.time())
            for fill in (self._fill_cpu_ram, self._fill_gpus, self._fill_process):
                try:
                    fill(sample)
                except Exception:  # noqa: BLE001 - il monitor non deve mai far cadere la GUI
                    log.debug("Campionamento parziale non riuscito: %s", fill.__name__, exc_info=True)
            self._last = sample
            return sample
        finally:
            self._lock.release()

    # ------------------------------------------------------------ sorgenti
    def _fill_cpu_ram(self, s: SystemSample) -> None:
        ps = self._psutil
        if ps is None:
            return
        s.cpu_percent = float(ps.cpu_percent(None))
        vm = ps.virtual_memory()
        s.ram_total_mb = vm.total / 2**20
        s.ram_used_mb = (vm.total - vm.available) / 2**20
        s.cpu_temp_c = self._cpu_temp() if self.cpu_temp_enabled else None
        if s.cpu_temp_c is not None:
            s.cpu_temp_source = self._win_temp.source if self._win_temp is not None else "sensors"

    def _cpu_temp(self) -> float | None:
        if self._win_temp is not None:
            return self._win_temp.value()
        reader = getattr(self._psutil, "sensors_temperatures", None)  # assente su macOS e Windows
        if reader is None:
            return None
        try:
            return pick_cpu_temp(reader())
        except Exception:  # noqa: BLE001
            return None

    def _fill_gpus(self, s: SystemSample) -> None:
        s.gpus = [*self._nvidia(), *read_amd_sysfs()] if sys.platform.startswith("linux") else self._nvidia()

    def _nvidia(self) -> list[GpuSample]:
        if not self._nvsmi_checked:
            self._nvsmi = _nvidia_smi_exe()
            self._nvsmi_checked = True
        if not self._nvsmi or time.monotonic() < self._nvsmi_retry_at:
            return []
        out = _run([self._nvsmi, f"--query-gpu={_NVSMI_FIELDS}", "--format=csv,noheader,nounits"])
        gpus = parse_nvidia_smi(out)
        if gpus:
            self._nvsmi_fails = 0
            return gpus
        self._nvsmi_fails += 1
        if self._nvsmi_fails >= 3:  # driver assente/bloccato: non rallentare ogni campione
            self._nvsmi_retry_at = time.monotonic() + _NVSMI_BACKOFF
        return []

    def _fill_process(self, s: SystemSample) -> None:
        ps = self._psutil
        pid = self._pid_provider() if self._pid_provider else None
        if ps is None or not pid:
            self._proc, self._proc_pid = None, None
            return
        first = False
        if self._proc is None or self._proc_pid != pid:
            self._proc, self._proc_pid, first = ps.Process(pid), pid, True
            self._proc.cpu_percent(None)  # inizializza il contatore
        try:
            cpu = None if first else min(100.0, float(self._proc.cpu_percent(None)) / self._cores)
            rss = self._proc.memory_info().rss / 2**20
        except (ps.NoSuchProcess, ps.AccessDenied):
            self._proc, self._proc_pid = None, None
            return
        s.process = ProcessSample(pid, cpu, rss)
