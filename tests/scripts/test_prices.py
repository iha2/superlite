"""prices: remembered, project, live and local prices; PRICE NEEDED lines; the prices CLI."""
import io
import json
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "skills" / "swarm" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import prices  # noqa: E402

OR = {"name": "openai-compatible", "base_url": "https://openrouter.ai/api/v1", "price_list_url": "/models",
      "api_key_env": "OPENROUTER_API_KEY", "local": False}
LOCAL_IDS = {"small": "qwen3.8:27b", "mid": "deepseek-v4.1-flash:cloud"}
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


def test_p114_project_price_keeps_cache_write_1h(tmp_path):
    (tmp_path / "superlite.json").write_text(json.dumps(
        {"version": 1, "models": {"m1": {"input": 5, "output": 6, "cache_write_1h": 9}}}))
    assert prices.price_for("m1")["cache_write_1h"] == 9.0


def test_local_is_zero():
    prof = dict(OR, local=False, sizes_local=LOCAL_IDS)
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


# ---- F-Q-1: cloud tags, key scope, CLI strictness, recheck and skip ----

def test_ollama_cloud_tag_is_billed_on_localhost():
    local = "http://localhost:11434/v1"
    for tag in ("deepseek-v4.1-flash:cloud", "deepseek-v4-pro:0813-cloud", "gpt-oss:120b-cloud"):
        assert prices.is_cloud(tag)
        assert prices.price_for(tag, dict(OR, price_list_url=None, sizes_local=LOCAL_IDS), local) is None
    assert not prices.is_cloud("qwen3.8:27b") and not prices.is_cloud("cloudy-model")
    assert prices.price_for("qwen3.8:27b", dict(OR, sizes_local=LOCAL_IDS), local)["source"] == "local"


def test_local_check_is_the_providers_one():
    import providers
    assert not hasattr(prices, "_is_local") and not hasattr(prices, "LOCAL_HOSTS")
    assert providers.is_local("http://127.0.0.1:1/v1")
    assert prices.price_for("m", dict(OR, sizes_local={"small": "m"}), "http://127.0.0.1:1/v1")["input"] == 0.0


def _seen_auth(monkeypatch, profile, base_url=None, model="deepseek/deepseek-v4.1-flash"):
    seen = []
    monkeypatch.setattr(prices, "fetch_json", lambda req, timeout=5: seen.append(dict(req.header_items())) or LIST)
    prices.price_for(model, profile, base_url)
    return seen


def test_profile_key_goes_only_to_the_profiles_own_host(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sekret")
    assert _seen_auth(monkeypatch, OR)[0]["Authorization"] == "Bearer sekret"


def test_profile_key_never_goes_to_another_host_or_localhost(monkeypatch, home):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sekret")
    for url, model in (("https://proxy.example.test/v1", "deepseek/deepseek-v4.1-flash"),
                       ("http://localhost:4000/v1", "deepseek-v4.1-flash:cloud")):  # a billed cloud tag is looked up
        seen = _seen_auth(monkeypatch, OR, url, model)
        assert seen and "Authorization" not in seen[0]
        (home / "price-cache.json").unlink(missing_ok=True)


def test_explicit_api_key_env_goes_to_the_configured_base_url(monkeypatch):
    monkeypatch.setenv("MY_KEY", "mine")
    prof = dict(OR, api_key_env="MY_KEY", api_key_explicit=True)
    assert _seen_auth(monkeypatch, prof, "https://gw.example.test/v1")[0]["Authorization"] == "Bearer mine"


def test_cli_rejects_unknown_keys_and_empty_source(capsys, home):
    assert prices.main(["set", "m", "input=1", "output=1", "source=u", "colour=red"]) == 2
    assert prices.main(["set", "m", "input=1", "output=1", "source="]) == 2
    assert prices.main(["set", "m", "input=1", "output=1", "source=  "]) == 2
    assert prices.main(["set", "m", "input=1", "output=1", "source=u", "stray"]) == 2
    assert capsys.readouterr().err.count("prices: ") == 4
    assert not (home / "model-prices.json").exists()


def test_cli_set_prints_and_stores_cache_write_keys(capsys):
    assert prices.main(["set", "m", "input=1", "output=4", "source=user", "cache_read=0.1", "cache_write=1.3",
                        "cache_write_1h=2"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("prices: set m input=1 output=4 (user, ") and out.strip().endswith(")")
    row = prices.price_for("m")
    assert (row["cache_read"], row["cache_write"], row["cache_write_1h"]) == (0.1, 1.3, 2.0)
    assert "estimated" not in row


def test_cache_rates_not_given_are_flagged_estimated(capsys):
    prices.main(["set", "m", "input=1", "output=4", "source=user"])
    capsys.readouterr()
    assert prices.price_for("m")["estimated"] is True
    prices.main(["show", "m"])
    assert json.loads(capsys.readouterr().out)["estimated"] is True


def test_cli_unset_unknown_model_exits_2(capsys):
    assert prices.main(["unset", "ghost"]) == 2
    assert "prices: " in capsys.readouterr().err


def test_usage_names_the_cli_and_cache_keys(capsys):
    assert prices.main([]) == 2
    err = capsys.readouterr().err
    for word in ("superlite-cli prices", "cache_read", "cache_write", "cache_write_1h", "skip"):
        assert word in err


def _stale(home, model="m", when="2020-01-01"):
    data = json.loads((home / "model-prices.json").read_text())
    data[model]["date"] = when
    (home / "model-prices.json").write_text(json.dumps(data))


def test_stale_price_with_live_list_reports_the_change(monkeypatch, home):
    prices.remember("deepseek/deepseek-v4.1-flash", 1.0, 2.0, "https://openrouter.ai/api/v1/models")
    _stale(home, "deepseek/deepseek-v4.1-flash")
    _fake(monkeypatch, LIST, [])
    line = prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30)
    assert line == ("PRICE CHANGED: model=deepseek/deepseek-v4.1-flash old=1/2 new=0.3/1.2 "
                    "source=https://openrouter.ai/api/v1/models changed=input,output")
    assert prices.price_for("deepseek/deepseek-v4.1-flash")["input"] == pytest.approx(0.3)
    assert prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30) is None  # fresh again


def test_stale_price_unchanged_on_the_live_list_is_only_refreshed(monkeypatch, home):
    prices.remember("deepseek/deepseek-v4.1-flash", 0.3, 1.2, "user")
    _stale(home, "deepseek/deepseek-v4.1-flash")
    _fake(monkeypatch, LIST, [])
    assert prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30) is None
    assert prices.due("deepseek/deepseek-v4.1-flash") is False


def test_stale_price_without_live_list_asks_again_as_a_recheck(home):
    prices.remember("m", 1.0, 2.0, "user")
    assert prices.recheck_line("m", OR, None, 30) is None  # fresh
    _stale(home)
    line = prices.recheck_line("m", dict(OR, price_list_url=None), None, 30)
    assert line.startswith("PRICE RECHECK: model=m old=1/2") and "unchanged: superlite-cli prices confirm m; changed: superlite-cli prices set m " in line
    assert prices.recheck_line("m", None, None, 30) == line  # asked again until answered


def test_skip_silences_the_recheck_and_shows_in_show(capsys, home):
    prices.remember("m", 1.0, 2.0, "user")
    _stale(home)
    assert prices.main(["skip", "m", "--days", "10"]) == 0
    assert "prices: skip m for 10 days" in capsys.readouterr().out
    assert prices.skipped("m") and prices.recheck_line("m", None, None, 30) is None
    prices.main(["show", "m"])
    assert "forecast skipped by user" in json.loads(capsys.readouterr().out)["skipped"]
    data = json.loads((home / "price-skips.json").read_text())
    data["m"]["date"] = "2020-01-01"  # the skip ran out: asked again
    (home / "price-skips.json").write_text(json.dumps(data))
    assert not prices.skipped("m") and prices.recheck_line("m", None, None, 30).startswith("PRICE RECHECK")


def test_skip_an_unpriced_model_and_bad_days(capsys):
    assert prices.main(["skip", "ghost"]) == 0 and prices.skipped("ghost")
    prices.main(["show", "ghost"])
    assert "forecast skipped by user" in capsys.readouterr().out
    assert prices.main(["skip", "ghost", "--days", "0"]) == 2
    assert prices.main(["skip", "--days", "x"]) == 2
    assert prices.main(["skip"]) == 2
    assert prices.main(["unset", "ghost"]) == 0 and not prices.skipped("ghost")


def test_failed_live_list_is_fetched_once_and_remembered(monkeypatch, home):
    calls = []

    def bad(req, timeout=None):
        calls.append(req.full_url)
        raise OSError("down")
    _patch(monkeypatch, bad)
    monkeypatch.setattr(prices, "_FAILED", set())
    for _ in range(3):
        assert prices.price_for("deepseek/deepseek-v4.1-flash", OR) is None
    assert len(calls) == 1
    prices._FAILED.clear()  # a new process: the cache's failed_at still holds for 10 minutes
    assert prices.price_for("deepseek/deepseek-v4.1-flash", OR) is None
    assert len(calls) == 1
    cache = json.loads((home / "price-cache.json").read_text())
    assert "failed_at" in cache["https://openrouter.ai/api/v1/models"]
    cache["https://openrouter.ai/api/v1/models"]["failed_at"] -= 700
    (home / "price-cache.json").write_text(json.dumps(cache))
    _fake(monkeypatch, LIST, [])
    assert prices.price_for("deepseek/deepseek-v4.1-flash", OR)["input"] == pytest.approx(0.3)


def test_model_slots_skip_claude_defaults_but_not_other_providers():
    res = {"fix.tier1": {"model": "sonnet", "model_id": "sonnet", "sources": {"model": "default"}},
           "review": {"model": "large", "model_id": "opus", "sources": {"model": "project"}},
           "orchestrate": {"model": "", "sources": {"model": "default"}}}
    assert prices.model_slots("anthropic", res) == {"review": "opus"}
    assert prices.model_slots("openai", res) == {"fix.tier1": "sonnet", "review": "opus"}


def test_recheck_lines_for_due_remembered_ids_only(monkeypatch, home):
    res = {"a": {"model": "mid", "model_id": "m1"}, "b": {"model": "mid", "model_id": "m1"},
           "c": {"model": "haiku", "model_id": "haiku"}, "d": {"model": "x", "model_id": "m2"}}
    assert prices.recheck_lines(OR, None, res, 30) == []  # nothing remembered: no line, no network (_boom)
    prices.remember("m1", 1.0, 2.0, "user")
    prices.remember("m2", 1.0, 2.0, "user")
    assert prices.recheck_lines(OR, None, res, 30) == []  # fresh
    _stale(home, "m1")
    lines = prices.recheck_lines(dict(OR, price_list_url=None), None, res, 30)
    assert len(lines) == 1 and lines[0].startswith("PRICE RECHECK: model=m1 old=1/2")


def test_cached_only_recheck_never_fetches_or_stores(monkeypatch, home):
    prices.remember("deepseek/deepseek-v4.1-flash", 1.0, 2.0, "user")
    _stale(home, "deepseek/deepseek-v4.1-flash")
    before = (home / "model-prices.json").read_bytes()
    line = prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30, cached_only=True)  # _boom: no network
    assert line.startswith("PRICE RECHECK: model=deepseek/deepseek-v4.1-flash old=1/2")
    assert (home / "model-prices.json").read_bytes() == before and not (home / "price-cache.json").exists()
    _fake(monkeypatch, LIST, [])  # a fresh cache shows the new price: still only the ask, nothing stored
    assert prices._live("deepseek/deepseek-v4.1-flash", OR, None)["input"] == pytest.approx(0.3)  # fills the cache
    _patch(monkeypatch, _boom)
    (home / "model-prices.json").write_bytes(before)
    assert prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30, cached_only=True).startswith("PRICE RECHECK")
    assert (home / "model-prices.json").read_bytes() == before
    prices.remember("deepseek/deepseek-v4.1-flash", 0.3, 1.2, "user")
    _stale(home, "deepseek/deepseek-v4.1-flash")
    stale = (home / "model-prices.json").read_bytes()
    assert prices.recheck_line("deepseek/deepseek-v4.1-flash", OR, None, 30, cached_only=True) is None  # unchanged
    assert (home / "model-prices.json").read_bytes() == stale


# ---- F-C-1: P100 P101 P102 ----

def test_p101_localhost_proves_nothing_a_proxy_model_is_unpriced_until_the_user_marks_it_local(capsys):
    prof = dict(OR, price_list_url=None, sizes_local=LOCAL_IDS)
    proxy = "http://localhost:4000/v1"  # a LiteLLM proxy that can forward to paid models
    assert prices.price_for("gpt-6.2-sol", prof, proxy) is None
    assert prices.price_for("qwen3.8:27b", None, proxy) is None  # no profile: no proof either
    assert prices.main(["set", "gpt-6.2-sol", "local=true"]) == 0
    got = prices.price_for("gpt-6.2-sol", prof, proxy)
    assert (got["input"], got["output"], got["source"]) == (0.0, 0.0, "user")
    assert prices.recheck_line("gpt-6.2-sol", prof, proxy, days=0) is None  # a local mark is never rechecked
    assert prices.main(["set", "m", "local=false"]) == 2 and prices.main(["set", "m", "local=true", "input=1"]) == 2


def test_p102_skipped_model_gets_a_report_only_line_and_stays_unpriced():
    prices.skip("m1", 10)
    line = prices.needed_line("m1", "openai")
    until = (prices.date.today() + prices.timedelta(days=10)).isoformat()
    assert line == f"PRICE SKIPPED: model=m1 provider=openai (skipped by the user until {until})"
    assert prices.price_for("m1") is None
    assert prices.needed_line("m2", "openai").startswith("PRICE NEEDED: model=m2 ")


def test_p100_writers_use_unique_temp_files_and_serialise_updates(home, monkeypatch):
    import threading
    import time
    seen = []
    real = prices.base.write_json
    monkeypatch.setattr(prices.base, "write_json", lambda path, data: (seen.append(Path(path)), real(path, data)))
    prices.remember("a", 1, 2, "user")
    assert seen == [home / "model-prices.json"] and not list(home.glob("*.tmp"))  # base.write_json: unique temp names
    assert (home / "model-prices.json.lock").exists()
    models = [f"m{i}" for i in range(8)]
    errors = []

    def writer(model):
        try:  # a pause between the read and the write: without the lock every writer but one loses its update
            prices._update("model-prices.json", lambda data: (time.sleep(0.02), data.__setitem__(model, {"input": 1}))[1])
        except Exception as exc:  # noqa: BLE001 - reported below, a thread's own failure would be silent
            errors.append(exc)
    threads = [threading.Thread(target=writer, args=(m,)) for m in models]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert set(json.loads((home / "model-prices.json").read_text())) == set(models) | {"a"}  # no lost update


def test_p100_lock_wait_is_retried_when_the_os_gives_up_early(home, monkeypatch):
    """Windows msvcrt.locking raises OSError after ~10 s of waiting: the writer keeps waiting, it does not drop its update."""
    real, fails = prices.base._lock, []

    def flaky(fh):
        if len(fails) < 3:
            fails.append(1)
            raise OSError(36, "Resource deadlock avoided")
        real(fh)
    monkeypatch.setattr(prices.base, "_lock", flaky)
    prices.remember("m", 1, 2, "user")
    assert len(fails) == 3 and prices.price_for("m")["input"] == 1.0


def test_p100_lock_wait_ends_with_a_prices_error(home, monkeypatch):
    monkeypatch.setattr(prices, "WAIT_SECONDS", 0.05)
    monkeypatch.setattr(prices.base, "_lock", lambda fh: (_ for _ in ()).throw(OSError(36, "locked")))
    with pytest.raises(prices.PricesError, match="stayed locked"):
        prices.remember("m", 1, 2, "user")
    assert not (home / "model-prices.json").exists()


def test_p100_refused_replace_is_retried_with_a_fresh_temp_file(home, monkeypatch):
    """Windows refuses os.replace onto a file a reader has open (PermissionError): the update still lands, no temp is left."""
    monkeypatch.setattr(prices, "_windows", lambda: True)
    real, refused = prices.base.os.replace, []

    def replace(src, dst):
        if len(refused) < 2:
            refused.append(src)
            raise PermissionError(13, "in use")
        return real(src, dst)
    monkeypatch.setattr(prices.base.os, "replace", replace)
    prices.remember("m", 1, 2, "user")
    assert len(refused) == 2 and prices.price_for("m")["input"] == 1.0
    assert not list(home.glob("*.tmp"))


def test_p100_store_read_goes_through_the_sharing_violation_retry(home, monkeypatch):
    prices.remember("m", 1, 2, "user")
    calls = []
    real = prices.base._win_retry
    monkeypatch.setattr(prices.base, "_win_retry", lambda fn: (calls.append(1), real(fn))[1])  # Windows: retries PermissionError
    assert prices._read("model-prices.json")["m"]["input"] == 1.0 and calls == [1]


def test_stale_remembered_alias_price_yields_a_recheck(monkeypatch, home):
    """P132: a remembered price under an alias key (sonnet) is rechecked like any other."""
    res = {"a": {"model": "mid", "model_id": "sonnet"}}
    prices.remember("sonnet", 3.0, 15.0, "user")
    _stale(home, "sonnet")
    lines = prices.recheck_lines(dict(OR, price_list_url=None), None, res, 30)
    assert len(lines) == 1 and lines[0].startswith("PRICE RECHECK: model=sonnet old=3/15")


def _row_of(home, model):
    return json.loads((home / "model-prices.json").read_text())[model]


def test_recheck_keeps_explicit_cache_rates_the_list_does_not_give(monkeypatch, home):
    """P136: a list without cache_write / cache_write_1h must not wipe the ones the user set."""
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 1.0, 2.0, "https://openrouter.ai/api/v1/models", cache_read=0.5, cache_write=3.0, cache_write_1h=4.0)
    _stale(home, m)
    body = {"data": [{"id": m, "pricing": {"prompt": "0.0000003", "completion": "0.0000012"}}]}  # no cache price at all
    _fake(monkeypatch, body, [])
    line = prices.recheck_line(m, OR, None, 30)
    assert line.endswith("changed=input,output")
    row = _row_of(home, m)
    assert (row["input"], row["output"], row["cache_read"], row["cache_write"], row["cache_write_1h"]) == (0.3, 1.2, 0.5, 3.0, 4.0)
    assert "estimated" not in row


def test_recheck_derived_cache_rates_follow_the_new_input(monkeypatch, home):
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 1.0, 2.0, "https://openrouter.ai/api/v1/models")
    _stale(home, m)
    body = {"data": [{"id": m, "pricing": {"prompt": "0.0000003", "completion": "0.0000012"}}]}
    _fake(monkeypatch, body, [])
    assert prices.recheck_line(m, OR, None, 30).endswith("changed=input,output")  # derived rates are no change of their own
    row = _row_of(home, m)
    assert (row["cache_read"], row["cache_write"], row["estimated"]) == (0.03, 0.375, True)


def test_recheck_reports_a_cache_read_only_change(monkeypatch, home):
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 0.3, 1.2, "https://openrouter.ai/api/v1/models", cache_read=0.1, cache_write=0.5)
    _stale(home, m)
    _fake(monkeypatch, LIST, [])  # same input and output, cache_read 0.03
    line = prices.recheck_line(m, OR, None, 30)
    assert line == f"PRICE CHANGED: model={m} old=0.3/1.2 new=0.3/1.2 source=https://openrouter.ai/api/v1/models changed=cache_read"
    row = _row_of(home, m)
    assert (row["cache_read"], row["cache_write"]) == (0.03, 0.5)
    assert prices.recheck_line(m, OR, None, 30) is None


def test_recheck_with_nothing_moved_stays_silent_and_keeps_the_rates(monkeypatch, home):
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 0.3, 1.2, "user", cache_read=0.03, cache_write=0.9, cache_write_1h=1.5)
    _stale(home, m)
    _fake(monkeypatch, LIST, [])
    assert prices.recheck_line(m, OR, None, 30) is None
    row = _row_of(home, m)
    assert (row["cache_write"], row["cache_write_1h"], row["source"]) == (0.9, 1.5, "user")
    assert row["date"] == "2020-01-01" and row["checked"] != row["date"]  # the day it was set stays


def test_cached_only_recheck_compares_every_component_not_just_input_output(monkeypatch, home):
    """F5: a cache-rate change the cached list shows is a PRICE RECHECK ask, not 'unchanged'; nothing is stored."""
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 0.3, 1.2, "user", cache_read=0.1, cache_write=0.5)  # the list says cache_read 0.03
    _fake(monkeypatch, LIST, [])
    assert prices._live(m, OR, None)["input"] == pytest.approx(0.3)  # fills the cache
    _patch(monkeypatch, _boom)
    _stale(home, m)
    before = (home / "model-prices.json").read_bytes()
    line = prices.recheck_line(m, OR, None, 30, cached_only=True)
    assert line.startswith(f"PRICE RECHECK: model={m} old=0.3/1.2")
    assert (home / "model-prices.json").read_bytes() == before


def test_refused_write_on_posix_is_final_and_a_prices_error(home, monkeypatch):
    """F3: a read-only home is not Windows' sharing violation: no 60 s wait, a `prices:` error at once."""
    monkeypatch.setattr(prices, "_windows", lambda: False)
    calls = []

    def refused(path, data):
        calls.append(1)
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(prices.base, "write_json", refused)
    started = time.monotonic()
    with pytest.raises(prices.PricesError, match="cannot write"):
        prices.remember("m", 1, 2, "user")
    assert calls == [1] and time.monotonic() - started < 5


def test_refused_write_on_windows_is_still_retried(home, monkeypatch):
    monkeypatch.setattr(prices, "_windows", lambda: True)
    real, calls = prices.base.write_json, []

    def flaky(path, data):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(path, data)
    monkeypatch.setattr(prices.base, "write_json", flaky)
    prices.remember("m", 1, 2, "user")
    assert len(calls) == 3 and prices.price_for("m")["input"] == 1.0


def test_set_and_skip_refuse_a_coordinator_gap_name(home, capsys):
    """F3: `coordinator (<host> session)` is a gap in the host's report, not a model: no price or skip is stored for it."""
    gap = "coordinator (claude-code session)"
    assert prices.main(["set", gap, "input=1", "output=2", "source=user"]) == 2
    assert prices.main(["set", gap, "local=true"]) == 2
    assert prices.main(["skip", gap]) == 2
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 3 and all(x.startswith("prices: ") and "gap" in x and "not a model" in x for x in err)
    assert prices.main(["show"]) == 0 and gap not in capsys.readouterr().out
    assert prices.main(["set", "some-model", "input=1", "output=2", "source=user"]) == 0


def test_users_own_price_is_never_replaced_by_the_live_list(monkeypatch, home):
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 1.0, 2.0, "user")
    _stale(home, m)
    _fake(monkeypatch, LIST, [])
    before = _row_of(home, m)
    line = prices.recheck_line(m, OR, None, 30)
    assert line.startswith(f"PRICE RECHECK: model={m} old=1/2 (set 2020-01-01, older than 30 days, now 0.3/1.2 at "
                           "https://openrouter.ai/api/v1/models, changed=input,output): ask the user")
    assert _row_of(home, m) == before


def test_price_from_another_page_is_not_replaced_by_the_live_list(monkeypatch, home):
    m = "deepseek/deepseek-v4.1-flash"
    prices.remember(m, 1.0, 2.0, "https://vendor.example/pricing")
    _stale(home, m)
    _fake(monkeypatch, LIST, [])
    before = _row_of(home, m)
    line = prices.recheck_line(m, OR, None, 30)
    assert line.startswith("PRICE RECHECK:") and "now 0.3/1.2 at https://openrouter.ai/api/v1/models" in line
    assert _row_of(home, m) == before


def test_live_price_is_dated_the_day_its_list_was_read(monkeypatch, home):
    import rates
    from datetime import date
    m, url, now = "deepseek/deepseek-v4.1-flash", "https://openrouter.ai/api/v1/models", 1_800_000_000
    read = now - 20 * 3600  # the cached list is still fresh
    home.mkdir(parents=True, exist_ok=True)
    (home / "price-cache.json").write_text(json.dumps({url: {"fetched": read, "prices": {m: {"input": 0.3, "output": 1.2}}}}))
    _patch(monkeypatch, _boom)
    monkeypatch.setattr(prices.time, "time", lambda: now)
    want = date.fromtimestamp(read).isoformat()
    assert prices.price_for(m, OR)["date"] == want
    monkeypatch.setattr(rates, "provider_ctx", lambda *a: ("openai-compatible", OR, None))
    with rates.record_used() as used:
        rates.price_of({}, m)
    assert [(r["date"], r["source"]) for r in used()] == [(want, url)]


@pytest.mark.parametrize("source", ["project", "Local"])
def test_set_refuses_the_reserved_sources(capsys, source):
    assert prices.main(["set", "m", "input=1", "output=2", f"source={source}"]) == 2
    assert "source= is user or a url" in capsys.readouterr().err and prices.price_for("m") is None
