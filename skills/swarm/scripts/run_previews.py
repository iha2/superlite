"""Run previews for the runs TUI: the URL `o` opens, read from a run's `preview` events.

superlite-cloud emits {"kind": "preview", "data": {"port", "label", "url"}} when an agent runs
`superlite-cli preview <port> [label]`. The newest one wins; a stopped preview still opens
(the server shows its "Preview stopped" page). Stdlib only.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import cloud_client  # noqa: E402

NONE = "no preview for this run"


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


def fetch_url(provider, ref: str) -> str:
    """The newest preview URL of run `ref` from its event history; "" when none or the call fails."""
    try:
        return latest_url(provider.events(ref))
    except cloud_client.PROVIDER_ERRORS:
        return ""
