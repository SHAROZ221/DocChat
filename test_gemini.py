"""Gemini transport configuration test; does not make network requests."""

from types import SimpleNamespace

import pytest

from app.services import llm as llm_module
from app.services.llm import LLMClient


def test_gemini_client_has_timeout_and_no_retry_chain(monkeypatch):
    if llm_module.genai is None:
        pytest.skip("google-genai is not installed")

    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace()

    monkeypatch.setattr(llm_module.genai, "Client", fake_client)
    llm = LLMClient(providers="gemini", gemini_api_key="mock-key", timeout=7)
    llm._client("gemini")

    assert captured["http_options"].timeout == 7000
    assert captured["http_options"].retry_options.attempts == 1
