#!/usr/bin/env python3
"""Announce a server you started for humans to try: print its preview URL.

    preview.py <port> [label]

On superlite-cloud the server spots this command in the agent's Bash call and publishes the
preview in the run feed, the web run page and the runs TUI; this script only prints the URL.
In a cloud sandbox `SLCLOUD_PREVIEW_URL` is a template with a literal `{port}`; elsewhere the
URL is http://localhost:<port>/. The server must listen on 0.0.0.0. Bad port: exit 2. Stdlib only.
"""
import argparse
import os
import re
import sys
import unicodedata

LOCAL = "http://localhost:{port}/"
LABEL_MAX = 60  # the server keeps the same cut (superlite-cloud previews._LABEL_MAX)


def clean_label(words) -> str:
    """The label as the server derives it: control characters dropped, one pair of quotes removed, 60 chars."""
    text = "".join(ch for ch in " ".join(words) if unicodedata.category(ch)[0] != "C").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text[:LABEL_MAX].strip()


def preview_url(port: int, template: str | None = None) -> str:
    """The URL for port: the sandbox template with {port} filled in, else localhost."""
    tpl = template if template is not None else os.environ.get("SLCLOUD_PREVIEW_URL", "")
    if not tpl or "{port}" not in tpl:
        tpl = LOCAL
    return tpl.replace("{port}", str(port))


def _port(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,4}", text) or int(text) > 65535:  # ASCII only, as the server matches
        raise argparse.ArgumentTypeError(f"port must be 1-65535, got {text!r}")
    return int(text)


def main(argv=None):  # O(1)
    ap = argparse.ArgumentParser(prog="superlite-cli preview", description=__doc__.split(chr(10))[0])
    ap.add_argument("port", type=_port, help="TCP port the server listens on (1-65535)")
    ap.add_argument("label", nargs="*", help="optional short name, e.g. dashboard")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    label = clean_label(a.label) or str(a.port)
    print(f"preview: {label} {preview_url(a.port)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
