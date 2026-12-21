"""Issue #382: the suite is offline. A call to a real host fails at once and says which; loopback still works."""
import socket

import httpx
import pytest

from .conftest import NetworkBlocked


def test_a_real_host_is_refused_and_named(_no_network):
    with pytest.raises(NetworkBlocked, match=r"203\.0\.113\.7:443"):
        socket.create_connection(("203.0.113.7", 443), timeout=1)
    assert _no_network == ["203.0.113.7:443"]       # a swallowed attempt would fail the test at teardown
    _no_network.clear()


def test_httpx_to_a_site_fails_fast(_no_network):
    """The proxy variables the suite may start with are cleared, so the call goes direct and meets the guard."""
    with pytest.raises((NetworkBlocked, httpx.ConnectError)):
        httpx.get("https://203.0.113.7/", timeout=2)
    assert _no_network and _no_network[0].startswith("203.0.113.7")
    _no_network.clear()


def test_loopback_still_works():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    try:
        client = socket.create_connection(server.getsockname(), timeout=1)
        client.close()
    finally:
        server.close()
