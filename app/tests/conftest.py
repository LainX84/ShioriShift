"""Impostazioni comuni dei test."""

import pytest


@pytest.fixture(autouse=True)
def _no_system_epubcheck(monkeypatch, request):
    """Un epubcheck installato sul computer non deve rallentare né cambiare i test: si usa solo quello finto
    dei test che lo chiedono (marcatore ``real_epubcheck_lookup``)."""
    if request.node.get_closest_marker("real_epubcheck_lookup"):
        return
    from app.engine import epubcheck

    real = epubcheck.find_epubcheck

    def only_custom(custom: str = ""):
        return real(custom) if custom else None

    monkeypatch.setattr(epubcheck, "find_epubcheck", only_custom)


def pytest_configure(config):
    config.addinivalue_line("markers", "real_epubcheck_lookup: usa la ricerca vera di epubcheck (PATH, EPUBCHECK…)")
