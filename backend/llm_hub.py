from __future__ import annotations

import json
import re
from typing import Any, AsyncIterator

import httpx

PROVIDER_PRESETS: list[dict[str, Any]] = [
    {
        "id": "openai",
        "name": "OpenAI",
        "protocol": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "key_placeholder": "sk-...",
        "requires_key": True,
        "hint": "GPT-5 / GPT-4.1 / o3 / o4-mini",
    },
    {
        "id": "anthropic",
        "name": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com",
        "key_placeholder": "sk-ant-...",
        "requires_key": True,
        "hint": "Claude Sonnet / Opus / Haiku",
    },
    {
        "id": "gemini",
        "name": "Google Gemini",
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com",
        "key_placeholder": "AIza...",
        "requires_key": True,
        "hint": "Gemini 2.5 Pro / Flash",
    },
    {
        "id": "deepseek",
        "name": "DeepSeek",
        "protocol": "openai_compat",
        "base_url": "https://api.deepseek.com/v1",
        "key_placeholder": "sk-...",
        "requires_key": True,
        "hint": "deepseek-chat / deepseek-reasoner",
    },
    {
        "id": "dashscope",
        "name": "Alibaba Qwen (DashScope)",
        "protocol": "openai_compat",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "key_placeholder": "sk-...",
        "requires_key": True,
        "hint": "qwen-max / qwen-plus / qwen3",
    },
    {
        "id": "moonshot",
        "name": "Moonshot (Kimi)",
        "protocol": "openai_compat",
        "base_url": "https://api.moonshot.cn/v1",
        "key_placeholder": "sk-...",
        "requires_key": True,
        "hint": "kimi-k2 / moonshot-v1-128k",
    },
    {
        "id": "zhipu",
        "name": "Zhipu AI (GLM)",
        "protocol": "openai_compat",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "key_placeholder": "...",
        "requires_key": True,
        "hint": "glm-4-plus / glm-4.5",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "protocol": "openai_compat",
        "base_url": "https://openrouter.ai/api/v1",
        "key_placeholder": "sk-or-...",
        "requires_key": True,
        "hint": "Unified gateway to 200+ models",
    },
    {
        "id": "siliconflow",
        "name": "SiliconFlow",
        "protocol": "openai_compat",
        "base_url": "https://api.siliconflow.cn/v1",
        "key_placeholder": "sk-...",
        "requires_key": True,
        "hint": "DeepSeek / Qwen / GLM cloud",
    },
    {
        "id": "ollama",
        "name": "Ollama (Local)",
        "protocol": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "key_placeholder": "(optional)",
        "requires_key": False,
        "hint": "Local models via Ollama",
    },
    {
        "id": "lmstudio",
        "name": "LM Studio (Local)",
        "protocol": "openai_compat",
        "base_url": "http://127.0.0.1:1234/v1",
        "key_placeholder": "(optional)",
        "requires_key": False,
        "hint": "Local OpenAI-compatible server",
    },
    {
        "id": "custom",
        "name": "Custom / Subscription Relay",
        "protocol": "openai_compat",
        "base_url": "https://your-relay.example.com/v1",
        "key_placeholder": "Bearer token or API key",
        "requires_key": False,
        "hint": "Any OpenAI / Anthropic / Gemini relay or subscription proxy",
    },
]

NON_CHAT_PATTERNS = re.compile(
    r"(embedding|embed-|whisper|tts|dall-e|imagen|moderation|rerank|babbage|davinci|audio-preview|realtime|transcribe|flux|sdxl|stable-diffusion|veo|sora|aqa)",
    re.IGNORECASE,
)


def _normalize_openai_base(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    if not url:
        raise ValueError("Base URL cannot be empty.")
    # If user pasted full endpoint like .../chat/completions, strip it cleanly
    for suffix in ("/chat/completions", "/models"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url.rstrip("/")


def _normalize_anthropic_base(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    for suffix in ("/v1/messages", "/v1/models", "/messages"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    if url.endswith("/v1"):
        url = url[:-3]
    return url.rstrip("/")


def _normalize_gemini_base(base_url: str) -> str:
    url = base_url.strip().rstrip("/")
    for suffix in ("/v1beta/models", "/v1/models", "/v1beta", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url.rstrip("/")


def _sort_models(models: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Place chat/reasoning models first and non-chat utility models at the bottom."""
    def _key(item: dict[str, Any]) -> tuple[int, str]:
        mid = item["id"]
        is_non_chat = 1 if NON_CHAT_PATTERNS.search(mid) else 0
        return (is_non_chat, mid.lower())

    dedup: dict[str, dict[str, Any]] = {}
    for m in models:
        mid = (m.get("id") or "").strip()
        if not mid:
            continue
        if mid not in dedup:
            dedup[mid] = {
                "id": mid,
                "name": m.get("name") or mid,
                "owned_by": m.get("owned_by") or "",
                "is_chat": not bool(NON_CHAT_PATTERNS.search(mid)),
            }
    return sorted(dedup.values(), key=_key)


async def fetch_provider_models(
    *,
    protocol: str,
    base_url: str,
    api_key: str = "",
    extra_headers: dict[str, str] | None = None,
    timeout_sec: float = 25.0,
) -> list[dict[str, Any]]:
    """Dynamically pull the available model catalog from a configured AI provider."""
    headers = dict(extra_headers or {})
    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=True) as client:
        if protocol == "openai_compat":
            base = _normalize_openai_base(base_url)
            if api_key:
                headers.setdefault("Authorization", f"Bearer {api_key}")
            # Try base/models first, then base/v1/models if base doesn't already end with /v1 or /v4
            candidates = [f"{base}/models"]
            if not re.search(r"/v\d+[a-z]*$", base):
                candidates.append(f"{base}/v1/models")

            last_err = ""
            for endpoint in candidates:
                resp = await client.get(endpoint, headers=headers)
                if resp.status_code == 200:
                    payload = resp.json()
                    raw = payload.get("data") if isinstance(payload, dict) else payload
                    if not isinstance(raw, list):
                        raw = payload.get("models", []) if isinstance(payload, dict) else []
                    models = [
                        {
                            "id": str(item.get("id") or item.get("name") or ""),
                            "name": str(item.get("name") or item.get("id") or ""),
                            "owned_by": str(item.get("owned_by") or ""),
                        }
                        for item in raw
                        if isinstance(item, dict)
                    ]
                    return _sort_models(models)
                last_err = f"HTTP {resp.status_code}: {resp.text[:300]}"
            raise RuntimeError(f"Failed to fetch OpenAI-compatible models ({last_err})")

        elif protocol == "anthropic":
            base = _normalize_anthropic_base(base_url)
            if api_key:
                headers.setdefault("x-api-key", api_key)
            headers.setdefault("anthropic-version", "2023-06-01")
            resp = await client.get(f"{base}/v1/models?limit=100", headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"Anthropic /v1/models failed (HTTP {resp.status_code}): {resp.text[:300]}")
            payload = resp.json()
            raw = payload.get("data", []) if isinstance(payload, dict) else []
            models = [
                {
                    "id": str(item.get("id") or ""),
                    "name": str(item.get("display_name") or item.get("id") or ""),
                    "owned_by": "anthropic",
                }
                for item in raw
                if isinstance(item, dict)
            ]
            return _sort_models(models)

        elif protocol == "gemini":
            base = _normalize_gemini_base(base_url)
            params: dict[str, str] = {"pageSize": "100"}
            if api_key:
                params["key"] = api_key
            resp = await client.get(f"{base}/v1beta/models", params=params, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"Gemini models request failed (HTTP {resp.status_code}): {resp.text[:300]}")
            payload = resp.json()
            raw = payload.get("models", []) if isinstance(payload, dict) else []
            models = []
            for item in raw:
                if not isinstance(item, dict):
                    continue
                methods = item.get("supportedGenerationMethods") or []
                if methods and "generateContent" not in methods:
                    continue
                raw_name = str(item.get("name") or "")
                model_id = raw_name.removeprefix("models/")
                models.append(
                    {
                        "id": model_id,
                        "name": str(item.get("displayName") or model_id),
                        "owned_by": "google",
                    }
                )
            return _sort_models(models)

        elif protocol == "ollama":
            base = base_url.strip().rstrip("/")
            resp = await client.get(f"{base}/api/tags", headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"Ollama /api/tags failed (HTTP {resp.status_code}): {resp.text[:300]}")
            payload = resp.json()
            raw = payload.get("models", []) if isinstance(payload, dict) else []
            models = [
                {
                    "id": str(item.get("name") or item.get("model") or ""),
                    "name": str(item.get("name") or item.get("model") or ""),
                    "owned_by": "ollama",
                }
                for item in raw
                if isinstance(item, dict)
            ]
            return _sort_models(models)

        else:
            raise ValueError(f"Unsupported provider protocol: {protocol}")


async def stream_chat_completion(
    *,
    protocol: str,
    base_url: str,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
    extra_headers: dict[str, str] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 8192,
) -> AsyncIterator[str]:
    """Unified streaming chat completion across OpenAI-compat, Anthropic, Gemini, and Ollama."""
    headers = {"Content-Type": "application/json", **dict(extra_headers or {})}
    timeout = httpx.Timeout(connect=30.0, read=300.0, write=60.0, pool=30.0)

    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
        if protocol == "openai_compat":
            base = _normalize_openai_base(base_url)
            if api_key:
                headers.setdefault("Authorization", f"Bearer {api_key}")
            body: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "stream": True,
            }
            # Reasoning models like o1/o3/o4 reject temperature or prefer max_completion_tokens
            is_reasoning = bool(re.match(r"^(o1|o3|o4|gpt-5)", model, re.IGNORECASE))
            if not is_reasoning:
                body["temperature"] = temperature
                body["max_tokens"] = max_tokens
            else:
                body["max_completion_tokens"] = max_tokens

            async with client.stream("POST", f"{base}/chat/completions", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    err_text = (await resp.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(f"Provider returned HTTP {resp.status_code}: {err_text[:500]}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    text = delta.get("content")
                    if text:
                        yield str(text)

        elif protocol == "anthropic":
            base = _normalize_anthropic_base(base_url)
            if api_key:
                headers.setdefault("x-api-key", api_key)
            headers.setdefault("anthropic-version", "2023-06-01")

            system_parts = [m["content"] for m in messages if m["role"] == "system"]
            chat_msgs = [
                {"role": m["role"], "content": m["content"]}
                for m in messages
                if m["role"] in ("user", "assistant")
            ]
            body = {
                "model": model,
                "max_tokens": max_tokens,
                "temperature": temperature,
                "stream": True,
                "messages": chat_msgs,
            }
            if system_parts:
                body["system"] = "\n\n".join(system_parts)

            async with client.stream("POST", f"{base}/v1/messages", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    err_text = (await resp.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(f"Anthropic returned HTTP {resp.status_code}: {err_text[:500]}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    try:
                        evt = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if evt.get("type") == "content_block_delta":
                        delta = evt.get("delta") or {}
                        if delta.get("type") == "text_delta" and delta.get("text"):
                            yield str(delta["text"])

        elif protocol == "gemini":
            base = _normalize_gemini_base(base_url)
            model_path = model if model.startswith("models/") else f"models/{model}"
            url = f"{base}/v1beta/{model_path}:streamGenerateContent"
            params = {"alt": "sse"}
            if api_key:
                params["key"] = api_key

            system_parts = [m["content"] for m in messages if m["role"] == "system"]
            contents = []
            for m in messages:
                if m["role"] == "system":
                    continue
                role = "model" if m["role"] == "assistant" else "user"
                contents.append({"role": role, "parts": [{"text": m["content"]}]})

            body: dict[str, Any] = {
                "contents": contents,
                "generationConfig": {
                    "temperature": temperature,
                    "maxOutputTokens": max_tokens,
                },
            }
            if system_parts:
                body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

            async with client.stream("POST", url, params=params, headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    err_text = (await resp.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(f"Gemini returned HTTP {resp.status_code}: {err_text[:500]}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    try:
                        evt = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    for cand in evt.get("candidates") or []:
                        parts = (cand.get("content") or {}).get("parts") or []
                        for p in parts:
                            if p.get("text"):
                                yield str(p["text"])

        elif protocol == "ollama":
            base = base_url.strip().rstrip("/")
            body = {
                "model": model,
                "messages": messages,
                "stream": True,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
            async with client.stream("POST", f"{base}/api/chat", headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    err_text = (await resp.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(f"Ollama returned HTTP {resp.status_code}: {err_text[:500]}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        evt = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    msg = evt.get("message") or {}
                    if msg.get("content"):
                        yield str(msg["content"])
                    if evt.get("done"):
                        break
        else:
            raise ValueError(f"Unsupported protocol: {protocol}")


async def collect_chat_completion(**kwargs: Any) -> str:
    parts: list[str] = []
    async for delta in stream_chat_completion(**kwargs):
        parts.append(delta)
    return "".join(parts)
