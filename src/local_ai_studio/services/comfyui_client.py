from __future__ import annotations

import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests

from local_ai_studio.core.errors import (
    ComfyUIRejectedError,
    ComfyUIRequestError,
    ComfyUIUnavailableError,
)


class ComfyUIClient:
    def __init__(
        self,
        base_url: str,
        *,
        session: requests.Session | None = None,
        timeout: float = 10.0,
    ):
        if not base_url or not base_url.strip():
            raise ValueError("ComfyUI URL is empty.")
        self.base_url = base_url.strip().rstrip("/")
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"Invalid ComfyUI URL: {base_url!r}")
        self.timeout = timeout
        self.session = session or requests.Session()
        self.log = logging.getLogger(__name__)

    def test_connection(self) -> dict[str, Any]:
        return self.get_system_stats()

    def get_system_stats(self) -> dict[str, Any]:
        return self._request("GET", "/system_stats")

    def get_queue(self) -> dict[str, Any]:
        return self._request("GET", "/queue")

    def get_history(self, prompt_id: str) -> dict[str, Any]:
        encoded = quote(prompt_id, safe="")
        data = self._request("GET", f"/history/{encoded}")
        if not isinstance(data, dict):
            raise ComfyUIRequestError("ComfyUI returned an unexpected history response.")
        entry = data.get(prompt_id)
        return entry if isinstance(entry, dict) else {}

    def submit_prompt(self, prompt: dict[str, Any], client_id: str | None = None) -> str:
        if not isinstance(prompt, dict) or not prompt:
            raise ValueError("Workflow prompt must be a non-empty object.")
        effective_client_id = client_id or uuid.uuid4().hex
        payload = {"prompt": prompt, "client_id": effective_client_id}
        response = self._send(
            "POST",
            "/prompt",
            json_body=payload,
            timeout=max(self.timeout, 30.0),
        )
        if response.status_code >= 400:
            details = self._try_json(response)
            node_errors = details.get("node_errors") if isinstance(details, dict) else None
            error_info = details.get("error") if isinstance(details, dict) else None
            message = f"ComfyUI rejected the workflow (HTTP {response.status_code})."
            if isinstance(error_info, dict) and error_info.get("message"):
                message += f" {error_info['message']}"
            elif isinstance(error_info, str):
                message += f" {error_info}"
            if node_errors:
                message += f" Node errors: {json.dumps(node_errors, ensure_ascii=False)[:1500]}"
            raise ComfyUIRejectedError(
                message,
                node_errors=node_errors,
                technical_details=details if details is not None else self._error_text(response),
            )
        data = self._parse_json(response, "/prompt")
        prompt_id = data.get("prompt_id") if isinstance(data, dict) else None
        if not prompt_id:
            node_errors = data.get("node_errors") if isinstance(data, dict) else None
            raise ComfyUIRejectedError(
                "ComfyUI did not return a prompt id; the workflow was rejected.",
                node_errors=node_errors,
                technical_details=data,
            )
        return str(prompt_id)

    def interrupt(self) -> None:
        self._request("POST", "/interrupt", json_body={})

    def download_output(
        self,
        filename: str,
        subfolder: str,
        file_type: str,
        destination: Path,
    ) -> Path:
        if not filename or not filename.strip():
            raise ValueError("ComfyUI output filename is empty.")
        destination = Path(destination)
        params = {
            "filename": filename,
            "subfolder": subfolder or "",
            "type": file_type or "output",
        }
        response = self._send(
            "GET",
            "/view",
            params=params,
            timeout=max(self.timeout, 60.0),
            stream=True,
        )
        if response.status_code >= 400:
            raise ComfyUIRequestError(
                f"ComfyUI could not return {filename!r} (HTTP {response.status_code}): "
                f"{self._error_text(response)}"
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(
            f".{destination.name}.{uuid.uuid4().hex}.part"
        )
        size = 0
        try:
            with temporary.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    handle.write(chunk)
                    size += len(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            if size <= 0:
                raise ComfyUIRequestError(
                    f"ComfyUI returned an empty output file for {filename!r}."
                )
            os.replace(temporary, destination)
        except requests.RequestException as exc:
            temporary.unlink(missing_ok=True)
            raise ComfyUIUnavailableError(
                f"ComfyUI connection failed while downloading {filename!r}: {exc}"
            ) from exc
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
        return destination

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        response = self._send(method, path, json_body=json_body, timeout=timeout)
        if response.status_code >= 400:
            raise ComfyUIRequestError(
                f"ComfyUI returned HTTP {response.status_code} for {path}: "
                f"{self._error_text(response)}"
            )
        return self._parse_json(response, path)

    def _send(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        timeout: float | None = None,
        params: dict[str, Any] | None = None,
        stream: bool = False,
    ) -> requests.Response:
        url = f"{self.base_url}{path}"
        try:
            return self.session.request(
                method,
                url,
                json=json_body,
                params=params,
                timeout=self.timeout if timeout is None else timeout,
                stream=stream,
            )
        except requests.RequestException as exc:
            raise ComfyUIUnavailableError(
                f"ComfyUI is not reachable at {self.base_url}. Start ComfyUI and check the "
                f"configured URL. ({exc})"
            ) from exc

    def _parse_json(self, response: requests.Response, path: str) -> dict[str, Any]:
        if not response.content:
            return {}
        try:
            data = response.json()
        except ValueError as exc:
            raise ComfyUIRequestError(
                f"ComfyUI returned invalid JSON for {path}: {self._error_text(response)}"
            ) from exc
        if not isinstance(data, dict):
            raise ComfyUIRequestError(f"ComfyUI returned an unexpected response for {path}.")
        return data

    @staticmethod
    def _try_json(response: requests.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            return None

    @staticmethod
    def _error_text(response: requests.Response) -> str:
        text = (response.text or "").strip()
        return text[:2000] if text else "(empty response)"
