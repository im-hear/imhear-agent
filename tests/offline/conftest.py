"""Function-scoped pytest fixtures for tests in this directory."""

import socket

import pytest

from .scenarios import analysis, trading


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def reject(*args, **kwargs):
        raise AssertionError("Network access in offline scenario")

    monkeypatch.setattr(socket, "getaddrinfo", reject)
    for method in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, method, reject)


@pytest.fixture
def decision_request():
    return analysis()


@pytest.fixture
def agent_context(decision_request):
    return decision_request.context


@pytest.fixture
def trading_request():
    return trading()
