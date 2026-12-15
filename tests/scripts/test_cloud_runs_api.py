"""T8: additive cloud verbs for the runs TUI (visible_runs, workspace_events, plan, last_event_id)."""
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "swarm" / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cloud_client  # noqa: E402
import cloud_factory  # noqa: E402
import cloud_fake  # noqa: E402

TOK = "slc_test_tok_0123456789abcdef"
RUNS = [{"id": "r1", "name": "a", "status": "running"}, {"id": "r2", "name": "b", "status": "done"}]
EVS = [{"id": i, "kind": "status", "data": {"to": "running", "n": i}} for i in (1, 2, 3, 4)]


def _client(routes):
    url, stop = cloud_fake.serve(routes)
    return cloud_client.Client(url, TOK), stop


def test_visible_runs():
    c, stop = _client({("GET", "/api/runs"): RUNS})
    try:
        assert c.visible_runs() == RUNS
    finally:
        stop()


def test_visible_runs_404():
    c, stop = _client({})
    try:
        with pytest.raises(cloud_client.CloudError) as e:
            c.visible_runs()
        assert e.value.status == 404
    finally:
        stop()


def test_workspace_events_sse_after():
    c, stop = _client({("GET", "/api/events"): EVS})
    try:
        got = list(c.workspace_events(2))
        assert [g["id"] for g in got] == [3, 4]
        assert got[0] == {"id": 3, "kind": "status", "data": {"to": "running", "n": 3}}
        assert [g["id"] for g in c.workspace_events()] == [1, 2, 3, 4]
    finally:
        stop()


def test_workspace_events_404_and_401():
    c, stop = _client({("GET", "/api/events"): (401, {"error": "bad token " + TOK})})
    try:
        with pytest.raises(cloud_client.CloudError) as e:
            list(c.workspace_events())
        assert e.value.status == 401 and TOK not in str(e.value)
    finally:
        stop()
    c, stop = _client({})
    try:
        with pytest.raises(cloud_client.CloudError) as e:
            list(c.workspace_events())
        assert e.value.status == 404
    finally:
        stop()


def test_plan():
    files = [{"path": "docs/p.md", "kind": "plan", "markdown": "# P"}]
    c, stop = _client({("GET", "/api/runs/me/x/plan"): files})
    try:
        assert c.plan("me/x") == files
    finally:
        stop()


def test_401_status():
    c, stop = _client({("GET", "/api/runs"): (401, {"error": "nope"})})
    try:
        with pytest.raises(cloud_client.CloudError) as e:
            c.visible_runs()
        assert e.value.status == 401
    finally:
        stop()


def _header_server(value):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            if value is not None:
                self.send_header("X-Last-Event-Id", value)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"[]")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{srv.server_address[1]}", srv


@pytest.mark.parametrize("val,want", [("42", 42), (None, 0), ("junk", 0)])
def test_last_event_id(val, want):
    url, srv = _header_server(val)
    try:
        assert cloud_client.Client(url, TOK).last_event_id() == want
    finally:
        srv.shutdown()
        srv.server_close()


def test_last_event_id_old_cloud_is_zero():
    c, stop = _client({})
    try:
        assert c.last_event_id() == 0
    finally:
        stop()


def test_cloud_factory_exposes_verbs():
    f = cloud_factory.CloudFactory("http://x", TOK)
    for v in ("visible_runs", "workspace_events", "plan", "last_event_id"):
        assert callable(getattr(f, v))
        assert v in f.caps


def test_workspace_events_read_failure_raises(monkeypatch):
    """Copilot 4922612812: a timed-out or broken stream is a CloudError (status None), not a quiet clean end."""
    import socket
    import urllib.request

    class Broken:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def readline(self, *a):
            raise socket.timeout("read timed out")

        read = read1 = readline

        def __iter__(self):
            return self

        def __next__(self):
            raise socket.timeout("read timed out")

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: Broken())
    c = cloud_client.Client("http://127.0.0.1:9", TOK)
    with pytest.raises(cloud_client.CloudError) as e:
        list(c.workspace_events(5))
    assert e.value.status is None
