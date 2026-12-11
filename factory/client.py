"""Gemini API client. The HTTP path is UNTESTED against the live API (no key in CI)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable


class RateLimited(Exception):
    def __init__(self, retry_after: float = 60.0) -> None:
        super().__init__(f"rate limited, retry after {retry_after}s")
        self.retry_after = retry_after


class ClientError(Exception):
    pass


@dataclass
class Reply:
    text: str
    tokens: int


class HttpGeminiClient:
    BASE = "https://generativelanguage.googleapis.com/v1beta/models/{api_id}:generateContent"

    def __init__(self, api_key: str, timeout: float = 60.0,
                 opener: Callable[..., Any] = urllib.request.urlopen) -> None:
        self._api_key = api_key  # never logged or put in error text
        self.timeout = timeout
        self.opener = opener

    def generate(self, model: dict[str, Any], prompt: str) -> Reply:
        api_id = model.get("api_id")
        if not api_id:
            raise ClientError(f"{model.get('name')}: api_id not set in models.json")
        body = json.dumps({"contents": [{"parts": [{"text": prompt}]}],
                           "generationConfig": {"temperature": 0.2}}).encode("utf-8")
        req = urllib.request.Request(
            self.BASE.format(api_id=api_id), data=body, method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": self._api_key})
        try:
            with self.opener(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                try:
                    wait = float(exc.headers.get("Retry-After", "60"))
                except (TypeError, ValueError, AttributeError):
                    wait = 60.0
                raise RateLimited(wait) from None
            raise ClientError(f"HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise ClientError(type(exc).__name__) from None
        try:
            parts = data["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts)
        except (KeyError, IndexError, TypeError):
            raise ClientError("unexpected response shape") from None
        tokens = int((data.get("usageMetadata") or {}).get("totalTokenCount") or (len(prompt) + len(text)) // 4)
        return Reply(text, tokens)
