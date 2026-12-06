from __future__ import annotations

import json

import pytest
import websocket

from local_ai_studio.core.errors import ComfyUIUnavailableError
from local_ai_studio.services.comfyui_ws import (
    ComfyUIEventStream,
    build_ws_url,
)


class FakeConnection:
    def __init__(self, messages: list[object]):
        self.messages = list(messages)
        self.closed = False

    def recv(self):
        item = self.messages.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed = True


def _stream(messages: list[object]):
    connection = FakeConnection(messages)
    captured: dict = {}

    def factory(url: str, timeout: float):
        captured["url"] = url
        captured["timeout"] = timeout
        return connection

    stream = ComfyUIEventStream(
        "http://127.0.0.1:8188",
        "abc123",
        timeout=0.5,
        connection_factory=factory,
    )
    return stream, connection, captured


def test_build_ws_url() -> None:
    assert (
        build_ws_url("http://127.0.0.1:8188", "abc")
        == "ws://127.0.0.1:8188/ws?clientId=abc"
    )
    assert (
        build_ws_url("https://comfy.example.com/", "abc")
        == "wss://comfy.example.com/ws?clientId=abc"
    )


def test_event_stream_parses_messages_and_skips_invalid() -> None:
    stream, connection, captured = _stream(
        [
            json.dumps({"type": "status", "data": {}}),
            b"binary",
            "not-json",
            json.dumps([1, 2]),
            websocket.WebSocketTimeoutException("timeout"),
        ]
    )

    stream.connect()

    assert captured["url"] == "ws://127.0.0.1:8188/ws?clientId=abc123"
    assert captured["timeout"] == 0.5
    assert stream.recv() == {"type": "status", "data": {}}
    assert stream.recv() is None
    assert stream.recv() is None
    assert stream.recv() is None
    assert stream.recv() is None
    assert connection.closed is False


def test_event_stream_connect_failure() -> None:
    def factory(url: str, timeout: float):
        raise websocket.WebSocketException("refused")

    stream = ComfyUIEventStream(
        "http://127.0.0.1:8188",
        "abc",
        connection_factory=factory,
    )

    with pytest.raises(ComfyUIUnavailableError, match="Could not open"):
        stream.connect()


def test_event_stream_recv_failure() -> None:
    stream, _, _ = _stream([OSError("broken")])
    stream.connect()

    with pytest.raises(ComfyUIUnavailableError, match="WebSocket failed"):
        stream.recv()


def test_event_stream_close_is_safe() -> None:
    stream, connection, _ = _stream([])

    stream.close()
    stream.connect()
    stream.close()
    assert connection.closed is True
    assert stream.recv() is None
    stream.close()


def test_event_stream_connect_is_idempotent() -> None:
    calls = 0

    def factory(url: str, timeout: float):
        nonlocal calls
        calls += 1
        return FakeConnection([])

    stream = ComfyUIEventStream(
        "http://127.0.0.1:8188",
        "abc",
        connection_factory=factory,
    )

    stream.connect()
    stream.connect()

    assert calls == 1


def test_event_stream_context_manager() -> None:
    stream, connection, _ = _stream([])

    with stream as active:
        assert active is stream

    assert connection.closed is True
