from __future__ import annotations

import json

import pytest
import requests

from local_ai_studio.core.errors import (
    ComfyUIRejectedError,
    ComfyUIRequestError,
    ComfyUIUnavailableError,
)
from local_ai_studio.services.comfyui_client import ComfyUIClient


class FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        payload: object = None,
        text: str | None = None,
    ):
        self.status_code = status_code
        self._payload = payload
        if text is None:
            text = json.dumps(payload) if payload is not None else ""
        self.text = text
        self.content = text.encode("utf-8")

    def json(self) -> object:
        if self._payload is None:
            raise ValueError("No JSON payload.")
        return self._payload

    def iter_content(self, chunk_size: int = 1024):
        yield self.content


class FakeSession:
    def __init__(self, responses: list[object]):
        self.responses = list(responses)
        self.calls: list[dict] = []

    def request(self, method: str, url: str, **kwargs):
        self.calls.append({"method": method, "url": url, **kwargs})
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _client(session: FakeSession) -> ComfyUIClient:
    return ComfyUIClient("http://127.0.0.1:8188/", session=session)


def test_submit_prompt_returns_prompt_id() -> None:
    session = FakeSession(
        [FakeResponse(payload={"prompt_id": "abc123", "number": 1, "node_errors": {}})]
    )
    prompt = {"1": {"class_type": "SyntheticNode", "inputs": {}}}

    assert _client(session).submit_prompt(prompt) == "abc123"

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://127.0.0.1:8188/prompt"
    assert call["json"]["prompt"] == prompt
    assert call["json"]["client_id"]


def test_submit_prompt_rejected_exposes_node_errors() -> None:
    node_errors = {"5": {"errors": [{"message": "bad seed"}]}}
    session = FakeSession(
        [
            FakeResponse(
                status_code=400,
                payload={
                    "error": {"message": "Prompt outputs failed validation"},
                    "node_errors": node_errors,
                },
            )
        ]
    )

    with pytest.raises(ComfyUIRejectedError) as info:
        _client(session).submit_prompt({"1": {"class_type": "SyntheticNode"}})

    assert info.value.node_errors == node_errors
    assert "Prompt outputs failed validation" in str(info.value)
    assert "Node errors" in str(info.value)


def test_submit_prompt_without_prompt_id_is_rejected() -> None:
    session = FakeSession([FakeResponse(payload={"node_errors": {"2": "bad"}})])

    with pytest.raises(ComfyUIRejectedError, match="did not return a prompt id"):
        _client(session).submit_prompt({"1": {"class_type": "SyntheticNode"}})


def test_submit_prompt_rejects_empty_prompt() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        _client(FakeSession([])).submit_prompt({})


def test_connection_errors_are_wrapped() -> None:
    session = FakeSession([requests.ConnectionError("refused")])

    with pytest.raises(ComfyUIUnavailableError, match="not reachable"):
        _client(session).get_system_stats()


def test_http_error_raises_request_error() -> None:
    session = FakeSession([FakeResponse(status_code=500, text="boom")])

    with pytest.raises(ComfyUIRequestError, match="HTTP 500"):
        _client(session).get_system_stats()


def test_invalid_json_raises_request_error() -> None:
    session = FakeSession([FakeResponse(text="not json")])

    with pytest.raises(ComfyUIRequestError, match="invalid JSON"):
        _client(session).get_system_stats()


def test_get_history_returns_entry_or_empty() -> None:
    entry = {"outputs": {"7": {"images": []}}}
    session = FakeSession(
        [FakeResponse(payload={"pid": entry}), FakeResponse(payload={})]
    )
    client = _client(session)

    assert client.get_history("pid") == entry
    assert client.get_history("missing") == {}
    assert session.calls[0]["url"].endswith("/history/pid")


def test_interrupt_posts_to_endpoint() -> None:
    session = FakeSession([FakeResponse(payload={})])

    _client(session).interrupt()

    call = session.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "http://127.0.0.1:8188/interrupt"


@pytest.mark.parametrize("url", ["", "   ", "localhost:8188", "ftp://127.0.0.1:8188"])
def test_invalid_url_is_rejected(url: str) -> None:
    with pytest.raises(ValueError):
        ComfyUIClient(url)


def test_download_output_writes_file(tmp_path) -> None:
    session = FakeSession([FakeResponse(text="video-bytes")])
    destination = tmp_path / "clip.mp4"

    result = _client(session).download_output("clip.mp4", "", "output", destination)

    assert result == destination
    assert destination.read_bytes() == b"video-bytes"
    call = session.calls[0]
    assert call["method"] == "GET"
    assert call["url"] == "http://127.0.0.1:8188/view"
    assert call["params"] == {
        "filename": "clip.mp4",
        "subfolder": "",
        "type": "output",
    }
    assert call["stream"] is True


def test_download_output_rejects_empty_file(tmp_path) -> None:
    session = FakeSession([FakeResponse(text="")])
    destination = tmp_path / "clip.mp4"

    with pytest.raises(ComfyUIRequestError, match="empty"):
        _client(session).download_output("clip.mp4", "", "output", destination)

    assert not destination.exists()
    assert not any(tmp_path.iterdir())


def test_download_output_http_error(tmp_path) -> None:
    session = FakeSession([FakeResponse(status_code=404, text="missing")])

    with pytest.raises(ComfyUIRequestError, match="HTTP 404"):
        _client(session).download_output(
            "clip.mp4", "", "output", tmp_path / "clip.mp4"
        )
