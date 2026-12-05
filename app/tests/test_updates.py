"""Verifica aggiornamenti: confronto versioni, scelta della release e del pacchetto. Nessuna rete."""

from __future__ import annotations

import pytest
import requests

from app.updates import (
    UpdateError,
    check_due,
    check_for_updates,
    is_newer,
    latest_release,
    parse_version,
    platform_target,
)


def _release(tag: str, prerelease: bool = False, draft: bool = False, assets: list[str] | None = None) -> dict:
    return {
        "tag_name": tag,
        "name": f"ShioriShift {tag}",
        "body": "## Novità\n- qualcosa",
        "html_url": f"https://github.com/LainX84/ShioriShift/releases/tag/{tag}",
        "published_at": "2026-12-01T10:00:00Z",
        "prerelease": prerelease,
        "draft": draft,
        "assets": [{"name": n, "browser_download_url": f"https://example.invalid/{n}", "size": 123} for n in assets or []],
    }


ASSETS = [
    "ShioriShift-v1.1.0-windows-x64.zip",
    "ShioriShift-v1.1.0-linux-x64.tar.gz",
    "ShioriShift-v1.1.0-macos-intel.zip",
    "ShioriShift-v1.1.0-macos-apple-silicon.zip",
    "SHA256SUMS.txt",
]


class FakeResponse:
    def __init__(self, data, status: int = 200) -> None:  # noqa: ANN001
        self._data = data
        self.status_code = status

    def json(self):  # noqa: ANN201
        if isinstance(self._data, Exception):
            raise self._data
        return self._data


class FakeSession:
    def __init__(self, response: FakeResponse | Exception) -> None:
        self.response = response
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, params=None, headers=None, timeout=None):  # noqa: ANN001, ANN201
        self.calls.append((url, headers or {}))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def test_parse_and_compare_versions():
    assert str(parse_version("v1.2")) == "1.2.0"
    assert str(parse_version("1.3.0-Beta.2")) == "1.3.0-beta.2"
    assert parse_version("latest") is None
    assert is_newer("v1.0.1", "1.0.0")
    assert is_newer("1.10.0", "1.9.9")  # confronto numerico, non alfabetico
    assert not is_newer("v1.0.0", "1.0.0")
    assert not is_newer("1.1.0-beta.1", "1.1.0")  # l'anteprima viene prima della stabile
    assert is_newer("1.1.0", "1.1.0-rc.1")
    assert is_newer("1.1.0-beta.2", "1.1.0-beta.1")
    assert is_newer("1.1.0-beta", "1.1.0-alpha.3")
    assert not is_newer("pippo", "1.0.0")


def test_latest_release_skips_drafts_and_prereleases():
    releases = [
        _release("v1.0.0"),
        _release("v1.2.0-beta.1", prerelease=True),
        _release("v2.0.0", draft=True),
        _release("v1.1.0", assets=ASSETS),
        _release("nightly"),
    ]
    info = latest_release(releases, target="windows-x64")
    assert info is not None and info.version == "1.1.0" and not info.prerelease
    assert info.asset is not None and info.asset.name == "ShioriShift-v1.1.0-windows-x64.zip"
    beta = latest_release(releases, include_prerelease=True)
    assert beta is not None and beta.version == "1.2.0-beta.1" and beta.prerelease
    assert latest_release([]) is None


@pytest.mark.parametrize(
    ("system", "machine", "target"),
    [
        ("win32", "AMD64", "windows-x64"),
        ("linux", "x86_64", "linux-x64"),
        ("darwin", "arm64", "macos-apple-silicon"),
        ("darwin", "x86_64", "macos-intel"),
    ],
)
def test_platform_asset(system, machine, target):  # noqa: ANN001
    assert platform_target(system, machine) == target
    info = latest_release([_release("v1.1.0", assets=ASSETS)], target=target)
    assert info is not None and info.asset is not None and target in info.asset.name
    assert not info.asset.name.endswith(".txt")


def test_check_for_updates_ok():
    session = FakeSession(FakeResponse([_release("v1.1.0", assets=ASSETS), _release("v1.0.0")]))
    result = check_for_updates(current="1.0.0", session=session)
    assert result.update_available and result.latest is not None and result.latest.tag == "v1.1.0"
    url, headers = session.calls[0]
    assert url.endswith("/repos/LainX84/ShioriShift/releases")
    assert headers["User-Agent"].startswith("ShioriShift/")
    same = check_for_updates(current="1.1.0", session=FakeSession(FakeResponse([_release("v1.1.0")])))
    assert not same.update_available


def test_check_for_updates_no_releases():
    for response in (FakeResponse([]), FakeResponse({"message": "Not Found"}, status=404)):
        result = check_for_updates(current="1.0.0", session=FakeSession(response))
        assert result.latest is None and not result.update_available


@pytest.mark.parametrize(
    "response",
    [
        requests.ConnectionError("offline"),
        FakeResponse({"message": "API rate limit exceeded"}, status=403),
        FakeResponse(None, status=500),
        FakeResponse(ValueError("no json")),
        FakeResponse({"unexpected": "object"}),
    ],
)
def test_check_for_updates_errors(response):  # noqa: ANN001
    with pytest.raises(UpdateError):
        check_for_updates(current="1.0.0", session=FakeSession(response))


def test_check_due():
    day = 24 * 3600
    assert check_due(0, now=1000)
    assert not check_due(10_000, now=10_000 + day - 1)
    assert check_due(10_000, now=10_000 + day)
    assert check_due(10_000, now=5_000)  # orologio tornato indietro


def test_settings_roundtrip(tmp_path):  # noqa: ANN001
    from app.settings import SettingsManager

    mgr = SettingsManager(tmp_path / "config" / "settings.json")
    s = mgr.load()
    assert s.check_updates and not s.include_prereleases and s.skipped_version == ""
    s.skipped_version = "1.1.0"
    s.last_update_check = 1234.5
    mgr.save(s)
    again = mgr.load()
    assert again.skipped_version == "1.1.0" and again.last_update_check == 1234.5
