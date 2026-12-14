"""Small standard-library client for Ollama's local structured-output API."""

from __future__ import annotations

import json
import logging
import socket
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .errors import AnalysisError, OllamaError, OllamaTimeoutError

LOGGER = logging.getLogger(__name__)


class StructuredGenerator(Protocol):
    def generate(self, prompt: str, schema: dict[str, Any], system: str) -> dict[str, Any]: ...


class OllamaClient:
    def __init__(self, model: str, base_url: str = "http://localhost:11434", timeout: float = 300) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(self, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = Request(
            f"{self.base_url}{path}",
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST" if payload is not None else "GET",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            details = exc.read().decode("utf-8", errors="replace")
            if exc.code == 404 and "model" in details.lower():
                raise OllamaError(
                    f"Ollama model '{self.model}' is not installed. Run: ollama pull {self.model}"
                ) from exc
            raise OllamaError(f"Ollama returned HTTP {exc.code}: {details}") from exc
        except (TimeoutError, socket.timeout) as exc:
            raise OllamaTimeoutError(
                f"Ollama generation timed out after {self.timeout:.0f} seconds."
            ) from exc
        except URLError as exc:
            raise OllamaError(
                f"Cannot reach Ollama at {self.base_url}. Install/start Ollama and retry. ({exc})"
            ) from exc
        except json.JSONDecodeError as exc:
            raise OllamaError("Ollama returned invalid JSON.") from exc

    def ensure_ready(self) -> None:
        payload = self._request("/api/tags")
        installed = {
            str(model.get("name") or model.get("model"))
            for model in payload.get("models", [])
        }
        base_names = {name.removesuffix(":latest") for name in installed}
        requested_base = self.model.removesuffix(":latest")
        if self.model not in installed and requested_base not in base_names:
            raise OllamaError(
                f"Ollama is running, but model '{self.model}' is not installed. "
                f"Run: ollama pull {self.model}"
            )

    def generate(self, prompt: str, schema: dict[str, Any], system: str) -> dict[str, Any]:
        response = self._request(
            "/api/generate",
            {
                "model": self.model,
                "prompt": prompt,
                "system": system,
                "stream": False,
                "think": False,
                "format": schema,
                "options": {"temperature": 0, "num_predict": 768},
            },
        )
        raw = response.get("response")
        if not isinstance(raw, str):
            raise OllamaError("Ollama response did not contain generated text.")
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise AnalysisError("The local model did not return valid structured JSON.") from exc
        if not isinstance(parsed, dict):
            raise AnalysisError("The local model returned an unexpected JSON value.")
        LOGGER.debug("operation=ollama_generate response=%r", parsed)
        return parsed
