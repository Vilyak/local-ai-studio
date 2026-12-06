from __future__ import annotations

import contextlib
import json
import logging
from urllib.parse import urlencode, urlsplit, urlunsplit

import websocket

from local_ai_studio.core.errors import ComfyUIUnavailableError


def build_ws_url(base_url: str, client_id: str) -> str:
    parts = urlsplit(base_url)
    scheme = "wss" if parts.scheme == "https" else "ws"
    path = parts.path.rstrip("/") + "/ws"
    query = urlencode({"clientId": client_id})
    return urlunsplit((scheme, parts.netloc, path, query, ""))


class ComfyUIEventStream:
    def __init__(
        self,
        base_url: str,
        client_id: str,
        *,
        timeout: float = 1.0,
        connection_factory=None,
    ):
        self.url = build_ws_url(base_url, client_id)
        self.timeout = timeout
        self._connection_factory = connection_factory or (
            lambda url, timeout: websocket.create_connection(url, timeout=timeout)
        )
        self._connection = None
        self.log = logging.getLogger(__name__)

    def connect(self) -> None:
        if self._connection is not None:
            return
        try:
            self._connection = self._connection_factory(self.url, self.timeout)
        except (websocket.WebSocketException, OSError) as exc:
            raise ComfyUIUnavailableError(
                f"Could not open the ComfyUI WebSocket at {self.url}: {exc}"
            ) from exc

    def recv(self) -> dict | None:
        if self._connection is None:
            return None
        try:
            raw = self._connection.recv()
        except websocket.WebSocketTimeoutException:
            return None
        except (websocket.WebSocketException, OSError) as exc:
            raise ComfyUIUnavailableError(
                f"ComfyUI WebSocket failed: {exc}"
            ) from exc
        if isinstance(raw, bytes):
            return None
        try:
            data = json.loads(raw)
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def close(self) -> None:
        if self._connection is None:
            return
        with contextlib.suppress(Exception):
            self._connection.close()
        self._connection = None

    def __enter__(self) -> ComfyUIEventStream:
        self.connect()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
