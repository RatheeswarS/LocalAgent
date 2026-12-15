"""Browser tools work in the user's own Chrome through the extension bridge; without it they never open
Appu's separate window unless APPU_SEPARATE_BROWSER=on."""
import asyncio
import json
import threading

from backend.tools import chrome_bridge
from backend.tools.browser_tools import BrowserController
from backend.tools.chrome_bridge import ChromeBridge


class FakeSocket:
    """Answers every request the way the extension would."""

    def __init__(self, bridge, answer):
        self.bridge, self.answer, self.sent = bridge, answer, []

    async def send_text(self, text):
        message = json.loads(text)
        self.sent.append(message)
        threading.Timer(0.01, lambda: self.bridge.deliver({"id": message["id"], "result": self.answer(message)})).start()


def run_loop():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    return loop


def test_calls_go_to_the_extension_and_come_back():
    bridge = ChromeBridge()
    socket = FakeSocket(bridge, lambda m: {"status": "success", "echo": m["params"]})
    bridge.attach(socket, run_loop(), "1.0.0")
    browser = BrowserController(bridge=bridge)
    assert browser.click_text("Mum") == {"status": "success", "echo": {"text": "Mum"}}
    assert browser.read_page()["status"] == "success"
    assert [m["action"] for m in socket.sent] == ["click_text", "read_page"]
    bridge.detach(socket)
    assert not bridge.connected()


def test_without_extension_reading_explains_setup_and_never_opens_a_separate_window(monkeypatch):
    browser = BrowserController(bridge=ChromeBridge())
    monkeypatch.setattr(browser, "_call", lambda job, timeout=60: (_ for _ in ()).throw(AssertionError("separate window")))
    result = browser.read_page()
    assert result["status"] == "error" and "chrome_extension" in result["message"]
    opened = []
    monkeypatch.setattr("backend.tools.system_tools.open_url", lambda url: opened.append(url) or {"status": "success"})
    assert browser.browser_open("youtube.com")["status"] == "success" and opened == ["https://youtube.com"]


def test_separate_browser_only_when_allowed(monkeypatch):
    monkeypatch.setenv("APPU_SEPARATE_BROWSER", "on")
    browser = BrowserController(bridge=ChromeBridge())
    monkeypatch.setattr(browser, "_call", lambda job, timeout=60: {"status": "success", "from": "playwright"})
    assert browser.read_page()["from"] == "playwright"


def test_disconnect_fails_waiting_calls():
    bridge = ChromeBridge()

    class Silent:
        async def send_text(self, text):
            pass

    socket = Silent()
    bridge.attach(socket, run_loop())
    threading.Timer(0.2, lambda: bridge.detach(socket)).start()
    assert "disconnected" in bridge.call("read_page", timeout=5)["message"]


def test_websocket_requires_extension_origin_and_key(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import pytest
    from starlette.websockets import WebSocketDisconnect

    monkeypatch.setattr(chrome_bridge.json_store, "DATA_DIR", tmp_path)
    monkeypatch.setattr(chrome_bridge, "_bridge", ChromeBridge())
    monkeypatch.setattr(chrome_bridge, "EXTENSION_DIR", tmp_path)
    chrome_bridge.write_extension_config(8000)
    assert chrome_bridge.bridge_key() in (tmp_path / "config.js").read_text()

    import backend.server as server
    app = FastAPI()
    app.add_api_websocket_route("/extension/ws", server.chrome_extension_socket)
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect):  # A website (any non-extension origin) is refused
        with client.websocket_connect("/extension/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_text()
    with client.websocket_connect("/extension/ws", headers={"origin": "chrome-extension://abc"}) as ws:
        ws.send_text(json.dumps({"type": "hello", "key": "wrong"}))
        with pytest.raises(WebSocketDisconnect):
            ws.receive_text()
    assert not chrome_bridge.shared().connected()
    with client.websocket_connect("/extension/ws", headers={"origin": "chrome-extension://abc"}) as ws:
        ws.send_text(json.dumps({"type": "hello", "key": chrome_bridge.bridge_key(), "version": "1.0.0"}))
        ws.send_text(json.dumps({"type": "ping"}))
        for _ in range(50):
            if chrome_bridge.shared().connected():
                break
            threading.Event().wait(0.02)
        assert chrome_bridge.shared().connected()
