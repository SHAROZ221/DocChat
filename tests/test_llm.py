"""Failure-focused unit tests for the Gemini LLM client."""

from types import SimpleNamespace
import pytest
from app.services.llm import GeminiClient


SAMPLE_CHUNKS = [
    {"text": "Titan payload capacity is 1200 kg.", "source": "titan.md", "page": 1, "score": 0.91}
]


def test_missing_api_key_raises_value_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)

    client = GeminiClient(api_key="", api_keys=[])
    with pytest.raises(ValueError, match="Gemini API Key missing"):
        _ = client.current_api_key


def test_generate_answer_no_context_chunks():
    client = GeminiClient(api_key="dummy-key")
    answer = client.generate_answer(question="Anything?", context_chunks=[])
    assert "No relevant document excerpts" in answer


def test_generate_answer_stream_no_context_chunks():
    client = GeminiClient(api_key="dummy-key")
    tokens = list(client.generate_answer_stream(question="Anything?", context_chunks=[]))
    assert len(tokens) == 1
    assert "No relevant document excerpts" in tokens[0]


def test_generate_answer_missing_api_key_returns_error_message(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)

    client = GeminiClient(api_key="", api_keys=[], fallback_models=[])
    answer = client.generate_answer(question="What is the payload?", context_chunks=SAMPLE_CHUNKS)
    assert "Error communicating with Gemini API" in answer
    assert "Gemini API Key missing" in answer


def test_generate_answer_stream_missing_api_key_yields_error_message(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)

    client = GeminiClient(api_key="", api_keys=[], fallback_models=[])
    output = "".join(client.generate_answer_stream(question="What is the payload?", context_chunks=SAMPLE_CHUNKS))
    assert "Error communicating with Gemini API" in output
    assert "Gemini API Key missing" in output


def test_generate_answer_falls_back_on_404(monkeypatch):
    client = GeminiClient(
        api_key="dummy-key",
        model_name="missing-model",
        fallback_models=["backup-model"],
    )
    called_models = []

    class FakeModels:
        def generate_content(self, model, contents, config):
            called_models.append(model)
            if model == "missing-model":
                raise RuntimeError("404 NOT_FOUND")
            return SimpleNamespace(text="Fallback answer [Source: titan.md, Page 1]")

    fake_client = SimpleNamespace(models=FakeModels())
    monkeypatch.setattr(client, "get_client", lambda api_key=None: fake_client)

    answer = client.generate_answer(question="What is the payload?", context_chunks=SAMPLE_CHUNKS)
    assert called_models == ["missing-model", "backup-model"]
    assert "Fallback answer" in answer


def test_rotate_key_cycles_through_pool():
    client = GeminiClient(api_keys=["key-1", "key-2", "key-3"])
    assert client.current_api_key == "key-1"
    assert client.rotate_key() == "key-2"
    assert client.rotate_key() == "key-3"
    assert client.rotate_key() == "key-1"


def test_stream_does_not_retry_after_partial_output(monkeypatch):
    client = GeminiClient(
        api_key="dummy-key",
        model_name="primary-model",
        fallback_models=["backup-model"],
    )
    called_models = []

    class FakeModels:
        def generate_content_stream(self, model, contents, config):
            called_models.append(model)
            yield SimpleNamespace(text="First half ")
            raise RuntimeError("503 UNAVAILABLE")

    fake_client = SimpleNamespace(models=FakeModels())
    monkeypatch.setattr(client, "get_client", lambda api_key=None: fake_client)

    output = "".join(client.generate_answer_stream("Q?", SAMPLE_CHUNKS))
    assert called_models == ["primary-model"]
    assert output.startswith("First half ")
    assert "Stream interrupted" in output
