"""Passwordless access on the shared HTTPS origin, including Streamlit sockets."""
import secrets

import pytest

pytest.importorskip("starlette")
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from silver_screen import studio_access as access

ORIGIN = "https://owner.example"
KEY = secrets.token_bytes(32)


async def backend(scope, receive, send):
    assert b"authorization" not in dict(scope["headers"])
    assert b"x-silver-link" not in dict(scope["headers"])
    assert access.COOKIE.encode() not in dict(scope["headers"]).get(b"cookie", b"")
    if scope["type"] == "websocket":
        await receive()
        await send({"type": "websocket.accept"})
        await send({"type": "websocket.close", "code": 1000})
    else:
        await PlainTextResponse("authorized")(scope, receive, send)


def connect(client):
    token = access.owner_link(KEY, ORIGIN).split("#")[1]
    return client.post("/open", headers={"Origin": ORIGIN, "X-Silver-Link": token})


def test_private_pages_and_media_no_browser_password_prompt():
    client = TestClient(access.StudioAccess(backend, KEY), base_url=ORIGIN)
    assert client.get("/_stcore/health").status_code == 200
    for path in ["/", "/dance", "/media/test.mp4", "/renders/example/media", "/_stcore/stream"]:
        r = client.get(path, headers={"accept": "text/html", "authorization": "Basic dummy"})
        assert r.status_code == 403
        assert "www-authenticate" not in r.headers
        assert "no-store" in r.headers["cache-control"]
    assert client.get("/open").status_code == 200
    assert client.get("/open/dance").status_code == 200
    assert client.get("/open//outside.example").status_code == 403
    assert client.get("/open/renders/fc-" + "1"*26).status_code == 200
    assert client.post("/_stcore/health").status_code == 403


def test_private_link_session_and_logout(monkeypatch):
    client = TestClient(access.StudioAccess(backend, KEY), base_url=ORIGIN)
    link = access.owner_link(KEY, ORIGIN)
    token = link.split("#")[1]
    assert link.startswith(ORIGIN+"/open#") and token not in client.get(link).text
    assert client.post("/open", headers={"Origin": ORIGIN, "X-Silver-Link": "0"*64}).status_code == 403
    assert client.post("/open", headers={"Origin": "https://other.example", "X-Silver-Link": token}).status_code == 403
    response = connect(client)
    assert response.status_code == 204
    cookie = response.headers["set-cookie"].lower()
    assert all(flag in cookie for flag in ("httponly", "secure", "samesite=lax", "path=/"))
    assert token not in cookie
    assert client.get("/dance", headers={"authorization": "Basic dummy"}).text == "authorized"
    assert client.get("/renders/example/media", headers={"Range": "bytes=1-20"}).status_code == 200
    assert client.post("/sign-out", headers={"origin": "https://other.example"}).status_code == 403
    assert client.post("/sign-out", headers={"origin": ORIGIN}).status_code == 204
    assert client.get("/dance").status_code == 403
    connect(client)
    now = access.time.time()
    monkeypatch.setattr(access.time, "time", lambda: now + access.TTL + 10)
    assert client.get("/dance").status_code == 403


def test_session_rotation_and_websocket_origin():
    client = TestClient(access.StudioAccess(backend, KEY), base_url=ORIGIN)
    url = "wss://owner.example/_stcore/stream"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(url, headers={"origin": ORIGIN}):
            pass
    connect(client)
    with client.websocket_connect(url, headers={"origin": ORIGIN}):
        pass
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(url, headers={"origin": "https://other.example"}):
            pass
    session = client.cookies[access.COOKIE]
    assert not access.StudioAccess(backend, secrets.token_bytes(32))._valid(session)
    assert not access.StudioAccess(backend, KEY)._valid(session[:-2]+"XX")


def test_missing_signing_key_fails_closed(monkeypatch):
    monkeypatch.delenv("SILVER_SCREEN_ACCESS_SECRET", raising=False)
    with pytest.raises(RuntimeError):
        access.take_key()
    with pytest.raises(ValueError):
        access.owner_link(KEY, "http://owner.example")


def test_private_card_shortcuts_only_target_the_approved_pages():
    client = TestClient(access.StudioAccess(backend, KEY), base_url=ORIGIN)
    for route, target in (("desk","desk"), ("dance/test","dance?view=test"), ("dance/saved","dance?view=saved")):
        r = client.get("/open/"+route)
        assert r.status_code == 200 and f'location.replace("/{target}")' in r.text
        assert "set-cookie" not in r.headers
        assert client.get("/"+target).status_code == 403
    assert client.get("/open/dance/freeform").status_code == 403
    assert client.get("/open/desk/other").status_code == 403
    assert connect(client).status_code == 204
    assert client.get("/dance?view=test").text == "authorized"
