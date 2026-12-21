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


def latest_url(events) -> str:
    """The URL of the newest preview event with an http(s) URL, else ""."""
    for e in reversed(list(events or [])):
        if not isinstance(e, dict) or e.get("kind") != "preview":
            continue
        d = e.get("data")
        url = d.get("url") if isinstance(d, dict) else None
        if isinstance(url, str) and url.startswith(("https://", "http://")) and not any(c.isspace() or not c.isprintable() for c in url):
            return url
    return ""


def fetch_url(provider, ref: str, wait: float = HISTORY_S) -> str:
    """The newest preview URL of run `ref` from its event history; "" when none or the call fails.

    provider.events may be a live stream that only ends with the run, so it is read in a daemon worker and
    the caller takes what arrived within `wait` seconds; the key handler never blocks on an open run."""
    seen: list = []
    done = threading.Event()

    def read():
        try:
            for e in provider.events(ref):
                seen.append(e)
        except cloud_client.PROVIDER_ERRORS:
            pass
        finally:
            done.set()

    threading.Thread(target=read, daemon=True).start()
    done.wait(wait)
    return latest_url(list(seen))
