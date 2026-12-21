"""Run previews for the runs TUI: the URL `o` opens, read from a run's `preview` events.

superlite-cloud emits {"kind": "preview", "data": {"port", "label", "url"}} when an agent runs
`superlite-cli preview <port> [label]`. The newest one wins; a stopped preview still opens
(the server shows its "Preview stopped" page). Stdlib only.
"""
import os
import sys
import threading

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402

NONE = "no preview for this run"
HISTORY_S = 1.5  # how long `o` reads a run's stream: history arrives first, the live tail never ends


def _url(e) -> str:
    """The preview URL of one event: http(s) with no space or control character, else ""."""
    if not isinstance(e, dict) or e.get("kind") != "preview":
        return ""
    d = e.get("data")
    url = d.get("url") if isinstance(d, dict) else None
    if isinstance(url, str) and url.startswith(("https://", "http://")) and all(c.isprintable() and not c.isspace()
                                                                                for c in url):
        return url
    return ""


def latest_url(events) -> str:
    """The URL of the newest preview event, else "". Newest is the highest server event id, since a feed
    can hold history appended after live events; events without an int id count by position."""
    best, best_key = "", None
    for i, e in enumerate(list(events or [])):
        url = _url(e)
        if not url:
            continue
        eid = e.get("id")
        key = (eid, i) if isinstance(eid, int) and not isinstance(eid, bool) else (-1, i)
        if best_key is None or key > best_key:
            best, best_key = url, key
    return best


def _client(provider):
    """The cloud client behind a provider, through wrappers such as runs_tui._Polling (its `_inner`)."""
    for _ in range(4):
        if isinstance(provider, cloud_client.Client):
            return provider
        inner = vars(provider).get("_inner") if hasattr(provider, "__dict__") else None
        if inner is None:
            return None
        provider = inner
    return None


def _history(provider, ref: str):
    """The run's events so far. A cloud client's events() may be a live SSE stream (CloudFactory);
    the base Client.events is one JSON GET of the history, so use that and never open a stream."""
    client = _client(provider)
    if client is not None:
        return cloud_client.Client.events(client, ref)
    return provider.events(ref)


def fetch_url(provider, ref: str, wait: float = HISTORY_S) -> str:
    """The newest preview URL of run `ref` from its event history; "" when none or the call fails."""
    return latest_url(fetch_events(provider, ref, wait))


def fetch_events(provider, ref: str, wait: float = HISTORY_S) -> list:
    """Run `ref`'s event history as far as it arrived within `wait` seconds; [] when the call fails.

    Read in a daemon worker so a slow or streaming provider never blocks the key handler; the caller
    takes what arrived within `wait` seconds, then the worker stops at its next event and closes the stream."""
    seen: list = []
    done, stop = threading.Event(), threading.Event()

    def read():
        it = None
        try:
            it = iter(_history(provider, ref))
            for e in it:
                if stop.is_set():
                    break
                seen.append(e)
        except cloud_client.PROVIDER_ERRORS:
            pass
        finally:
            close = getattr(it, "close", None)
            if close is not None:
                close()
            done.set()

    threading.Thread(target=read, daemon=True).start()
    done.wait(wait)
    stop.set()
    return list(seen)
