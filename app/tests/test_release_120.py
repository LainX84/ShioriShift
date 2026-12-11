"""Rilascio 1.2.0: versione installata (setup Windows) vs portabile, pacchetto proposto dagli aggiornamenti,
note di rilascio dal CHANGELOG, coerenza di versione e file dell'installer."""

from pathlib import Path
import re
import sys

import pytest

from app import __version__, paths, updates

ROOT = Path(__file__).resolve().parents[2]

ASSETS = [
    {"name": "ShioriShift-v9.0.0-linux-x64.tar.gz", "browser_download_url": "https://x/linux", "size": 1},
    {"name": "ShioriShift-v9.0.0-windows-x64.zip", "browser_download_url": "https://x/zip", "size": 2},
    {"name": "ShioriShift-v9.0.0-windows-x64-setup.exe", "browser_download_url": "https://x/setup", "size": 3},
    {"name": "SHA256SUMS.txt", "browser_download_url": "https://x/sums", "size": 4},
]


def test_pick_asset_installer_or_portable():
    assert updates.pick_asset(ASSETS, "windows-x64").url == "https://x/zip"  # portabile: l'archivio
    assert updates.pick_asset(ASSETS, "windows-x64", installer=True).url == "https://x/setup"
    # release senza setup: anche la copia installata riceve l'archivio
    assert updates.pick_asset(ASSETS[:2], "windows-x64", installer=True).url == "https://x/zip"
    assert updates.pick_asset(ASSETS, "linux-x64", installer=True).url == "https://x/linux"


def test_latest_release_uses_installed_flag(monkeypatch):
    rel = [{"tag_name": "v9.0.0", "assets": ASSETS, "body": "notes"}]
    monkeypatch.setattr(updates, "is_installed", lambda: True)
    assert updates.latest_release(rel, target="windows-x64").asset.name.endswith("-setup.exe")
    monkeypatch.setattr(updates, "is_installed", lambda: False)
    assert updates.latest_release(rel, target="windows-x64").asset.name.endswith(".zip")


def test_installed_copy_keeps_data_in_user_folder(tmp_path: Path, monkeypatch):
    exe_dir = tmp_path / "Programs" / "ShioriShift"
    exe_dir.mkdir(parents=True)
    monkeypatch.delenv("SHIORISHIFT_DATA", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "ShioriShift.exe"))
    monkeypatch.setattr(paths, "user_data_dir", lambda: tmp_path / "LocalAppData" / "ShioriShift")
    monkeypatch.setattr(sys, "platform", "win32")
    assert not paths.is_installed()
    assert paths.data_dir() == exe_dir  # portabile: dati accanto al programma
    (exe_dir / paths.INSTALLED_MARKER).write_text("[ShioriShift]\nversion=1.2.0\n", encoding="utf-8")
    assert paths.is_installed()
    assert paths.data_dir() == tmp_path / "LocalAppData" / "ShioriShift"


def test_from_source_is_never_installed(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert not paths.is_installed()


def test_version_consistent_and_changelog_dated():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert re.search(rf'^version\s*=\s*"{re.escape(__version__)}"', pyproject, re.M)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert len(re.findall(rf"^### {re.escape(__version__)} — \d{{4}}-\d{{2}}-\d{{2}}$", changelog, re.M)) == 2


def test_release_notes_both_languages():
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import release_notes
    finally:
        sys.path.pop(0)
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    notes = release_notes.release_notes(text, __version__)
    assert notes.startswith("## 🇬🇧 English") and "## 🇮🇹 Italiano" in notes
    assert "### 1.1.0" not in notes and "**Fixed**" in notes and "**Corretto**" in notes
    with pytest.raises(SystemExit):
        release_notes.release_notes(text, "99.0.0")


def test_installer_script_matches_paths():
    iss = (ROOT / "installer" / "ShioriShift.iss").read_text(encoding="utf-8")
    assert f'Filename: "{{app}}\\{paths.INSTALLED_MARKER}"' in iss  # il segnale che app/paths.py cerca
    assert "{{EF6EA0A2-0690-4CE1-B3E8-A4D5A9FFE713}" in iss  # AppId stabile: aggiornamenti sopra l'installazione
    assert "windows-x64-setup" in iss and "PrivilegesRequired=lowest" in iss
    workflow = (ROOT / ".github" / "workflows" / "build.yml").read_text(encoding="utf-8")
    assert "installer/ShioriShift.iss" in workflow and "ShioriShift-*-setup.exe" in workflow
    assert "tools/release_notes.py" in workflow and "body_path: release_notes.md" in workflow
