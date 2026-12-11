"""Monitor di sistema, aggiornamenti di modelli e motori, azioni di sistema (nessuna rete, nessun comando reale)."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest
import requests

from app import system_actions
from app.models import monitor, model_updates, runtime
from app.models.hardware import HardwareInfo
from app.models.hub import HubError, HuggingFaceHub, LocalModel, RemoteFile, scan_local_models
from app.models.model_updates import (
    NOT_FROM_HF,
    UNKNOWN,
    UP_TO_DATE,
    UPDATE_AVAILABLE,
    check_model_updates,
    load_registry,
    ollama_model_update,
    update_model,
)


# ------------------------------------------------------------------ helper
class FakeResp:
    def __init__(self, status: int = 200, payload=None, headers=None, content: bytes | None = None) -> None:  # noqa: ANN001
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}
        self.content = content if content is not None else json.dumps(payload).encode()

    def json(self):  # noqa: ANN201
        if self._payload is None:
            raise ValueError("no json")
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    """Risponde per URL (sottostringa); registra le richieste."""

    def __init__(self, routes: dict[str, FakeResp | Exception]) -> None:
        self.routes = routes
        self.calls: list[str] = []

    def get(self, url: str, **kw) -> FakeResp:  # noqa: ANN003
        self.calls.append(url)
        for key, resp in self.routes.items():
            if key in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        raise requests.ConnectionError("rotta non prevista: " + url)


def serve(handler_fn):  # noqa: ANN001, ANN201
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a) -> None:  # noqa: ANN002
            pass

        def do_GET(self) -> None:  # noqa: N802
            handler_fn(self)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ===================================================================== monitor
def test_parse_nvidia_smi():
    text = "NVIDIA GeForce RTX 4060, 37, 5120, 8188, 61, 54.32\nNVIDIA Foo, Bar, [N/A], 1024, 2048, [Not Supported], [N/A]\nrumore\n"
    a, b = monitor.parse_nvidia_smi(text)
    assert (a.name, a.util_percent, a.vram_used_mb, a.vram_total_mb, a.temp_c, a.power_w) == (
        "NVIDIA GeForce RTX 4060", 37.0, 5120.0, 8188.0, 61.0, 54.32)
    assert b.name == "NVIDIA Foo, Bar"  # virgola nel nome
    assert b.util_percent is None and b.temp_c is None and b.power_w is None
    assert monitor.parse_nvidia_smi("") == []


def test_amd_sysfs(tmp_path: Path):
    dev = tmp_path / "card0" / "device"
    (dev / "hwmon" / "hwmon3").mkdir(parents=True)
    (dev / "mem_info_vram_total").write_text(str(8 * 2**30))
    (dev / "mem_info_vram_used").write_text(str(2 * 2**30))
    (dev / "gpu_busy_percent").write_text("42\n")
    (dev / "hwmon" / "hwmon3" / "temp1_input").write_text("65000")
    (dev / "hwmon" / "hwmon3" / "power1_average").write_text("120000000")
    (tmp_path / "card0-DP-1").mkdir()  # connettore: ignorato
    (tmp_path / "card1" / "device").mkdir(parents=True)  # GPU senza dati di VRAM: ignorata
    [g] = monitor.read_amd_sysfs(tmp_path)
    assert (g.util_percent, g.vram_used_mb, g.vram_total_mb, g.temp_c, g.power_w) == (42.0, 2048.0, 8192.0, 65.0, 120.0)
    assert monitor.read_amd_sysfs(tmp_path / "inesistente") == []


def test_pick_cpu_temp():
    ent = lambda label, cur: SimpleNamespace(label=label, current=cur)  # noqa: E731
    sensors = {"nvme": [ent("Composite", 40.0)], "coretemp": [ent("Core 0", 50.0), ent("Package id 0", 58.0)]}
    assert monitor.pick_cpu_temp(sensors) == 58.0
    assert monitor.pick_cpu_temp({"k10temp": [ent("", 44.0), ent("", 47.0)]}) == 47.0
    assert monitor.pick_cpu_temp({"nvme": [ent("Composite", 40.0)]}) is None
    assert monitor.pick_cpu_temp({}) is None and monitor.pick_cpu_temp(None) is None


def test_pick_wmi_temp():
    text = "LibreHardwareMonitor|Core #1|50\nLibreHardwareMonitor|CPU Package|61,5\n"
    assert monitor.pick_wmi_temp(text) == ("LibreHardwareMonitor", 61.5)
    assert monitor.pick_wmi_temp("acpi|TZ0|27.8\nacpi|TZ1|55") == ("acpi", 55.0)  # senza nomi noti: la più alta
    assert monitor.pick_wmi_temp("acpi|TZ0|0\nacpi|TZ1|900") == ("", None)  # valori finti scartati
    assert monitor.pick_wmi_temp("") == ("", None)


def test_windows_temp_probe_remembers_failure():
    calls: list[int] = []

    def runner(cmd, timeout):  # noqa: ANN001, ANN202
        calls.append(1)
        return ""

    probe = monitor._WindowsTempProbe(runner)
    assert probe.value() is None  # avvia la scoperta in background e non blocca
    for _ in range(100):
        if not probe._busy:
            break
        time.sleep(0.02)
    for _ in range(5):
        assert probe.value() is None
    time.sleep(0.1)
    assert len(calls) == 1  # il fallimento è ricordato: niente PowerShell a ogni campione


def test_windows_temp_probe_caches_value(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(monitor, "_WIN_TEMP_INTERVAL", 3600.0)
    calls: list[int] = []

    def runner(cmd, timeout):  # noqa: ANN001, ANN202
        calls.append(1)
        return "LibreHardwareMonitor|CPU Package|57"

    probe = monitor._WindowsTempProbe(runner)
    probe.value()
    for _ in range(100):
        if not probe._busy:
            break
        time.sleep(0.02)
    assert probe.value() == 57.0
    assert probe.value() == 57.0
    assert len(calls) == 1  # entro l'intervallo non si rilancia la query


def test_sample_never_raises_and_has_basics(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(monitor, "_nvidia_smi_exe", lambda: None)
    mon = monitor.SystemMonitor(lambda: os.getpid())
    s1 = mon.sample()
    assert s1.ram_total_mb and s1.ram_total_mb > 0 and 0 < s1.ram_used_mb <= s1.ram_total_mb
    assert s1.cpu_percent is not None and 0 <= s1.cpu_percent <= 100
    assert s1.process is not None and s1.process.pid == os.getpid()
    assert s1.process.cpu_percent is None  # primo campione del processo: nessun intervallo di misura
    assert s1.process.rss_mb and s1.process.rss_mb > 1
    assert s1.timestamp > 0
    time.sleep(0.2)
    s2 = mon.sample()
    assert s2.process is not None and s2.process.cpu_percent is not None and 0 <= s2.process.cpu_percent <= 100


def test_sample_survives_broken_sources(monkeypatch):  # noqa: ANN001
    class Boom:
        def __getattr__(self, name):  # noqa: ANN001, ANN204
            raise RuntimeError("psutil rotto")

    mon = monitor.SystemMonitor(lambda: (_ for _ in ()).throw(RuntimeError("pid")))
    mon._psutil = Boom()
    monkeypatch.setattr(monitor, "_nvidia_smi_exe", lambda: "/no/nvidia-smi")
    monkeypatch.setattr(monitor, "_run", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("run")))
    s = mon.sample()  # nessuna eccezione
    assert s.cpu_percent is None and s.gpus == [] and s.process is None


def test_sample_gpu_and_backoff(monkeypatch):  # noqa: ANN001
    outputs = ["NVIDIA RTX 4060, 10, 1000, 8188, 50, 30"]
    calls: list[list[str]] = []

    def fake_run(cmd, timeout=2.0):  # noqa: ANN001, ANN202
        calls.append(cmd)
        return outputs[0]

    monkeypatch.setattr(monitor, "_run", fake_run)
    monkeypatch.setattr(monitor, "_nvidia_smi_exe", lambda: "nvidia-smi")
    mon = monitor.SystemMonitor()
    [gpu] = [g for g in mon.sample().gpus if g.name.startswith("NVIDIA")]
    assert gpu.vram_total_mb == 8188 and gpu.util_percent == 10
    assert any("--query-gpu=" in c for c in calls[0])
    outputs[0] = ""  # nvidia-smi non risponde più
    for _ in range(6):
        mon.sample()
    assert len(calls) == 1 + 3  # dopo 3 errori sosta (backoff) invece di insistere ogni campione


def test_sample_pid_change_and_dead_process(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(monitor, "_nvidia_smi_exe", lambda: None)
    pids: list[int | None] = [os.getpid()]
    mon = monitor.SystemMonitor(lambda: pids[0])
    assert mon.sample().process is not None
    pids[0] = None  # motore spento
    assert mon.sample().process is None
    pids[0] = 2**22 + 12345  # PID inesistente
    assert mon.sample().process is None


def test_builtin_client_pid_none_when_stopped(tmp_path: Path):
    from app.llm.builtin import BuiltinLlamaClient

    client = BuiltinLlamaClient(str(tmp_path / "m.gguf"))
    assert client.pid is None

    class Proc:
        pid = 4321

        def poll(self):  # noqa: ANN201
            return None

    client._proc = Proc()  # type: ignore[assignment]
    assert client.pid == 4321
    client._proc = None


# ================================================================ azioni finali
def test_end_actions_and_commands():
    assert list(system_actions.END_ACTIONS) == ["none", "close", "shutdown", "sleep"]
    assert system_actions.system_command("shutdown", "win32") == ["shutdown", "/s", "/t", "0"]
    win_sleep = system_actions.system_command("sleep", "win32")
    assert win_sleep and win_sleep[0] == "powershell" and "SetSuspendState" in win_sleep[-1]
    assert system_actions.system_command("shutdown", "linux") == ["systemctl", "poweroff"]
    assert system_actions.system_command("sleep", "linux") == ["systemctl", "suspend"]
    assert system_actions.system_command("sleep", "darwin") == ["pmset", "sleepnow"]
    assert system_actions.system_command("shutdown", "darwin")[0] == "osascript"  # type: ignore[index]
    for action in ("none", "close", "boh"):
        for plat in ("win32", "linux", "darwin"):
            assert system_actions.system_command(action, plat) is None
    assert system_actions.system_command("shutdown") is not None  # piattaforma corrente


def test_perform_uses_injected_runner(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(system_actions.sys, "platform", "linux")
    ran: list[list[str]] = []

    def runner(cmd, **kw):  # noqa: ANN001, ANN003, ANN202
        ran.append(cmd)
        return SimpleNamespace(returncode=0)

    assert system_actions.perform("shutdown", runner) is True
    assert ran == [["systemctl", "poweroff"]]
    ran.clear()
    assert system_actions.perform("none", runner) is False
    assert system_actions.perform("close", runner) is False
    assert system_actions.perform("boh", runner) is False
    assert ran == []  # nessun comando per none/close/sconosciute


def test_perform_fallback_and_failures(monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(system_actions.sys, "platform", "win32")
    ran: list[str] = []

    def powershell_missing(cmd, **kw):  # noqa: ANN001, ANN003, ANN202
        ran.append(cmd[0])
        if cmd[0] == "powershell":
            raise FileNotFoundError
        return SimpleNamespace(returncode=0)

    assert system_actions.perform("sleep", powershell_missing) is True
    assert ran == ["powershell", "rundll32.exe"]

    def always_fail(cmd, **kw):  # noqa: ANN001, ANN003, ANN202
        return SimpleNamespace(returncode=1)

    assert system_actions.perform("sleep", always_fail) is False

    def hangs(cmd, **kw):  # noqa: ANN001, ANN003, ANN202
        raise subprocess.TimeoutExpired(cmd, 30)

    assert system_actions.perform("shutdown", hangs) is True


# ============================================================== registro / hub
def _hub_server(content: dict[str, bytes], seen: list[str] | None = None):  # noqa: ANN202
    def handler(req):  # noqa: ANN001
        name = req.path.split("?")[0].rsplit("/", 1)[-1]
        if seen is not None:
            seen.append(name)
        data = content.get(name)
        if data is None:
            req.send_response(404)
            req.end_headers()
            return
        req.send_response(200)
        req.send_header("Content-Length", str(len(data)))
        req.send_header("X-Repo-Commit", "abc123")
        req.end_headers()
        req.wfile.write(data)

    return serve(handler)


def test_download_writes_registry(tmp_path: Path):
    data = b"gguf-v1" * 100
    srv, port = _hub_server({"m.gguf": data})
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    out = hub.download("org/repo", [RemoteFile("sub/m.gguf", len(data), sha(data))], tmp_path)
    srv.shutdown()
    assert out == tmp_path / "org__repo" / "m.gguf" and out.read_bytes() == data
    reg = load_registry(tmp_path)
    entry = reg["org__repo/m.gguf"]
    assert (entry["repo"], entry["file"], entry["sha256"], entry["size"], entry["revision"]) == (
        "org/repo", "sub/m.gguf", sha(data), len(data), "abc123")
    assert entry["date"].endswith("Z") and entry["mtime_ns"] == out.stat().st_mtime_ns
    assert not list(tmp_path.rglob("*.part"))


def test_corrupt_registry_is_ignored(tmp_path: Path):
    (tmp_path / model_updates.REGISTRY_NAME).write_text("{ non json", encoding="utf-8")
    assert load_registry(tmp_path) == {}
    (tmp_path / model_updates.REGISTRY_NAME).write_text('["x"]', encoding="utf-8")
    assert load_registry(tmp_path) == {}


def test_overwrite_keeps_old_file_until_verified(tmp_path: Path):
    old, new = b"vecchio" * 50, b"nuovo!!" * 60
    folder = tmp_path / "org__repo"
    folder.mkdir()
    target = folder / "m.gguf"
    target.write_bytes(old)
    states: list[bytes] = []

    def handler(req):  # noqa: ANN001
        states.append(target.read_bytes())  # durante il download il vecchio file è intatto
        req.send_response(200)
        req.send_header("Content-Length", str(len(new)))
        req.end_headers()
        req.wfile.write(new)

    srv, port = serve(handler)
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    # senza overwrite non si scarica nulla (stessa dimensione non richiesta: il file c'è già)
    hub.download("org/repo", [RemoteFile("m.gguf", len(old), "")], tmp_path)
    assert states == [] and target.read_bytes() == old
    # impronta sbagliata: il vecchio file resta, nessun .part rimasto
    with pytest.raises(HubError, match="SHA-256"):
        hub.download("org/repo", [RemoteFile("m.gguf", len(new), "0" * 64)], tmp_path, overwrite=True)
    assert target.read_bytes() == old and not list(folder.glob("*.part*"))
    # impronta giusta: sostituzione
    hub.download("org/repo", [RemoteFile("m.gguf", len(new), sha(new))], tmp_path, overwrite=True)
    srv.shutdown()
    assert target.read_bytes() == new and not list(folder.glob("*.part*"))
    assert states == [old, old]
    assert load_registry(tmp_path)["org__repo/m.gguf"]["sha256"] == sha(new)


def test_replace_failure_keeps_verified_part(tmp_path: Path, monkeypatch):  # noqa: ANN001
    data = b"z" * 500
    folder = tmp_path / "org__repo"
    folder.mkdir()
    (folder / "m.gguf").write_bytes(b"old")
    srv, port = _hub_server({"m.gguf": data})
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    real_replace = Path.replace

    def locked(self, target):  # noqa: ANN001, ANN202
        if self.suffix == ".part":
            raise PermissionError("file in uso")
        return real_replace(self, target)

    monkeypatch.setattr(Path, "replace", locked)
    with pytest.raises(HubError, match="in uso"):
        hub.download("org/repo", [RemoteFile("m.gguf", len(data), sha(data))], tmp_path, overwrite=True)
    assert (folder / "m.gguf").read_bytes() == b"old"
    assert (folder / "m.gguf.part").read_bytes() == data  # completo: il tentativo successivo lo riusa
    monkeypatch.setattr(Path, "replace", real_replace)
    hub.download("org/repo", [RemoteFile("m.gguf", len(data), sha(data))], tmp_path, overwrite=True)
    srv.shutdown()
    assert (folder / "m.gguf").read_bytes() == data


# ====================================================== check_model_updates
class FakeHub:
    def __init__(self, repos: dict[str, list[RemoteFile] | Exception]) -> None:
        self.repos = repos
        self.listed: list[str] = []

    def list_gguf(self, repo: str) -> list[RemoteFile]:
        self.listed.append(repo)
        value = self.repos.get(repo, HubError("Repository non trovato: " + repo))
        if isinstance(value, Exception):
            raise value
        return value

    group_variants = staticmethod(HuggingFaceHub.group_variants)


def _local(models_dir: Path, rel: str, data: bytes) -> LocalModel:
    path = models_dir / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return LocalModel(path, path.name, len(data), 1)


def test_check_without_registry_uses_folder_name_and_size(tmp_path: Path):
    """Caso reale: modello scaricato prima del registro, in «unsloth__gemma-…-GGUF»."""
    name = "gemma-4-26B-A4B-it-UD-Q4_K_M.gguf"
    rel = f"unsloth__gemma-4-26B-A4B-it-GGUF/{name}"
    data = b"a" * 1000
    local = _local(tmp_path, rel, data)
    hub = FakeHub({"unsloth/gemma-4-26B-A4B-it-GGUF": [RemoteFile(name, 1000, sha(data)), RemoteFile("altro.gguf", 5)]})
    [res] = check_model_updates(scan_local_models(tmp_path), hub, tmp_path)  # type: ignore[arg-type]
    assert res.repo == "unsloth/gemma-4-26B-A4B-it-GGUF" and res.path == local.path
    assert res.status == UP_TO_DATE and res.remote_size == 1000 and res.local_sha256 == ""
    assert not (tmp_path / model_updates.REGISTRY_NAME).exists()  # un controllo semplice non scrive nulla
    hub.repos["unsloth/gemma-4-26B-A4B-it-GGUF"] = [RemoteFile(name, 1200, sha(b"b" * 1200))]
    [res] = check_model_updates(scan_local_models(tmp_path), hub, tmp_path)  # type: ignore[arg-type]
    assert res.status == UPDATE_AVAILABLE and res.remote_files[0].size == 1200


def test_check_statuses(tmp_path: Path):
    models = [
        _local(tmp_path, "manuale.gguf", b"x" * 10),                      # in radice: non da HF
        _local(tmp_path, "cartella libera/m.gguf", b"x" * 10),            # cartella senza «__»
        _local(tmp_path, "a__missing/m.gguf", b"x" * 10),                 # repo inesistente
        _local(tmp_path, "b__net/m.gguf", b"x" * 10),                     # errore di rete
        _local(tmp_path, "c__renamed/vecchio.gguf", b"x" * 10),           # file non più nel repo
        _local(tmp_path, "d__ok/m1.gguf", b"x" * 10),
        _local(tmp_path, "d__ok/m2.gguf", b"y" * 10),
    ]
    hub = FakeHub({
        "b/net": HubError("timeout"),
        "c/renamed": [RemoteFile("nuovo.gguf", 10)],
        "d/ok": [RemoteFile("m1.gguf", 10), RemoteFile("m2.gguf", 11)],
    })
    res = check_model_updates(models, hub, tmp_path)  # type: ignore[arg-type]
    assert [r.status for r in res] == [NOT_FROM_HF, NOT_FROM_HF, UNKNOWN, UNKNOWN, UNKNOWN, UP_TO_DATE, UPDATE_AVAILABLE]
    assert "timeout" in res[3].message and res[4].message
    assert hub.listed.count("d/ok") == 1  # una richiesta per repository


def test_check_with_registry_and_verify_hash(tmp_path: Path):
    data = b"q" * 4096
    # scaricato con il registro: impronta nota senza rileggere il file
    srv, port = _hub_server({"m.gguf": data})
    HuggingFaceHub(f"http://127.0.0.1:{port}").download("o/r", [RemoteFile("m.gguf", len(data), sha(data))], tmp_path)
    srv.shutdown()
    models = scan_local_models(tmp_path)
    same = FakeHub({"o/r": [RemoteFile("m.gguf", len(data), sha(data))]})
    [res] = check_model_updates(models, same, tmp_path)  # type: ignore[arg-type]
    assert res.status == UP_TO_DATE and res.local_sha256 == sha(data) and res.remote_sha256 == sha(data)
    # stessa dimensione ma impronta remota diversa (file rigenerato)
    other = FakeHub({"o/r": [RemoteFile("m.gguf", len(data), sha(b"altro"))]})
    [res] = check_model_updates(models, other, tmp_path)  # type: ignore[arg-type]
    assert res.status == UPDATE_AVAILABLE
    # il file locale viene modificato: l'impronta del registro non è più valida (mtime/dimensione)
    path = models[0].path
    path.write_bytes(b"w" * 4096)
    os.utime(path, ns=(1, 1))
    [res] = check_model_updates(scan_local_models(tmp_path), same, tmp_path)  # type: ignore[arg-type]
    assert res.local_sha256 == "" and res.status == UP_TO_DATE  # senza impronta locale: solo dimensione
    [res] = check_model_updates(scan_local_models(tmp_path), same, tmp_path, verify_hash=True)  # type: ignore[arg-type]
    assert res.status == UPDATE_AVAILABLE and res.local_sha256 == sha(b"w" * 4096)
    assert load_registry(tmp_path)["o__r/m.gguf"]["sha256"] == sha(b"w" * 4096)  # salvata per i prossimi controlli


def test_verify_hash_for_model_without_registry(tmp_path: Path):
    data = b"k" * 3000
    _local(tmp_path, "o__r/m.gguf", data)
    hub = FakeHub({"o/r": [RemoteFile("m.gguf", len(data), sha(data))]})
    [res] = check_model_updates(scan_local_models(tmp_path), hub, tmp_path, verify_hash=True)  # type: ignore[arg-type]
    assert res.status == UP_TO_DATE and res.local_sha256 == sha(data)
    assert load_registry(tmp_path)["o__r/m.gguf"]["repo"] == "o/r"
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(HubError):
        check_model_updates(scan_local_models(tmp_path), hub, tmp_path, cancel=cancel)  # type: ignore[arg-type]


def test_check_split_model(tmp_path: Path):
    for i in (1, 2):
        (tmp_path / "o__r").mkdir(exist_ok=True)
        (tmp_path / "o__r" / f"big-0000{i}-of-00002.gguf").write_bytes(b"s" * 100)
    remote = [RemoteFile(f"big-0000{i}-of-00002.gguf", 100) for i in (1, 2)]
    models = scan_local_models(tmp_path)
    assert len(models) == 1 and models[0].parts == 2
    [res] = check_model_updates(models, FakeHub({"o/r": remote}), tmp_path)  # type: ignore[arg-type]
    assert res.status == UP_TO_DATE and res.remote_size == 200 and len(res.remote_files) == 2
    remote[1] = RemoteFile("big-00002-of-00002.gguf", 150)
    [res] = check_model_updates(models, FakeHub({"o/r": remote}), tmp_path)  # type: ignore[arg-type]
    assert res.status == UPDATE_AVAILABLE


def test_update_model_replaces_in_same_folder(tmp_path: Path):
    old, new = b"o" * 700, b"n" * 800
    name = "m.gguf"
    local = _local(tmp_path, f"x__y/{name}", old)
    srv, port = _hub_server({name: new})
    hub = HuggingFaceHub(f"http://127.0.0.1:{port}")
    fake = FakeHub({"x/y": [RemoteFile(name, len(new), sha(new))]})
    [upd] = check_model_updates([local], fake, tmp_path)  # type: ignore[arg-type]
    assert upd.status == UPDATE_AVAILABLE
    messages: list[str] = []
    out = update_model(upd, hub, tmp_path, progress=lambda d, t, m: messages.append(m))
    srv.shutdown()
    assert out == local.path and out.read_bytes() == new
    assert load_registry(tmp_path)["x__y/m.gguf"]["sha256"] == sha(new)
    [again] = check_model_updates(scan_local_models(tmp_path), fake, tmp_path)  # type: ignore[arg-type]
    assert again.status == UP_TO_DATE and again.local_sha256 == sha(new)
    with pytest.raises(HubError):
        update_model(model_updates.ModelUpdate(Path("m.gguf"), "", NOT_FROM_HF), hub, tmp_path)


def test_update_model_checks_disk_space(tmp_path: Path, monkeypatch):  # noqa: ANN001
    local = _local(tmp_path, "x__y/m.gguf", b"o" * 10)
    upd = model_updates.ModelUpdate(local.path, "x/y", UPDATE_AVAILABLE, remote_size=2**40,
                                    remote_files=[RemoteFile("m.gguf", 2**40)])
    with pytest.raises(HubError, match="Spazio"):
        update_model(upd, HuggingFaceHub("http://127.0.0.1:9"), tmp_path)
    assert local.path.read_bytes() == b"o" * 10


# ======================================================================= Ollama
def test_ollama_ref():
    ref = model_updates._ollama_ref
    assert ref("llama3") == ("library", "llama3", "latest")
    assert ref("qwen2.5:7b") == ("library", "qwen2.5", "7b")
    assert ref("user/model:tag") == ("user", "model", "tag")
    assert ref("hf.co/org/repo:Q4") is None
    assert ref("") is None


def _ollama_routes(local_digest: str, remote_digest: str, status: int = 200) -> dict:
    manifest = {"layers": [{"size": 1000}, {"size": 24}], "config": {"size": 6}}
    return {
        "/api/tags": FakeResp(200, {"models": [{"name": "llama3:latest", "digest": local_digest, "size": 1030}]}),
        "registry.ollama.ai": FakeResp(status, manifest, {"Docker-Content-Digest": "sha256:" + remote_digest}),
    }


def test_ollama_model_update():
    s = FakeSession(_ollama_routes("a" * 64, "a" * 64))
    r = ollama_model_update("http://localhost:11434/v1", "llama3", s)  # type: ignore[arg-type]
    assert r.status == UP_TO_DATE and r.remote_size == 1030
    assert s.calls[0] == "http://localhost:11434/api/tags" and s.calls[1].endswith("/v2/library/llama3/manifests/latest")
    r = ollama_model_update("http://localhost:11434", "llama3:latest", FakeSession(_ollama_routes("a" * 64, "b" * 64)))  # type: ignore[arg-type]
    assert r.status == UPDATE_AVAILABLE and r.local_sha256 == "a" * 64 and r.remote_sha256 == "b" * 64 and "ollama pull" in r.message
    r = ollama_model_update("http://localhost:11434", "llama3", FakeSession(_ollama_routes("a" * 64, "b" * 64, 404)))  # type: ignore[arg-type]
    assert r.status == NOT_FROM_HF
    r = ollama_model_update("http://localhost:11434", "hf.co/o/r", FakeSession({}))  # type: ignore[arg-type]
    assert r.status == NOT_FROM_HF
    r = ollama_model_update("http://localhost:11434", "llama3", FakeSession({"/api/tags": requests.ConnectionError("giù")}))  # type: ignore[arg-type]
    assert r.status == UNKNOWN and "giù" in r.message
    r = ollama_model_update("http://localhost:11434", "mistral", FakeSession(_ollama_routes("a" * 64, "a" * 64)))  # type: ignore[arg-type]
    assert r.status == UNKNOWN  # non installato in Ollama


# ============================================================ aggiornamenti motore
def test_update_due():
    assert runtime.update_due(0) and runtime.update_due(-1)
    assert not runtime.update_due(1000, now=1000 + 3600)
    assert runtime.update_due(1000, now=1000 + 24 * 3600)
    assert runtime.update_due(5000, now=1000)  # orologio tornato indietro


def _hw() -> HardwareInfo:
    return HardwareInfo("Test", "CPU", 4, 32768, 16000, [])


def _asset(tag: str, backend: str = "cuda") -> runtime.RuntimeAsset:
    return runtime.RuntimeAsset(tag, "x.zip", "http://x", 1, [], backend)


def test_check_runtime_update(tmp_path: Path, monkeypatch):  # noqa: ANN001
    monkeypatch.setattr(runtime, "runtime_dir", lambda: tmp_path)
    monkeypatch.setattr(runtime.shutil, "which", lambda name: None)
    # non installato: nessuna rete
    monkeypatch.setattr(runtime, "choose_asset", lambda *a, **k: (_ for _ in ()).throw(AssertionError("rete")))
    r = runtime.check_runtime_update(_hw())
    assert (r.kind, r.installed, r.available) == ("llama.cpp", "", False)
    # installato da fuori (nessun VERSION): versione sconosciuta
    (tmp_path / "llama.cpp" / "b1").mkdir(parents=True)
    (tmp_path / "llama.cpp" / "b1" / runtime.EXE).write_text("x")
    r = runtime.check_runtime_update(_hw())
    assert r.installed == "" and r.available is False and r.message
    # installato con VERSION
    (tmp_path / "llama.cpp" / "VERSION").write_text("b6000 (cuda)", encoding="utf-8")
    asked: list[str] = []

    def choose(hw, prefer="auto"):  # noqa: ANN001, ANN202
        asked.append(prefer)
        return _asset("b7100")

    monkeypatch.setattr(runtime, "choose_asset", choose)
    r = runtime.check_runtime_update(_hw())
    assert asked == ["cuda"]  # stesso backend di quello installato
    assert (r.installed, r.latest, r.available) == ("b6000 (cuda)", "b7100 (cuda)", True)
    monkeypatch.setattr(runtime, "choose_asset", lambda hw, prefer="auto": _asset("b6000"))
    assert runtime.check_runtime_update(_hw()).available is False
    monkeypatch.setattr(runtime, "choose_asset", lambda hw, prefer="auto": _asset("b5900"))
    assert runtime.check_runtime_update(_hw()).available is False  # mai «aggiornare» a una build più vecchia


def test_choose_asset_rate_limit_and_user_agent(monkeypatch):  # noqa: ANN001
    seen: dict = {}

    def fake_get(url, **kw):  # noqa: ANN001, ANN003, ANN202
        seen.update(kw)
        return FakeResp(403, {})

    monkeypatch.setattr(runtime.requests, "get", fake_get)
    with pytest.raises(runtime.RuntimeInstallError, match="Limite"):
        runtime.choose_asset(_hw())
    assert seen["headers"]["User-Agent"].startswith("ShioriShift/")


def test_check_ollama_update():
    latest = FakeResp(200, {"tag_name": "v0.12.5"})
    s = FakeSession({"/api/version": FakeResp(200, {"version": "0.12.3"}), "api.github.com": latest})
    r = runtime.check_ollama_update("http://localhost:11434/v1", s)  # type: ignore[arg-type]
    assert (r.kind, r.installed, r.latest, r.available) == ("ollama", "0.12.3", "0.12.5", True)
    assert "github.com/ollama/ollama" in r.url
    s = FakeSession({"/api/version": FakeResp(200, {"version": "0.12.5"}), "api.github.com": latest})
    assert runtime.check_ollama_update("http://localhost:11434", s).available is False  # type: ignore[arg-type]
    # Ollama spento: nessuna richiesta a GitHub
    s = FakeSession({"/api/version": requests.ConnectionError("no")})
    r = runtime.check_ollama_update("http://localhost:11434", s)  # type: ignore[arg-type]
    assert r.installed == "" and r.available is False and len(s.calls) == 1
    # limite di richieste di GitHub
    s = FakeSession({"/api/version": FakeResp(200, {"version": "0.1.0"}), "api.github.com": FakeResp(429, {})})
    with pytest.raises(runtime.RuntimeInstallError):
        runtime.check_ollama_update("http://localhost:11434", s)  # type: ignore[arg-type]


def test_ollama_version_helper():
    from app.llm.remote import ollama_version

    s = FakeSession({"/api/version": FakeResp(200, {"version": " 0.9.0 "})})
    assert ollama_version("http://h:1/v1", s) == "0.9.0"  # type: ignore[arg-type]
    assert s.calls == ["http://h:1/api/version"]
    assert ollama_version("http://h:1", FakeSession({"/api/version": FakeResp(500, {})})) == ""  # type: ignore[arg-type]
    assert ollama_version("http://h:1", FakeSession({})) == ""  # type: ignore[arg-type]


# Albero ridotto del data.json di LibreHardwareMonitor 0.9.x su un Ryzen (dicembre 2026): CPU AMD sotto «/amdcpu/»,
# sensori della scheda madre e della GPU che non vanno scelti.
_LHM_TREE = {
    "id": 0, "Text": "Sensor", "Children": [{"id": 1, "Text": "PC", "ImageURL": "images_icon/computer.png", "Children": [
        {"id": 2, "Text": "Motherboard", "ImageURL": "images_icon/mainboard.png", "Children": [
            {"id": 3, "Text": "Temperatures", "ImageURL": "images_icon/temperature.png", "Children": [
                {"id": 4, "Text": "CPU", "Type": "Temperature", "SensorId": "/lpc/nct6799d/0/temperature/22",
                 "Value": "69,0 °C", "Children": []}]}]},
        {"id": 5, "Text": "AMD Ryzen 9", "ImageURL": "images_icon/cpu.png", "HardwareId": "/amdcpu/0", "Children": [
            {"id": 6, "Text": "Temperatures", "ImageURL": "images_icon/temperature.png", "Children": [
                {"id": 7, "Text": "Core (Tctl/Tdie)", "Type": "Temperature", "SensorId": "/amdcpu/0/temperature/2",
                 "Value": "79,8 °C", "Children": []},
                {"id": 8, "Text": "Package", "Type": "Temperature", "SensorId": "/amdcpu/0/temperature/3",
                 "Value": "67,6 °C", "Children": []}]}]},
        {"id": 9, "Text": "GeForce", "ImageURL": "images_icon/nvidia.png", "Children": [
            {"id": 10, "Text": "GPU Hot Spot", "Type": "Temperature", "SensorId": "/gpu-nvidia/0/temperature/2",
             "Value": "77,1 °C", "Children": []}]}]}],
}


def _serve(body: bytes, content_type: str):
    import http.server
    import threading

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: ANN002
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.mark.parametrize("bom", [b"", b"\xef\xbb\xbf"])
def test_lhm_http_with_bom_charset_and_system_proxy(monkeypatch, bom: bytes):
    import json

    body = bom + json.dumps(_LHM_TREE, ensure_ascii=False).encode("utf-8")
    server = _serve(body, "application/json; charset=utf-8")
    # un proxy di sistema irraggiungibile non deve intercettare la richiesta locale
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("NO_PROXY", "")
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/data.json"
        assert monitor._read_lhm_http(url) == 79.8
    finally:
        server.shutdown()


def test_lhm_http_failure_is_logged_once(caplog):
    import logging

    monitor._lhm_last_note[0] = ""
    with caplog.at_level(logging.INFO, logger="app.models.monitor"):
        assert monitor._read_lhm_http("http://127.0.0.1:9/data.json", timeout=0.3) is None
        assert monitor._read_lhm_http("http://127.0.0.1:9/data.json", timeout=0.3) is None
    notes = [r for r in caplog.records if "LibreHardwareMonitor" in r.getMessage()]
    assert len(notes) == 1


def test_probe_retries_web_server_often_but_powershell_rarely(monkeypatch):
    monkeypatch.setattr(monitor, "_WIN_TEMP_HTTP_RETRY", 0.05)
    calls: list[int] = []
    http: list[int] = []
    found = {"v": None}
    probe = monitor._WindowsTempProbe(lambda cmd, timeout: calls.append(1) or "",
                                      http_reader=lambda: http.append(1) or found["v"])

    def cycle() -> float | None:
        time.sleep(0.08)  # oltre _WIN_TEMP_HTTP_RETRY: il prossimo value() avvia un nuovo giro
        probe.value()
        for _ in range(300):
            if not probe._busy:
                break
            time.sleep(0.01)
        return probe._value

    for _ in range(3):
        assert cycle() is None
    assert len(http) == 3 and len(calls) == 1  # server web a ogni giro, PowerShell una volta sola nei 5 minuti
    found["v"] = 66.0  # LibreHardwareMonitor avviato dopo ShioriShift: trovato al giro successivo
    assert cycle() == 66.0 and probe.source == "lhm-web"
