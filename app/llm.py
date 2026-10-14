"""LLM access behind a tiny interface, so the pipeline can be tested with a
fake model and the provider could be swapped later."""

from __future__ import annotations

import threading
from typing import Protocol

from app.config import Settings
from app.extraction import content_to_text


class LLMNotConfiguredError(RuntimeError):
    pass


class LLM(Protocol):
    def complete(self, system: str, prompt: str) -> str: ...


class GeminiLLM:
    """Gemini via LangChain. The client is created once and reused, not
    rebuilt on every request as before."""

    def __init__(self, settings: Settings):
        if not settings.google_api_key:
            raise LLMNotConfiguredError("GOOGLE_API_KEY is not set")
        from langchain_google_genai import ChatGoogleGenerativeAI

        self._chat = ChatGoogleGenerativeAI(
            model=settings.gemini_model,
            google_api_key=settings.google_api_key,
            temperature=settings.llm_temperature,
            max_retries=2,
            timeout=120,
        )

    def complete(self, system: str, prompt: str) -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        response = self._chat.invoke([SystemMessage(content=system), HumanMessage(content=prompt)])
        return content_to_text(response.content)


class LazyLLM:
    """Builds the real client on first use, so the API can start, and serve
    plan/approve/deploy, even when no LLM key is configured."""

    def __init__(self, factory):
        self._factory = factory
        self._llm: LLM | None = None
        self._lock = threading.Lock()

    def complete(self, system: str, prompt: str) -> str:
        if self._llm is None:
            with self._lock:
                if self._llm is None:
                    self._llm = self._factory()
        return self._llm.complete(system, prompt)
