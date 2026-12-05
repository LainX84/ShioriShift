"""Rilevamento dell'hardware: GPU (VRAM), RAM di sistema, CPU."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
import os
import platform
import re
import shutil
import subprocess
import sys

from app.i18n import t

log = logging.getLogger(__name__)

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass(slots=True)
class GPUInfo:
    name: str
    vendor: str  # nvidia | amd | intel | apple | other
    vram_mb: int
    cuda_version: str = ""  # versione CUDA supportata dal driver (solo NVIDIA)


@dataclass(slots=True)
class HardwareInfo:
    os_name: str
    cpu_name: str
    cpu_cores: int
    ram_mb: int
    ram_free_mb: int
    gpus: list[GPUInfo] = field(default_factory=list)

    @property
    def best_gpu(self) -> GPUInfo | None:
        return max(self.gpus, key=lambda g: g.vram_mb, default=None)

    @property
    def vram_mb(self) -> int:
        gpu = self.best_gpu
        if gpu is None:
            return 0
        if gpu.vendor == "apple":  # memoria unificata: ~70% utilizzabile dalla GPU
            return int(self.ram_mb * 0.7)
        return gpu.vram_mb

    @property
    def backend(self) -> str:
        gpu = self.best_gpu
        if gpu is None:
            return "cpu"
        return {"nvidia": "cuda", "apple": "metal"}.get(gpu.vendor, "vulkan")

    def summary(self) -> str:
        gpu = self.best_gpu
        g = f"{gpu.name} ({gpu.vram_mb / 1024:.0f} GB)" if gpu else t("nessuna GPU dedicata")
        return f"{g} · RAM {self.ram_mb / 1024:.0f} GB · {self.cpu_cores} core"


def _run(cmd: list[str], timeout: float = 8.0) -> str:
    try:
        out = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, creationflags=_NO_WINDOW, check=False
        )
        return out.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _ram() -> tuple[int, int]:
    try:
        import psutil

        vm = psutil.virtual_memory()
        return vm.total // 2**20, vm.available // 2**20
    except ImportError:
        pass
    if sys.platform == "win32":
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))  # type: ignore[attr-defined]
        return stat.ullTotalPhys // 2**20, stat.ullAvailPhys // 2**20
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            info = {line.split(":")[0]: int(line.split()[1]) for line in fh if ":" in line}
        return info["MemTotal"] // 1024, info.get("MemAvailable", info["MemTotal"]) // 1024
    except (OSError, KeyError, ValueError):
        return 8192, 4096


def _cpu_name() -> str:
    if sys.platform == "win32":
        out = _run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"])
        if out.strip():
            return out.strip().splitlines()[0]
    elif sys.platform == "darwin":
        out = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if out.strip():
            return out.strip()
    else:
        try:
            with open("/proc/cpuinfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return platform.processor() or "CPU"


def _physical_cores() -> int:
    try:
        import psutil

        return psutil.cpu_count(logical=False) or os.cpu_count() or 4
    except ImportError:
        return max(1, (os.cpu_count() or 8) // 2)


def _nvidia_gpus() -> list[GPUInfo]:
    exe = shutil.which("nvidia-smi")
    if not exe and sys.platform == "win32":
        candidate = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvidia-smi.exe")
        exe = candidate if os.path.exists(candidate) else None
    if not exe:
        return []
    out = _run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    header = _run([exe])
    m = re.search(r"CUDA Version:\s*([\d.]+)", header)
    cuda = m.group(1) if m else ""
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) >= 2 and parts[1].isdigit():
            gpus.append(GPUInfo(name=parts[0], vendor="nvidia", vram_mb=int(parts[1]), cuda_version=cuda))
    return gpus


def _windows_gpus() -> list[GPUInfo]:
    # AdapterRAM di WMI è limitato a 4 GB: si legge il valore a 64 bit dal registro.
    script = (
        "$k='HKLM:\\SYSTEM\\CurrentControlSet\\Control\\Class\\{4d36e968-e325-11ce-bfc1-08002be10318}';"
        "Get-ChildItem $k -ErrorAction SilentlyContinue | ForEach-Object {"
        "$p=Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue;"
        "if($p.DriverDesc){$m=$p.'HardwareInformation.qwMemorySize';if(-not $m){$m=$p.'HardwareInformation.MemorySize'};"
        "if($m -is [byte[]]){$m=[BitConverter]::ToUInt32($m,0)};"
        "Write-Output ($p.DriverDesc + '|' + [string]$m)}}"
    )
    out = _run(["powershell", "-NoProfile", "-Command", script], timeout=12)
    gpus: list[GPUInfo] = []
    for line in out.strip().splitlines():
        if "|" not in line:
            continue
        name, mem = line.rsplit("|", 1)
        try:
            vram = int(mem) // 2**20
        except ValueError:
            vram = 0
        low = name.lower()
        vendor = "nvidia" if "nvidia" in low else "amd" if ("amd" in low or "radeon" in low) else "intel" if "intel" in low else "other"
        if "microsoft basic" in low or "remote" in low or vram < 256:
            continue
        gpus.append(GPUInfo(name=name.strip(), vendor=vendor, vram_mb=vram))
    return gpus


def _linux_amd_gpus() -> list[GPUInfo]:
    gpus = []
    base = "/sys/class/drm"
    if not os.path.isdir(base):
        return gpus
    for card in sorted(os.listdir(base)):
        path = os.path.join(base, card, "device", "mem_info_vram_total")
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    vram = int(fh.read().strip()) // 2**20
                gpus.append(GPUInfo(name=f"AMD GPU ({card})", vendor="amd", vram_mb=vram))
            except (OSError, ValueError):
                continue
    return gpus


def detect_hardware() -> HardwareInfo:
    total, free = _ram()
    gpus = _nvidia_gpus()
    if sys.platform == "darwin" and platform.machine() == "arm64":
        gpus = [GPUInfo(name="Apple Silicon", vendor="apple", vram_mb=int(total * 0.7))]
    elif not gpus:
        gpus = _windows_gpus() if sys.platform == "win32" else _linux_amd_gpus()
    info = HardwareInfo(
        os_name=f"{platform.system()} {platform.release()}",
        cpu_name=_cpu_name(),
        cpu_cores=_physical_cores(),
        ram_mb=total,
        ram_free_mb=free,
        gpus=gpus,
    )
    log.info("Hardware rilevato: %s", info.summary())
    return info
