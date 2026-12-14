"""Private owner links and signed browser sessions for the Railway studio.

The reusable owner capability lives in a URL fragment. Only the opening page
reads it, removes it from browser history and posts it to the same origin.
Neither the link nor the signing key belongs in Streamlit state or logs.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import urlsplit

COOKIE = "__Host-silver-session"
TTL = 90 * 86400
_SECRET = "SILVER_SCREEN_ACCESS_SECRET"
_OPEN = re.compile(r"/open(?:/(renders/fc-[0-9A-Z]{26}|desk|dance(?:/(?:test|saved))?))?")
_PRIVATE = {"Cache-Control": "private, no-store", "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY"}


def take_key():
    key = os.environ.pop(_SECRET, "")
    if not re.fullmatch(r"[a-fA-F0-9]{64}", key):
        raise RuntimeError("Configure the Railway studio access secret with 32 random bytes in hex.")
    return bytes.fromhex(key)


def _mac(key, value):
    return hmac.new(key, value.encode("ascii"), hashlib.sha256).hexdigest()


def owner_link(key, origin):
    url = urlsplit(origin)
    if (url.scheme != "https" or not url.hostname or url.username is not None or
            url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Use the studio HTTPS origin.")
    return origin.rstrip("/") + "/open#" + _mac(key, "silver-screen/owner/v1")


class StudioAccess:
    def __init__(self, app, key):
        if len(key) != 32:
            raise ValueError("Missing studio signing key.")
        self.app = app
        self.key = key

    def _issue(self):
        value = f"{int(time.time()) + TTL}.{secrets.token_hex(16)}"
        return value + "." + _mac(self.key, "session/" + value)

    def _valid(self, cookie):
        if not re.fullmatch(r"[0-9]{10}\.[0-9a-f]{32}\.[0-9a-f]{64}", cookie):
            return False
        value, tag = cookie.rsplit(".", 1)
        return (hmac.compare_digest(tag, _mac(self.key, "session/" + value))
                and time.time() < int(value.split(".")[0]))

    async def __call__(self, scope, receive, send):
        from starlette.requests import HTTPConnection
        from starlette.responses import Response

        kind = scope["type"]
        if kind not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        conn = HTTPConnection(scope)
        method, path = scope.get("method"), scope["path"]
        origin = conn.headers.get("origin")
        same_origin = origin == "https://" + conn.headers.get("host", "")
        valid = self._valid(conn.cookies.get(COOKIE, ""))
        if kind == "websocket":
            if not (same_origin and valid):
                return await send({"type": "websocket.close", "code": 1008})
        elif method in ("GET", "HEAD") and path == "/_stcore/health":
            return await self.app(scope, receive, send)
        elif method == "POST" and path in ("/open", "/sign-out"):
            response = Response(status_code=403, headers=_PRIVATE)
            if same_origin:
                if path == "/sign-out":
                    response.status_code = 204
                    response.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
                else:
                    token = conn.headers.get("x-silver-link", "")
                    if re.fullmatch(r"[0-9a-f]{64}", token) and hmac.compare_digest(
                            token, _mac(self.key, "silver-screen/owner/v1")):
                        response.status_code = 204
                        response.set_cookie(COOKIE, self._issue(), max_age=TTL, secure=True,
                                            httponly=True, path="/", samesite="lax")
            return await response(scope, receive, send)
        elif method in ("GET", "HEAD") and (match := _OPEN.fullmatch(path)):
            route = match.group(1) or ""
            target = {"dance/test": "dance?view=test", "dance/saved": "dance?view=saved"}.get(route, route)
            return await _landing(target, valid)(scope, receive, send)
        elif not valid:
            if method == "GET" and "text/html" in conn.headers.get("accept", ""):
                return await _landing(None, False)(scope, receive, send)
            return await Response(status_code=403, headers=_PRIVATE)(scope, receive, send)
        elif method not in ("GET", "HEAD") and origin and not same_origin:
            return await Response(status_code=403, headers=_PRIVATE)(scope, receive, send)

        # Keep the session out of app code, but retain the Streamlit XSRF cookie.
        headers = []
        for name, value in scope["headers"]:
            if name.lower() in (b"authorization", b"x-silver-link"):
                continue
            if name.lower() == b"cookie":
                value = b"; ".join(item.strip() for item in value.split(b";")
                                   if item.strip().split(b"=", 1)[0] != COOKIE.encode())
            headers.append((name, value))
        return await self.app(dict(scope, headers=headers), receive, send)


def _landing(target, valid):
    from starlette.responses import HTMLResponse
    nonce = secrets.token_hex(16)
    headers = dict(_PRIVATE)
    headers["Content-Security-Policy"] = (
        f"default-src 'none'; connect-src 'self'; style-src 'nonce-{nonce}'; "
        f"script-src 'nonce-{nonce}'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
    )
    script = ""
    message = "Open your private Silver Screen link on this device to continue."
    if target is not None:
        message = "Opening your studio…"
        # target is restricted by _OPEN to known routes, never an external URL.
        script = f"""<script nonce="{nonce}">
        (async () => {{
          const token = location.hash.slice(1);
          history.replaceState(null, "", location.pathname);
          const message = document.getElementById("message");
          if (!token && {str(valid).lower()}) return location.replace("/{target}");
          try {{
            if (!/^[0-9a-f]{{64}}$/.test(token)) throw new Error();
            const result = await fetch("/open", {{method: "POST", credentials: "same-origin",
              cache: "no-store", redirect: "error", headers: {{"X-Silver-Link":token}}}});
            if (result.status !== 204) throw new Error();
            location.replace("/{target}");
          }} catch {{
            message.textContent = "Reopen the original private link from your Silver Screen access card in Safari.";
          }}
        }})();
        </script>"""
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Silver Screen</title><style nonce="{nonce}">
    body{{background:#0f1520;color:#fff8eb;font:18px/1.5 system-ui;margin:0;display:grid;
          min-height:90vh;place-items:center}}main{{max-width:23rem;padding:26px}}
    small{{color:#ffc475;font:bold 12px system-ui;letter-spacing:2px}}h1{{margin:.3em 0}}
    p{{color:#d7dce4}}</style></head><body><main><small>PRIVATE STUDIO</small>
    <h1>Silver Screen</h1><p id="message" role="status">{message}</p></main>{script}</body></html>""",
                        status_code=200 if target is not None else 403, headers=headers)


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 2:
        raise SystemExit("Supply the HTTPS origin. Keep the printed owner link private.")
    print(owner_link(take_key(), sys.argv[1]))
