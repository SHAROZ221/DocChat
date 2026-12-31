"""Mocked provider-chain tests; no external LLM APIs are called."""

from types import SimpleNamespace
import logging

from app.services.llm import LLMClient


SAMPLE_CHUNKS = [{"text": "Titan payload capacity is 1200 kg.", "source": "titan.md", "page": 1, "score": 0.91}]


def client(**kwargs):
    return LLMClient(providers="groq,openrouter,gemini", groq_api_key="g", openrouter_api_key="o", gemini_api_key="", **kwargs)


def test_groq_success(monkeypatch):
    llm = client()
    called = []

    def complete(provider, model, messages, stream=False):
        called.append((provider, model, messages))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Grounded answer"))])

    monkeypatch.setattr(llm, "_openai_complete", complete)
    assert llm.generate_answer("Q?", SAMPLE_CHUNKS) == "Grounded answer"
    assert llm.last_provider == "groq"
    assert llm.last_model == "qwen/qwen3.8-27b"
    assert called[0][2][0]["role"] == "system"


def test_groq_failure_openrouter_answers(monkeypatch):
    llm = client()
    called = []

    def complete(provider, model, messages, stream=False):
        called.append((provider, model))
        if provider == "groq":
            raise RuntimeError("503 service unavailable")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Router answer"))])

    monkeypatch.setattr(llm, "_openai_complete", complete)
    assert llm.generate_answer("Q?", SAMPLE_CHUNKS) == "Router answer"
    assert called == [("groq", "qwen/qwen3.8-27b"), ("openrouter", "z-ai/glm-5.3:free")]
    assert llm.last_provider == "openrouter"


def test_all_providers_fail_returns_error(monkeypatch):
    llm = client(openrouter_models="z-ai/glm-5.3:free,openrouter/free")
    calls = []

    def complete(provider, model, messages, stream=False):
        calls.append((provider, model))
        raise TimeoutError("timed out")

    monkeypatch.setattr(llm, "_openai_complete", complete)
    answer = llm.generate_answer("Q?", SAMPLE_CHUNKS)
    assert answer.startswith("Error communicating with LLM providers:")
    assert len(calls) == 3
    assert llm.last_provider is None


def test_provider_without_key_is_skipped(monkeypatch):
    llm = LLMClient(providers="groq,openrouter,gemini", groq_api_key="", openrouter_api_key="o", gemini_api_key="")
    called = []

    def complete(provider, model, messages, stream=False):
        called.append(provider)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Router answer"))])

    monkeypatch.setattr(llm, "_openai_complete", complete)
    assert llm.generate_answer("Q?", SAMPLE_CHUNKS) == "Router answer"
    assert called == ["openrouter"]


def test_stream_failure_after_text_does_not_switch(monkeypatch):
    llm = client()
    called = []

    def complete(provider, model, messages, stream=False):
        called.append(provider)

        def chunks():
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="First half"))])
            raise RuntimeError("503 unavailable")

        return chunks()

    monkeypatch.setattr(llm, "_openai_complete", complete)
    output = "".join(llm.generate_answer_stream("Q?", SAMPLE_CHUNKS))
    assert output == "First half"
    assert called == ["groq"]
    assert llm.last_error.startswith("Stream interrupted")


def test_stream_preserves_whitespace_between_chunks(monkeypatch):
    llm = client()

    def complete(provider, model, messages, stream=False):
        return iter([
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="Hello "))]),
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="world"))]),
        ])

    monkeypatch.setattr(llm, "_openai_complete", complete)
    assert "".join(llm.generate_answer_stream("Q?", SAMPLE_CHUNKS)) == "Hello world"


def test_empty_reply_fails_over_and_thinking_is_removed(monkeypatch):
    llm = client()
    called = []

    def complete(provider, model, messages, stream=False):
        called.append(provider)
        text = "" if provider == "groq" else "Visible <think>private reasoning</think> answer"
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))])

    monkeypatch.setattr(llm, "_openai_complete", complete)
    assert llm.generate_answer("Q?", SAMPLE_CHUNKS) == "Visible  answer"
    assert called == ["groq", "openrouter"]


def test_failure_log_includes_metadata_but_redacts_key_and_document(caplog):
    secret = "gsk_test_mock_secret"
    private_document_text = "confidential synthetic passage"
    llm = LLMClient(providers="groq", groq_api_key=secret)
    error = RuntimeError(f"503 provider detail echoed {secret} and {private_document_text}")

    with caplog.at_level(logging.WARNING):
        llm._log_failure("groq", "qwen/qwen3.8-27b", error, [private_document_text])

    assert "RuntimeError" in caplog.text
    assert "status=503" in caplog.text
    assert "provider detail echoed" in caplog.text
    assert secret not in caplog.text
    assert private_document_text not in caplog.text


def test_gemini_model_default_and_env_override(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    assert LLMClient(providers="gemini", gemini_api_key="g").gemini_model == "gemini-3.5-flash-lite"
    monkeypatch.setenv("GEMINI_MODEL", "custom-gemini-model")
    assert LLMClient(providers="gemini", gemini_api_key="g").gemini_model == "custom-gemini-model"
