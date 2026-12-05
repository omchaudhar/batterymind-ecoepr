"""MVP acceptance criterion 5: nothing leaves the machine.

> Demonstrable with the network off.

The PRD treats this as a requirement rather than an optimisation, because an
interviewee said plainly he would not give a startup his customer list and
pricing data however good the dashboard looked. A claim like that is worth
nothing unless it is enforced, so these tests block the socket layer outright
and run the real work through it.
"""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

from ecoepr.web import app as web


class NetworkUsed(AssertionError):
    pass


@pytest.fixture
def no_network(monkeypatch):
    """Make any attempt to open a socket fail loudly."""

    def forbidden(*args, **kwargs):
        raise NetworkUsed("this package opened a network socket")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    return True


def test_a_whole_quarter_reconciles_with_the_network_off(
    tmp_path, monkeypatch, no_network
):
    """Import, reconcile, audit - the full job, no socket available."""
    monkeypatch.setenv("ECOEPR_DATA", str(tmp_path / "data"))
    monkeypatch.delenv("ECOEPR_DB", raising=False)

    from ecoepr import auditpack
    from ecoepr.db import connect
    from ecoepr.engine import persist
    from ecoepr.engine.run import reconcile
    from ecoepr.ingest.fixture import load_directory
    from ecoepr.ingest.loaders import build_context, build_frame

    conn = connect(tmp_path / "offline.sqlite")
    documents = load_directory(conn, web.DEMO_DIR)
    result = reconcile(
        build_frame(conn),
        "2026Q2",
        documents=documents,
        ctx=build_context(conn, "2026Q2"),
    )
    run_id = persist.save_run(conn, result)

    assert result.categories, "the engine produced no figure"
    pack = auditpack.build(conn, run_id)
    assert "Input digest" in pack.html
    assert auditpack.zip_bytes(pack)


def test_the_package_imports_with_the_network_off(no_network):
    import importlib

    for name in (
        "ecoepr.engine.run",
        "ecoepr.ingest.loaders",
        "ecoepr.ingest.mapping",
        "ecoepr.auditpack",
        "ecoepr.filing_calendar",
        "ecoepr.repo",
        "ecoepr.web.app",
    ):
        importlib.import_module(name)


def test_no_module_in_the_package_imports_an_http_client():
    """A grep, deliberately. If an HTTP client ever appears in this package it
    should fail a test rather than be noticed in review."""
    from pathlib import Path

    import ecoepr

    root = Path(ecoepr.__file__).parent
    banned = ("import requests", "import httpx", "import urllib.request", "from urllib.request")
    offenders = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if any(b in stripped for b in banned):
                offenders.append(f"{path.name}: {stripped}")
    assert not offenders, offenders


def test_fastapi_telemetry_is_turned_off_explicitly():
    """FastAPI 0.165 enables OpenTelemetry instrumentation by default.

    Nothing can be exported without an OTel SDK, and auto_configure is off
    unless an environment variable is set - but neither of those is a promise
    we control, so the app disables every channel by hand.
    """
    config = web.app._telemetry
    for channel in ("tracing", "metrics", "logs", "operation_spans", "auto_configure"):
        assert config[channel] is False, channel


def test_no_otel_exporter_is_installed():
    """Belt and braces: if an exporter is ever pulled in as a transitive
    dependency, this fails and someone has to think about it."""
    import importlib.util

    for module in ("opentelemetry.sdk", "opentelemetry.exporter"):
        try:
            found = importlib.util.find_spec(module)
        except ModuleNotFoundError:
            found = None
        assert found is None, f"{module} is installed; telemetry could be exported"


def test_the_server_binds_to_loopback_by_default():
    import inspect

    source = inspect.getsource(web.main)
    assert '"127.0.0.1"' in source
    assert "0.0.0.0" not in source
