from __future__ import annotations

import io
import json
from urllib.error import URLError

import pytest

import ai_video_clipper.ollama_client as client_module
from ai_video_clipper.errors import OllamaError
from ai_video_clipper.ollama_client import OllamaClient


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


def test_structured_generation(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_urlopen(request, timeout):
        captured["body"] = json.loads(request.data)
        captured["timeout"] = timeout
        return FakeResponse({"response": '{"candidates": []}', "done": True})

    monkeypatch.setattr(client_module, "urlopen", fake_urlopen)
    client = OllamaClient("qwen3:4b", timeout=12)
    result = client.generate("prompt", {"type": "object"}, "system")
    assert result == {"candidates": []}
    assert captured["body"]["format"] == {"type": "object"}
    assert captured["body"]["options"]["temperature"] == 0
    assert captured["body"]["options"]["num_predict"] == 768
    assert captured["body"]["think"] is False
    assert captured["timeout"] == 12


def test_unreachable_server_has_actionable_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args, **_kwargs):
        raise URLError("connection refused")

    monkeypatch.setattr(client_module, "urlopen", fail)
    with pytest.raises(OllamaError, match="Install/start Ollama"):
        OllamaClient("qwen3:4b").ensure_ready()
