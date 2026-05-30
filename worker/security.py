from __future__ import annotations

import re


_API_KEY_RE = re.compile(r"\bsk_[A-Za-z0-9_-]{12,}\b")
_PROXY_CREDENTIAL_RE = re.compile(r"(?P<scheme>\w+://)(?P<credentials>[^@\s/]+)@")


def sanitize_error_message(message: str, limit: int = 1000) -> str:
    safe = _API_KEY_RE.sub("sk_***", str(message))
    safe = _PROXY_CREDENTIAL_RE.sub(r"\g<scheme>***@", safe)
    return safe[:limit]
