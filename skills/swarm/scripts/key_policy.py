"""When a provider's api key may leave the machine: complete-origin and https checks, and the user-facing note.

Kept apart from roles.py (re-exported there as roles.key_applies, key_explicit, key_note, KEY_TRUSTED).
"""
from __future__ import annotations

from urllib.parse import urlparse


def _host(url) -> str:
    try:
        return (urlparse(url).hostname or "").lower() if isinstance(url, str) else ""
    except ValueError:
        return ""


LOOPBACK = ("127.0.0.1", "localhost", "::1")  # plaintext http is fine here: nothing leaves the machine
_PORTS = {"http": 80, "https": 443}


def _origin(url) -> tuple | None:
    """(scheme, host, effective port) of an http(s) url, else None."""
    try:
        u = urlparse(url) if isinstance(url, str) else None
        scheme, host = ((u.scheme or "").lower(), (u.hostname or "").lower()) if u else ("", "")
        port = u.port if u else None
    except ValueError:
        return None
    if scheme not in _PORTS or not host:
        return None
    return scheme, host, port or _PORTS[scheme]


def key_applies(profile: dict, url: str | None, explicit: bool = False) -> bool:
    """Whether the profile's api key may be sent to `url`: only over https to the complete origin (scheme, host and
    port) of the profile's own models_url, base_url or price_list_url, or to any https origin (or loopback over http) when `explicit` (see
    `key_explicit`: base_url and api_key_env both came from the user's own global or env settings, never from a
    project file). Without `explicit`: never a plaintext downgrade, another port, localhost or other hosts."""
    if explicit:
        o = _origin(url)
        return o is not None and (o[0] == "https" or o[1] in LOOPBACK)
    own = {_origin(profile.get(k)) for k in ("models_url", "base_url", "price_list_url")} - {None}
    o = _origin(url)
    return o is not None and o[0] == "https" and o in own


KEY_TRUSTED = ("env", "global")  # the user's own machine settings; a project file is never trusted with a key


def key_explicit(prov: dict) -> bool:
    """True when base_url AND api_key_env both come from the env layer or the global preferences: only then may
    the key go to a host that is not the profile's own."""
    src = prov.get("sources") or {}
    return bool(prov.get("api_key_env")) and src.get("api_key_env") in KEY_TRUSTED and src.get("base_url") in KEY_TRUSTED


def key_note(prov: dict) -> str:
    """The status line saying a settings file's api_key_env is not sent to the effective host, else ''."""
    import prices  # lazy
    import providers
    if (prov.get("sources") or {}).get("api_key_env", "profile") in ("profile", "default") or not prov.get("api_key_env"):
        return ""
    prof = prices.keyed_profile(providers.load(prov["name"]), prov)
    url = prov.get("base_url") or prof.get("models_url")
    if not _host(url) or key_applies(prof, url, bool(prof.get("api_key_explicit"))):
        return ""
    if key_explicit(prov):
        return f"api_key_env ignored for {_host(url)}: keys are only sent over https"
    return (f"api_key_env ignored for {_host(url)}: set base_url and api_key_env in your global settings "
            "to send a key there")
