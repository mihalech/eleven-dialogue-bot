from __future__ import annotations

from urllib.parse import quote, urlsplit, urlunsplit


def normalize_proxy_url(proxy: str) -> str:
    proxy = proxy.strip()

    if not proxy:
        raise ValueError("Пустая строка прокси.")

    if proxy.startswith(("socks5://", "socks5h://", "socks4://", "http://", "https://")):
        return proxy

    parts = proxy.split(":")
    if len(parts) == 4:
        host, port, username, password = parts
        return f"socks5://{quote(username)}:{quote(password)}@{host}:{port}"

    return f"socks5://{proxy}"


def mask_proxy(proxy_url: str | None) -> str:
    if not proxy_url:
        return "без прокси"

    try:
        parsed = urlsplit(proxy_url)
        netloc = parsed.netloc

        if "@" in netloc:
            netloc = "***@" + netloc.split("@", 1)[1]

        return urlunsplit((parsed.scheme, netloc, "", "", ""))
    except Exception:
        return "***proxy***"


def build_requests_proxies(proxy_url: str | None) -> dict[str, str | None]:
    if not proxy_url:
        return {
            "http": None,
            "https": None,
        }

    return {
        "http": proxy_url,
        "https": proxy_url,
    }
