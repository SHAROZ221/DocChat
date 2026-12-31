"""Provider failover and shared RAG prompt handling for answer generation."""

import logging
import os
import re
from typing import Any, Dict, Iterator, List, Optional

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None

try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None

logger = logging.getLogger(__name__)


class LLMClient:
    """Try configured providers in order, with bounded requests and shared prompts."""

    DEFAULT_GROQ_MODEL = "qwen/qwen3.8-27b"
    DEFAULT_OPENROUTER_MODELS = ["z-ai/glm-5.3:free", "openrouter/free"]
    GEMINI_MODEL = "gemini-3.5-flash-lite"
    SYSTEM_PROMPT = """You are DocChat, an intelligent and precise document Q&A assistant.
Your goal is to answer the user's question accurately using ONLY the provided document context excerpts.

Rules:
1. Grounding: Rely strictly on the provided Document Context. Do not invent, speculate, or extrapolate facts outside the context.
2. Unanswerable Questions: If the context does not contain sufficient information to answer the question, clearly state:
   "I couldn't find information about that in the uploaded documents."
3. Citations: When answering from the context, always cite the source documents and page numbers (e.g. `[Source: document.pdf, Page 2]`).
4. Conversation Flow: Use the chat history to understand follow-up questions and pronouns, while ensuring factual answers are supported by the context.
5. Clarity: Be concise, structured, and easy to read.
6. Do not include private reasoning, chain-of-thought, or thinking text in the answer."""
    THINKING_BLOCK = re.compile(r"<(?:think|thinking|analysis)>.*?</(?:think|thinking|analysis)>", re.I | re.S)

    def __init__(self, providers=None, groq_api_key=None, groq_model=None,
                 openrouter_api_key=None, openrouter_models=None, gemini_api_key=None,
                 timeout=None, api_key=None, api_keys=None, model_name=None,
                 fallback_models=None):
        raw_providers = os.getenv("LLM_PROVIDERS", "groq,openrouter,gemini") if providers is None else providers
        if isinstance(raw_providers, str):
            raw_providers = raw_providers.split(",")
        self.providers = [p.strip().lower() for p in raw_providers if p.strip()]
        self.groq_api_key = os.getenv("GROQ_API_KEY", "") if groq_api_key is None else groq_api_key
        self.groq_model = groq_model or os.getenv("GROQ_MODEL", self.DEFAULT_GROQ_MODEL)
        self.openrouter_api_key = os.getenv("OPENROUTER_API_KEY", "") if openrouter_api_key is None else openrouter_api_key
        raw_models = openrouter_models if openrouter_models is not None else os.getenv("OPENROUTER_MODELS", ",".join(self.DEFAULT_OPENROUTER_MODELS))
        if isinstance(raw_models, str):
            raw_models = raw_models.split(",")
        self.openrouter_models = [m.strip() for m in raw_models if m.strip()]
        if gemini_api_key is None and (api_keys is not None or api_key is not None):
            gemini_api_key = (api_keys[0] if api_keys else "") if api_keys is not None else api_key
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "") if gemini_api_key is None else gemini_api_key
        self.gemini_model = model_name or os.getenv("GEMINI_MODEL", self.GEMINI_MODEL)
        self.timeout = float(timeout if timeout is not None else os.getenv("LLM_TIMEOUT", "20"))
        self.last_provider = None
        self.last_model = None
        self.last_error = None
        self._clients = {}

    def _build_user_content(self, question, context_chunks, chat_history=None):
        context_blocks = []
        for i, chunk in enumerate(context_chunks, 1):
            context_blocks.append(
                f"--- Excerpt {i} [File: {chunk.get('source', 'Unknown document')} | Page: {chunk.get('page', '1')} | Relevance: {chunk.get('score', 0.0):.2f}] ---\n{chunk.get('text', '').strip()}"
            )
        history = []
        for turn in (chat_history or [])[-5:]:
            history.extend([f"User: {turn.get('question', '')}", f"Assistant: {turn.get('answer', '')}"])
        return f"""### DOCUMENT CONTEXT EXCERPTS:
{'\n\n'.join(context_blocks)}

### RECENT CHAT HISTORY:
{'\n'.join(history) if history else '(No prior conversation)'}

### USER QUESTION:
{question}

Please answer the user's question following the system instructions and citing the relevant excerpts."""

    def _provider_models(self):
        for provider in self.providers:
            if provider == "groq" and self.groq_api_key:
                yield provider, self.groq_model
            elif provider == "openrouter" and self.openrouter_api_key:
                for model in self.openrouter_models:
                    yield provider, model
            elif provider == "gemini" and self.gemini_api_key:
                yield provider, self.gemini_model
            elif provider not in {"groq", "openrouter", "gemini"}:
                logger.warning("Skipping unknown LLM provider '%s'", provider)

    def _client(self, provider):
        if provider in self._clients:
            return self._clients[provider]
        if provider in ("groq", "openrouter"):
            if OpenAI is None:
                raise RuntimeError("openai package is not installed")
            key, base_url = (self.groq_api_key, "https://api.groq.com/openai/v1") if provider == "groq" else (self.openrouter_api_key, "https://openrouter.ai/api/v1")
            client = OpenAI(api_key=key, base_url=base_url, timeout=self.timeout, max_retries=0)
        else:
            if genai is None:
                raise RuntimeError("google-genai package is not installed")
            http_options = types.HttpOptions(timeout=int(self.timeout * 1000), retry_options=types.HttpRetryOptions(attempts=1))
            client = genai.Client(api_key=self.gemini_api_key, http_options=http_options)
        self._clients[provider] = client
        return client

    @staticmethod
    def _status_code(error):
        code = getattr(error, "status_code", None) or getattr(error, "code", None)
        if isinstance(code, int):
            return code
        match = re.search(r"\b(401|402|403|404|413|429|5\d\d)\b", str(error))
        return int(match.group(1)) if match else None

    @classmethod
    def _clean_text(cls, text):
        return cls.THINKING_BLOCK.sub("", text or "").strip()

    @classmethod
    def _clean_stream_text(cls, text):
        # Keep chunk boundary whitespace intact so streamed words do not run together.
        return cls.THINKING_BLOCK.sub("", text or "")

    @staticmethod
    def _gemini_visible_text(response):
        parts = []
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                if not getattr(part, "thought", False) and getattr(part, "text", None):
                    parts.append(part.text)
        return "".join(parts) if parts else getattr(response, "text", "")

    def _log_failure(self, provider, model, error, sensitive_values=()):
        code = self._status_code(error)
        message = str(error)
        for secret in (self.groq_api_key, self.openrouter_api_key, self.gemini_api_key):
            if secret:
                message = message.replace(secret, "[REDACTED]")
        for value in sensitive_values:
            if isinstance(value, str) and len(value) >= 8:
                message = message.replace(value, "[REDACTED]")
        message = re.sub(r"(?i)(bearer\s+)[^\s,;]+", r"\1[REDACTED]", message)
        message = re.sub(r"\b(?:gsk_[A-Za-z0-9_-]+|sk-or-v1-[A-Za-z0-9_-]+|AIza[A-Za-z0-9_-]+)\b", "[REDACTED]", message)
        message = message[:300]
        reason = f"HTTP {code}; {message}" if code else ("empty reply" if message.lower() == "empty reply" else message)
        logger.warning(
            "LLM provider %s model %s failed (error_type=%s, status=%s, message=%r)",
            provider, model, type(error).__name__, code, message,
        )
        self.last_error = f"{provider}/{model} failed ({type(error).__name__}, HTTP {code or 'n/a'}): {reason}"

    def _messages(self, question, context_chunks, chat_history):
        return [{"role": "system", "content": self.SYSTEM_PROMPT}, {"role": "user", "content": self._build_user_content(question, context_chunks, chat_history)}]

    def _openai_complete(self, provider, model, messages, stream=False):
        return self._client(provider).chat.completions.create(model=model, messages=messages, temperature=0.2, stream=stream, timeout=self.timeout)

    def _gemini_complete(self, model, contents, stream=False):
        client = self._client("gemini")
        config = types.GenerateContentConfig(system_instruction=self.SYSTEM_PROMPT, temperature=0.2)
        if stream:
            return client.models.generate_content_stream(model=model, contents=contents, config=config)
        return client.models.generate_content(model=model, contents=contents, config=config)

    def generate_answer(self, question, context_chunks, chat_history=None):
        self.last_provider = self.last_model = self.last_error = None
        if not context_chunks:
            return "No relevant document excerpts were found to answer your question. Please ensure your documents are uploaded and indexed."
        messages = self._messages(question, context_chunks, chat_history)
        for provider, model in self._provider_models():
            try:
                if provider == "gemini":
                    response = self._gemini_complete(model, messages[1]["content"])
                    text = self._clean_text(self._gemini_visible_text(response))
                else:
                    response = self._openai_complete(provider, model, messages)
                    text = self._clean_text(response.choices[0].message.content)
                if not text:
                    raise RuntimeError("empty reply")
                self.last_provider, self.last_model = provider, model
                self.last_error = None
                return text
            except Exception as error:
                self._log_failure(provider, model, error, [messages[1]["content"], question] + [chunk.get("text", "") for chunk in context_chunks])
        self.last_error = self.last_error or "No configured LLM provider has an API key."
        return f"Error communicating with LLM providers: {self.last_error}"

    def generate_answer_stream(self, question, context_chunks, chat_history=None) -> Iterator[str]:
        self.last_provider = self.last_model = self.last_error = None
        if not context_chunks:
            yield "No relevant document excerpts were found to answer your question. Please ensure your documents are uploaded and indexed."
            return
        messages = self._messages(question, context_chunks, chat_history)
        for provider, model in self._provider_models():
            sent_text = False
            try:
                if provider == "gemini":
                    stream = self._gemini_complete(model, messages[1]["content"], stream=True)
                    for chunk in stream:
                        text = self._clean_stream_text(self._gemini_visible_text(chunk))
                        if text:
                            sent_text = True
                            self.last_provider, self.last_model = provider, model
                            self.last_error = None
                            yield text
                else:
                    stream = self._openai_complete(provider, model, messages, stream=True)
                    for chunk in stream:
                        choice = chunk.choices[0] if chunk.choices else None
                        text = self._clean_stream_text(getattr(getattr(choice, "delta", None), "content", "") or "") if choice else ""
                        if text:
                            sent_text = True
                            self.last_provider, self.last_model = provider, model
                            self.last_error = None
                            yield text
                if sent_text:
                    return
                raise RuntimeError("empty reply")
            except Exception as error:
                self._log_failure(provider, model, error, [messages[1]["content"], question] + [chunk.get("text", "") for chunk in context_chunks])
                if sent_text:
                    self.last_error = f"Stream interrupted after response text was sent ({provider}/{model})"
                    return
                # No response text reached the caller, so a different model is safe.
        self.last_error = self.last_error or "No configured LLM provider has an API key."


# Compatibility for imports used by the existing application and evaluation script.
GeminiClient = LLMClient
