from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
import json
import re
from urllib.parse import urlsplit
import httpx
from ..config import get_settings


class AIError(RuntimeError):
    """A provider problem, worded so it can be shown to the person using Life OS."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


def _explain(status: int, body: str) -> AIError:
    if status in (401, 403):
        return AIError("The model service did not accept your key. Check it under Connect.", status)
    if status == 404:
        return AIError("The model service does not know that model. Choose another under Connect.", status)
    if status == 413:
        return AIError("That was too much for the model at once. Try a smaller picture or less text.", status)
    if status == 429:
        return AIError("You have reached the model service's limit for now. Try again shortly.", status)
    detail = re.sub(r"\s+", " ", body)[:160]
    return AIError(f"The model service answered with an error ({status}). {detail}".strip(), status)


def visible(raw: str) -> str:
    """Some local models print their reasoning first. That is not part of the answer."""
    text = re.sub(r"<think>.*?(?:</think>|$)", "", raw, flags=re.S)
    for n in range(6, 0, -1):  # hold back a tag that is still arriving
        if text.endswith("<think>"[:n]):
            text = text[:-n]
            break
    return text.lstrip()


@dataclass
class AIMessage:
    role: str
    content: str


class AIProvider(ABC):
    """Provider boundary. The application never depends on a vendor SDK."""

    @abstractmethod
    def complete(self, messages: list[AIMessage]) -> str:
        raise NotImplementedError


class UnconfiguredAIProvider(AIProvider):
    def complete(self, messages: list[AIMessage]) -> str:
        raise RuntimeError(
            "No AI provider configured. Deterministic planning, retrieval, "
            "extractive academic answers and revision logic remain available."
        )


class ChatCompletionsProvider(AIProvider):
    """Small provider-neutral adapter for chat-completions-compatible HTTP APIs."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        timeout_seconds: float = 60.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self.transport = transport

    def complete(self, messages: list[AIMessage]) -> str:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {
            "model": self.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": 0.1,
        }
        with httpx.Client(timeout=self.timeout_seconds, transport=self.transport) as client:
            response = client.post(
                f"{self.base_url}/chat/completions",
                headers=headers,
                json=payload,
            )
            response.raise_for_status()
            data = response.json()
        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError("AI provider returned an unexpected response shape") from exc
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("AI provider returned an empty response")
        return content.strip()

    def chat(self, messages: list[dict], tools: list[dict] | None = None, on_text: Callable[[str], None] | None = None) -> dict:
        """One streamed reply. Returns the whole assistant message, including any tool calls."""
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model, "messages": messages, "stream": True}
        if tools:
            payload["tools"] = tools
        if urlsplit(self.base_url).port == 11434:
            payload["reasoning_effort"] = "none"  # on a laptop processor, thinking first can take minutes
        raw, shown, calls = "", "", {}
        # A local model may take a while to load; after that, text should keep arriving.
        local = urlsplit(self.base_url).hostname in {"127.0.0.1", "localhost", "::1"}
        timeout = httpx.Timeout(self.timeout_seconds, read=300 if local else self.timeout_seconds, connect=10)
        try:
            with httpx.Client(timeout=timeout, transport=self.transport) as client, \
                    client.stream("POST", f"{self.base_url}/chat/completions", headers=headers, json=payload) as r:
                if r.status_code >= 400:
                    r.read()
                    raise _explain(r.status_code, r.text)
                for line in r.iter_lines():
                    if not line.startswith("data:") or line[5:].strip() == "[DONE]":
                        continue
                    data = json.loads(line[5:])
                    if data.get("error"):
                        raise AIError(f"The model service reported a problem: {str(data['error'])[:160]}")
                    for choice in (data.get("choices") or [])[:1]:
                        delta = choice.get("delta") or {}
                        if delta.get("content"):
                            raw += delta["content"]
                            now = visible(raw)
                            if on_text and len(now) > len(shown):
                                on_text(now[len(shown):])
                                shown = now
                        for part in delta.get("tool_calls") or []:
                            _merge_call(calls, part)
        except httpx.TimeoutException as exc:
            raise AIError("The model took too long to answer.") from exc
        except httpx.HTTPError as exc:
            raise AIError("I could not reach the language model." + (" Is Ollama running?" if local else " Check your connection.")) from exc
        except json.JSONDecodeError as exc:
            raise AIError("The model service sent something I could not read.") from exc
        message = {"role": "assistant", "content": visible(raw)}
        if calls:
            message["tool_calls"] = list(calls.values())
        return message


def _merge_call(calls: dict, part: dict) -> None:
    """Tool calls arrive in pieces. Unknown fields are kept, because some services need them sent back."""
    i = part.get("index")
    if i is None or (part.get("id") and i in calls and calls[i].get("id") not in (None, "", part["id"])):
        i = len(calls)
    call = calls.setdefault(i, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}})
    fn = part.get("function") or {}
    call["function"]["name"] += fn.get("name") or ""
    call["function"]["arguments"] += fn.get("arguments") or ""
    for k, v in part.items():
        if k not in {"index", "function"} and v:
            call[k] = v
    call["id"] = call["id"] or f"call_{i}"


def get_ai_provider() -> AIProvider:
    settings = get_settings()
    if settings.ai_base_url and settings.ai_model:
        return ChatCompletionsProvider(
            base_url=settings.ai_base_url,
            model=settings.ai_model,
            api_key=settings.ai_api_key,
            timeout_seconds=settings.ai_timeout_seconds,
        )
    return UnconfiguredAIProvider()


def ai_provider_status() -> dict:
    settings = get_settings()
    return {
        "configured": bool(settings.ai_base_url and settings.ai_model),
        "model": settings.ai_model if settings.ai_base_url and settings.ai_model else None,
        "mode": "provider" if settings.ai_base_url and settings.ai_model else "extractive",
    }
