"""PostgreSQL may listen before accepting SQL during cluster startup (#417)."""
import subprocess
from unittest.mock import Mock

import pytest

from watcher.devtools import cloudstack


@pytest.fixture
def startup(monkeypatch):
    stack = cloudstack.LocalSupabase()
    proc = Mock()
    proc.poll.return_value = None
    run = Mock()
    monkeypatch.setattr(cloudstack.subprocess, "run", run)
    monkeypatch.setattr(cloudstack, "time", Mock(monotonic=Mock(return_value=0)))
    return stack, proc, run


def test_listening_but_rejecting_connections_then_ready(startup):
    stack, proc, run = startup
    run.side_effect = [Mock(returncode=2, stderr="database system is starting up"), Mock(returncode=0)]
    stack._wait_postgres(proc)
    assert run.call_count == 2
    for call in run.call_args_list:
        command = call.args[0]
        assert command[command.index("-p") + 1] == str(stack._pg_port)
        assert command[-1] == "SELECT 1"


def test_connection_failures_share_one_deadline(startup):
    stack, proc, run = startup
    run.return_value = Mock(returncode=2, stderr="not ready")
    cloudstack.time.monotonic.side_effect = [0, 0, 0.9, 1]
    with pytest.raises(RuntimeError, match="not ready"):
        stack._wait_postgres(proc, timeout=1)
    assert run.call_count == 1
    assert run.call_args.kwargs["timeout"] == 1


def test_hung_probe_is_bounded(startup):
    stack, proc, run = startup
    run.side_effect = subprocess.TimeoutExpired("psql", 1)
    with pytest.raises(RuntimeError, match="timed out"):
        stack._wait_postgres(proc, timeout=1)


def test_server_exit_aborts_startup(startup):
    stack, proc, run = startup
    proc.poll.return_value = 1
    with pytest.raises(RuntimeError, match="exited"):
        stack._wait_postgres(proc)
    run.assert_not_called()


def test_query_failure_is_not_retried(startup):
    stack, proc, run = startup
    run.return_value = Mock(returncode=3, stderr="SQL failed")
    with pytest.raises(RuntimeError, match="SQL failed"):
        stack._wait_postgres(proc)
    run.assert_called_once()
