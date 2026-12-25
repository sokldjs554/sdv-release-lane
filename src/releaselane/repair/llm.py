"""Model access. A model may only return edits as data; it never gets a tool that touches files."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass

import httpx

EDIT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["explanation", "edits"],
    "properties": {
        "explanation": {"type": "string"},
        "edits": {"type": "array", "maxItems": 12, "items": {
            "type": "object", "additionalProperties": False, "required": ["file", "find", "replace"],
            "properties": {"file": {"type": "string"}, "find": {"type": "string"}, "replace": {"type": "string"}}}},
    },
}
# USD per million tokens (input, output), set by the caller from the provider's current price list.
# A model without an entry is costed at zero, so experiments record whether a price was known.
PRICES: dict[str, tuple[float, float]] = {}


class ModelError(RuntimeError):
    pass


@dataclass
class Reply:
    data: dict
    model: str
    ms: int
    input_tokens: int
    output_tokens: int

    @property
    def usd(self) -> float:
        rate = PRICES.get(self.model, (0.0, 0.0))
        return round((self.input_tokens * rate[0] + self.output_tokens * rate[1]) / 1e6, 6)


def _parse(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError:
        raise ModelError("모델 응답이 JSON이 아닙니다.") from None
    if (not isinstance(data, dict) or not isinstance(data.get("edits"), list)
            or not isinstance(data.get("explanation", ""), str)):
        raise ModelError("모델 응답이 수정 형식과 다릅니다.")
    for edit in data["edits"]:
        if not isinstance(edit, dict) or set(edit) != {"file", "find", "replace"} \
                or not all(isinstance(v, str) for v in edit.values()):
            raise ModelError("수정 항목은 file, find, replace 문자열만 가질 수 있습니다.")
    return {"explanation": data.get("explanation", ""), "edits": data["edits"][:12]}


class OpenAICompatible:
    """llama.cpp, vLLM or api.openai.com: one chat completion with schema-constrained JSON output."""

    def __init__(self, base_url: str, model: str, api_key: str | None = None, timeout: float = 600,
                 overrides: dict | None = None):
        self.base_url, self.model, self.api_key, self.timeout = base_url.rstrip("/"), model, api_key, timeout
        # Request fields to replace, or to drop when the value is None (some models reject `temperature` or `max_tokens`).
        self.overrides = overrides or {}

    def complete(self, system: str, user: str) -> Reply:
        body = {"model": self.model, "temperature": 0, "max_tokens": 1400,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "response_format": {"type": "json_schema",
                                    "json_schema": {"name": "edits", "strict": True, "schema": EDIT_SCHEMA}}}
        body.update(self.overrides)
        body = {key: value for key, value in body.items() if value is not None}
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        start = time.perf_counter()
        try:
            response = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
            response.raise_for_status()
            wire = response.json()
            choice = wire["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise ModelError(f"모델 응답이 중간에 끊겼습니다 ({choice.get('finish_reason')}).")
            usage = wire.get("usage") or {}
            return Reply(_parse(choice["message"]["content"]), self.model, round((time.perf_counter() - start) * 1000),
                         usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))
        except httpx.HTTPStatusError as exc:
            raise ModelError(f"모델 호출 실패: HTTP {exc.response.status_code} {exc.response.text[:300]}") from None
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise ModelError(f"모델 호출 실패: {type(exc).__name__}") from None


class Replay:
    """Returns recorded replies in order. Used by CI and the public demo, where no model is called."""

    def __init__(self, replies: list[dict], model: str):
        self.replies, self.model = list(replies), model

    def complete(self, system: str, user: str) -> Reply:
        if not self.replies:
            raise ModelError("기록된 응답이 더 없습니다.")
        row = self.replies.pop(0)
        return Reply(_parse(json.dumps(row["data"])), self.model, row.get("ms", 0), row.get("input_tokens", 0),
                     row.get("output_tokens", 0))


def from_env() -> OpenAICompatible | None:
    """RELEASELANE_LLM_URL and RELEASELANE_LLM_MODEL select the model; the key variable is optional."""
    url, model = os.environ.get("RELEASELANE_LLM_URL"), os.environ.get("RELEASELANE_LLM_MODEL")
    if not url or not model:
        return None
    return OpenAICompatible(url, model, os.environ.get("RELEASELANE_LLM_KEY"))
