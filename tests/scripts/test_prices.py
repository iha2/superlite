"""prices: remembered, project, live and local prices; PRICE NEEDED lines; the prices CLI."""
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import prices  # noqa: E402

OR = {"name": "openai-compatible", "base_url": "https://openrouter.ai/api/v1", "price_list_url": "/models",
      "api_key_env": "OPENROUTER_API_KEY", "local": False}
LIST = {"data": [{"id": "deepseek/deepseek-v4.1-flash",
                  "pricing": {"prompt": "0.0000003", "completion": "0.0000012", "input_cache_read": "0.00000003"}}]}


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPERLITE_HOME", str(tmp_path / "home"))
    monkeypatch.chdir(tmp_path)
    _patch(monkeypatch, _boom)
    return tmp_path / "home"


REAL_OPEN = prices.urllib.request.OpenerDirector.open


def _patch(monkeypatch, fn):
    """Stand in for the network: every opener's open() goes to fn(req, timeout=...)."""
    monkeypatch.setattr(prices.urllib.request.OpenerDirector, "open",
                        lambda self, req, data=None, timeout=None: fn(req, timeout=timeout))


def _boom(*a, **k):
    raise AssertionError("network touched")


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake(monkeypatch, body, calls):
    def op(req, timeout=None):
        calls.append((req.full_url, timeout))
        return _Resp(json.dumps(body).encode())
    _patch(monkeypatch, op)


def test_nothing_known_is_none():
    assert prices.price_for("gpt-6.2-sol") is None


def test_remember_defaults():
    prices.remember("gpt-6.2-sol", 2.0, 10.0, "user")
    p = prices.price_for("gpt-6.2-sol")
    assert (p["input"], p["output"], p["cache_read"], p["cache_write"], p["source"]) == (2.0, 10.0, 0.2, 2.5, "user")
    assert len(p["date"]) == 10


def test_live_openrouter_prices_cached_a_day(monkeypatch):
    calls = []
    _fake(monkeypatch, LIST, calls)
    p = prices.price_for("deepseek/deepseek-v4.1-flash", OR)
    assert p["input"] == pytest.approx(0.3) and p["output"] == pytest.approx(1.2)
    assert p["cache_read"] == pytest.approx(0.03)
    assert calls == [("https://openrouter.ai/api/v1/models", 5)]
    _patch(monkeypatch, _boom)
    assert prices.price_for("deepseek/deepseek-v4.1-flash", OR)["input"] == pytest.approx(0.3)


def test_live_unknown_model_is_none(monkeypatch):
    _fake(monkeypatch, LIST, [])
    assert prices.price_for("nope/x", OR) is None


def test_network_failure_returns_none(monkeypatch):
    def bad(req, timeout=None):
        raise OSError("down")
    _patch(monkeypatch, bad)
    assert prices.price_for("deepseek/deepseek-v4.1-flash", OR) is None


def test_project_superlite_json_price_wins(tmp_path):
    prices.remember("m1", 1.0, 2.0, "user")
    (tmp_path / "superlite.json").write_text(json.dumps({"version": 1, "models": {"m1": {"input": 5, "output": 6}}}))
    p = prices.price_for("m1")
    assert (p["input"], p["output"], p["source"]) == (5.0, 6.0, "project")


def test_local_is_zero():
    prof = dict(OR, local=False)
    p = prices.price_for("qwen3.8:27b", prof, "http://localhost:11434/v1")
    assert p["input"] == 0.0 and p["source"] == "local"


def test_needed_line_format():
    assert prices.needed_line("x", "openai") == (
        "PRICE NEEDED: model=x provider=openai: ask the user in the chat: give the price, search the web "
        "(show the source, they confirm) or skip; then: superlite-cli prices set x input=<usd/Mtok> "
        "output=<usd/Mtok> source=<user|url>")


def test_prices_cli_set_show_unset(capsys):
    assert prices.main(["set", "m", "input=1", "output=4", "source=user"]) == 0
    assert prices.main(["show", "m"]) == 0
    assert '"output": 4.0' in capsys.readouterr().out
    assert prices.main(["unset", "m"]) == 0
    assert prices.price_for("m") is None


def test_cli_errors(capsys):
    assert prices.main(["set", "m", "input=1"]) == 2
    assert prices.main(["set", "m", "input=x", "output=1", "source=u"]) == 2
    assert prices.main(["bogus"]) == 2
    assert capsys.readouterr().err.count("prices: ") == 3


def test_corrupt_home_file_error(home, capsys):
    home.mkdir(parents=True)
    (home / "model-prices.json").write_text("{nope")
    assert prices.main(["set", "m", "input=1", "output=1", "source=u"]) == 2
    assert "prices: " in capsys.readouterr().err
    assert (home / "model-prices.json").read_text() == "{nope"


def test_due_after_days(home):
    assert prices.due("m") is True
    prices.remember("m", 1, 1, "user")
    assert prices.due("m") is False
    data = json.loads((home / "model-prices.json").read_text())
    data["m"]["date"] = "2020-01-01"
    (home / "model-prices.json").write_text(json.dumps(data))
    assert prices.due("m", 30) is True


def test_negative_and_nan_prices_refused(capsys):
    assert prices.main(["set", "m", "input=-1", "output=1", "source=u"]) == 2
    assert prices.main(["set", "m", "input=nan", "output=1", "source=u"]) == 2
    assert prices._per_million("-1") is None


def test_http_exception_never_raises(monkeypatch):
    import http.client

    def boom(*a, **k):
        raise http.client.BadStatusLine("x")
    _patch(monkeypatch, boom)
    assert prices._get("https://x/y", None)[0] is None


class _Server:
    """Two loopback HTTP servers (two origins). A's /go?to=URL redirects, /same redirects to /ok on A; each records
    the request headers it saw."""

    def __init__(self):
        import http.server
        import threading
        self.seen = {"a": [], "b": []}
        outer = self

        def make(tag):
            class H(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def do_GET(self):
                    outer.seen[tag].append((self.path, dict(self.headers)))
                    path = self.path
                    if path.startswith("/go?to="):
                        self.send_response(302)
                        self.send_header("Location", path[len("/go?to="):])
                        self.end_headers()
                    elif path == "/same":
                        self.send_response(302)
                        self.send_header("Location", "/ok")
                        self.end_headers()
                    else:
                        body = b'{"data": []}'
                        self.send_response(200)
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
            return http.server.HTTPServer(("127.0.0.1", 0), H)

        self.servers = {"a": make("a"), "b": make("b")}
        self.threads = [threading.Thread(target=s.serve_forever, daemon=True) for s in self.servers.values()]
        for t in self.threads:
            t.start()

    def url(self, tag, path=""):
        return f"http://127.0.0.1:{self.servers[tag].server_address[1]}{path}"

    def close(self):
        for s in self.servers.values():
            s.shutdown()
            s.server_close()


@pytest.fixture()
def loopback(monkeypatch):
    for var in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(prices.urllib.request.OpenerDirector, "open", REAL_OPEN)  # loopback only, never the network
    server = _Server()
    yield server
    server.close()


def test_cross_host_redirect_sends_no_credentials(loopback, monkeypatch):
    monkeypatch.setenv("SOME_KEY", "sekret")
    body, why = prices._get(loopback.url("a", "/go?to=" + loopback.url("b", "/ok")), "SOME_KEY")
    assert body is None and "redirected to another host" in why and "sekret" not in why
    assert loopback.seen["a"][0][1].get("Authorization") == "Bearer sekret"
    assert loopback.seen["b"] == []


def test_same_host_redirect_still_works(loopback, monkeypatch):
    monkeypatch.setenv("SOME_KEY", "sekret")
    body, why = prices._get(loopback.url("a", "/same"), "SOME_KEY")
    assert (body, why) == ({"data": []}, "")
    assert [path for path, _ in loopback.seen["a"]] == ["/same", "/ok"]
    assert loopback.seen["a"][1][1].get("Authorization") == "Bearer sekret"


def test_scheme_downgrade_is_another_origin():
    assert prices._origin("https://x.test/a") != prices._origin("http://x.test/a")
    assert prices._origin("https://X.test:443/a") == prices._origin("https://x.test/b")
    assert prices._origin("https://x.test:8443/a") != prices._origin("https://x.test/a")
