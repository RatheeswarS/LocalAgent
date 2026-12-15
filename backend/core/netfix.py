"""Prefer IPv4 when connecting. On this network IPv6 addresses resolve but never connect, so every
connection (Gmail IMAP/SMTP, web search, weather) first waited ~20 s for IPv6 to time out. Python tries
addresses in the order getaddrinfo returns them; this puts IPv4 first and keeps IPv6 as a fallback.
APPU_PREFER_IPV4=off turns it off."""
import os
import socket

_original = socket.getaddrinfo


def _ipv4_first(*args, **kwargs):
    results = _original(*args, **kwargs)
    return sorted(results, key=lambda item: item[0] != socket.AF_INET)


def prefer_ipv4() -> None:
    if os.getenv("APPU_PREFER_IPV4", "on").strip().lower() in {"off", "0", "false", "no"}:
        return
    if socket.getaddrinfo is _original:
        socket.getaddrinfo = _ipv4_first
