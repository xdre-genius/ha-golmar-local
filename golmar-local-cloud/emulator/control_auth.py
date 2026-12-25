"""Optional shared secret for the add-on's HTTP control API (port 8099).

The control API can open the door (/open) and serve the live video
(/stream.ts). When ``control_token`` is set, every request must carry it, as
``Authorization: Bearer <token>``, as an ``X-Golmar-Token`` header, or as a
``token`` query parameter (for stream URLs opened by a media player that cannot
send headers). An empty token keeps the previous, unauthenticated behaviour.
"""

import hmac
from urllib.parse import parse_qs, urlsplit


def _head(request):
    text = request.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace")
    lines = text.split("\r\n")
    parts = lines[0].split(" ") if lines else []
    target = parts[1] if len(parts) >= 2 else ""
    return target, lines[1:]


def request_path(request):
    """Path of the request line, without its query string."""
    target, _ = _head(request)
    return urlsplit(target).path


def request_token(request):
    """Token presented by a raw HTTP request, or an empty string."""
    target, headers = _head(request)
    for line in headers:
        name, _, value = line.partition(":")
        name, value = name.strip().lower(), value.strip()
        if name == "authorization" and value[:7].lower() == "bearer ":
            return value[7:].strip()
        if name == "x-golmar-token":
            return value
    return (parse_qs(urlsplit(target).query).get("token") or [""])[0]


def authorized(request, expected):
    """True when no token is configured, or the request presents the right one."""
    if not expected:
        return True
    given = request_token(request)
    return bool(given) and hmac.compare_digest(given.encode("utf-8"), str(expected).encode("utf-8"))
