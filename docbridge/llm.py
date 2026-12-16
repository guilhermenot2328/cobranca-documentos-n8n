"""Minimal client for any OpenAI-compatible chat API. Only used when LLM_API_KEY is set."""

from __future__ import annotations

import base64
import json
import re
import urllib.request

from .config import ROOT, settings


def prompt(name: str) -> str:
    return (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def parse_json(text: str) -> dict:
    """Models sometimes wrap JSON in ```json fences or add a sentence. Take the first object."""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("A resposta do modelo não contém JSON")
    return json.loads(match.group(0))


def chat(system: str, user: str | list, max_tokens: int = 600) -> str:
    body = {
        "model": settings.llm_model,
        "temperature": 0,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_object"},
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
    }
    req = urllib.request.Request(
        f"{settings.llm_base_url}/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {settings.llm_api_key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)["choices"][0]["message"]["content"]


def image_part(data: bytes, mime: str) -> dict:
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}
