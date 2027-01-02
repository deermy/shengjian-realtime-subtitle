"""OpenAI-compatible LLM translator (OpenCode Go, Ollama, llama-server, DeepSeek)."""

from __future__ import annotations

from collections.abc import Callable
import json
import threading
import uuid
import httpx

from src.core.events import AppProfile
from src.translate.base import Translator

_LANG_NAMES = {
    "auto": "自动检测",
    "zh": "简体中文",
    "zh-TW": "繁体中文",
    "ja": "日语",
    "en": "英语",
    "ko": "韩语",
    "yue": "粤语",
    "fr": "法语",
    "de": "德语",
    "es": "西班牙语",
    "ru": "俄语",
}


class OpenAICompatTranslator(Translator):
    """Connects to any OpenAI-compatible `/chat/completions` endpoint."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_sec: float = 12.0,
        temperature: float = 0.2,
        max_tokens: int = 256,
        reasoning_effort: str | None = "low",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key.strip()
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.reasoning_effort = reasoning_effort
        self._session_id = str(uuid.uuid4())
        self._timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._client_refs: dict[int, int] = {}
        self._client = self._build_client()
        self._client_refs[id(self._client)] = 0
        self._retired_clients: dict[int, httpx.Client] = {}

    def _acquire_client(self) -> tuple[httpx.Client, str, str]:
        with self._lock:
            client = self._client
            cid = id(client)
            self._client_refs[cid] = self._client_refs.get(cid, 0) + 1
            url = f"{self._normalized_chat_base()}/chat/completions"
            return client, url, self.model

    def _release_client(self, client: httpx.Client) -> None:
        to_close: httpx.Client | None = None
        cid = id(client)
        with self._lock:
            refs = max(0, self._client_refs.get(cid, 1) - 1)
            self._client_refs[cid] = refs
            if refs == 0 and cid in self._retired_clients:
                to_close = self._retired_clients.pop(cid)
                self._client_refs.pop(cid, None)
        if to_close is not None:
            try:
                to_close.close()
            except Exception:
                pass

    def _retire_and_replace_client(self, expected_client: httpx.Client | None = None) -> None:
        to_close: httpx.Client | None = None
        with self._lock:
            if expected_client is not None and self._client is not expected_client:
                return
            old_client = self._client
            old_id = id(old_client)
            self._client = self._build_client()
            self._client_refs[id(self._client)] = 0
            if self._client_refs.get(old_id, 0) == 0:
                self._client_refs.pop(old_id, None)
                to_close = old_client
            else:
                self._retired_clients[old_id] = old_client
        if to_close is not None:
            try:
                to_close.close()
            except Exception:
                pass

    def _build_client(self) -> httpx.Client:
        headers = {
            "Content-Type": "application/json",
        }
        if "opencode.ai" in self.base_url.lower():
            headers["x-opencode-session"] = self._session_id
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return httpx.Client(
            timeout=self._timeout_sec,
            headers=headers,
            limits=httpx.Limits(max_keepalive_connections=4, keepalive_expiry=20.0),
        )

    def _reset_client(self, expected_client: httpx.Client | None = None) -> None:
        self._retire_and_replace_client(expected_client=expected_client)

    def update_config(
        self,
        base_url: str,
        api_key: str,
        model: str,
    ) -> None:
        """Thread-safely hot-reload endpoint URL, model, and API key from the UI."""
        with self._lock:
            self.base_url = base_url.strip().rstrip("/")
            self.api_key = api_key.strip()
            self.model = model.strip()
        self._retire_and_replace_client()

    def _build_messages(
        self,
        text: str,
        profile: AppProfile,
        context_pairs: list[tuple[str, str]] | None,
    ) -> list[dict[str, str]]:
        src_name = _LANG_NAMES.get(profile.src_lang, profile.src_lang)
        dst_name = _LANG_NAMES.get(profile.dst_lang, profile.dst_lang)

        system_parts = [
            profile.system_prompt.strip()
            or f"你是实时字幕翻译助手。将{src_name}自然简洁地翻译为{dst_name}，只输出译文，不要解释。"
        ]
        system_parts.append(f"源语言：{src_name}；目标语言：{dst_name}。")

        if profile.glossary:
            terms = "；".join(f"{k} -> {v}" for k, v in profile.glossary.items())
            system_parts.append(f"术语表（优先遵循）：{terms}")

        messages: list[dict[str, str]] = [
            {"role": "system", "content": "\n".join(system_parts)}
        ]

        if context_pairs:
            ctx_lines = [f"前文{idx}: {s} => {t}" for idx, (s, t) in enumerate(context_pairs, 1)]
            messages.append(
                {
                    "role": "user",
                    "content": "最近字幕上下文（仅供理解语境，不要重复翻译）：\n"
                    + "\n".join(ctx_lines)
                    + f"\n\n请翻译以下最新一句（只输出译文）：\n{text}",
                }
            )
        else:
            messages.append({"role": "user", "content": text})

        return messages

    def translate(
        self,
        text: str,
        profile: AppProfile,
        context_pairs: list[tuple[str, str]] | None = None,
        on_delta: Callable[[str], None] | None = None,
    ) -> str:
        messages = self._build_messages(text, profile, context_pairs)
        use_stream = on_delta is not None
        last_exc: Exception | None = None
        for attempt in range(2):
            client, url, model = self._acquire_client()
            payload: dict[str, object] = {
                "model": model,
                "messages": messages,
                "temperature": self.temperature,
                "max_tokens": self.max_tokens,
                "stream": use_stream,
            }
            is_local = "127.0.0.1" in url or "localhost" in url
            if self.reasoning_effort and not is_local:
                payload["reasoning_effort"] = self.reasoning_effort
            try:
                if use_stream:
                    with client.stream("POST", url, json=payload) as resp:
                        resp.raise_for_status()
                        ctype = (resp.headers.get("content-type") or "").lower()
                        if "text/event-stream" in ctype:
                            parts: list[str] = []
                            for raw_line in resp.iter_lines():
                                line = raw_line.strip()
                                if not line or not line.startswith("data:"):
                                    continue
                                data_str = line[5:].strip()
                                if data_str == "[DONE]":
                                    break
                                try:
                                    chunk = json.loads(data_str)
                                except json.JSONDecodeError:
                                    continue
                                choices = chunk.get("choices") or []
                                if not choices:
                                    continue
                                delta = (choices[0].get("delta") or {}).get("content") or ""
                                if delta:
                                    parts.append(delta)
                                    if on_delta is not None:
                                        on_delta("".join(parts).strip().strip('"').strip("“”"))
                            return "".join(parts).strip().strip('"').strip("“”")
                        # Fallback if provider returned plain JSON despite stream=True
                        raw = resp.read()
                        data = json.loads(raw.decode("utf-8"))
                else:
                    resp = client.post(url, json=payload)
                    resp.raise_for_status()
                    data = resp.json()

                choices = data.get("choices") or []
                if not choices:
                    return ""
                content = (choices[0].get("message") or {}).get("content") or ""
                return content.strip().strip('"').strip("“”")
            except httpx.TransportError as exc:
                last_exc = exc
                if attempt == 0:
                    self._reset_client(expected_client=client)
                    continue
                raise
            finally:
                self._release_client(client)
        raise last_exc  # type: ignore[misc]

    def _normalized_chat_base(self) -> str:
        return normalize_chat_base_url(self.base_url)

    def health_check(self) -> tuple[bool, str]:
        try:
            test_profile = AppProfile(
                id="health",
                name="health",
                src_lang="ja",
                dst_lang="zh",
                system_prompt="你是实时字幕翻译助手，只输出简体中文译文。",
            )
            result = self.translate("おはようございます、今日はいい天気ですね。", test_profile)
            return True, result
        except Exception as exc:
            return False, str(exc)

    def close(self) -> None:
        to_close: list[httpx.Client] = []
        with self._lock:
            to_close.append(self._client)
            to_close.extend(self._retired_clients.values())
            self._retired_clients.clear()
        for c in to_close:
            try:
                c.close()
            except Exception:
                pass


def normalize_chat_base_url(base_url: str) -> str:
    """Auto-complete common OpenAI-compatible / OpenCode Go base URL shapes."""
    base = base_url.strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/models"):
        base = base[: -len("/models")]
    if base.endswith("/chat/completions"):
        base = base[: -len("/chat/completions")]

    # OpenCode Go shortcuts -> /inference/go/openai/v1
    if base.endswith("/inference/go"):
        return f"{base}/openai/v1"
    if base.endswith("/inference/go/v1"):
        return base.replace("/inference/go/v1", "/inference/go/openai/v1")
    if base.endswith("/inference/go/openai"):
        return f"{base}/v1"

    # OpenCode Inference shortcut -> /inference/openai/v1
    if base.endswith("/inference") or base.endswith("/inference/v1"):
        return base.rsplit("/inference", 1)[0] + "/inference/openai/v1"
    if base.endswith("/inference/openai"):
        return f"{base}/v1"

    return base


def fetch_models(
    base_url: str,
    api_key: str = "",
    timeout_sec: float = 10.0,
) -> list[str]:
    """Fetch available model IDs from an OpenAI-compatible URL.

    Handles standard `{base_url}/models` and OpenCode Go's catalog endpoint
    (`https://opencode.ai/inference/go/v1/models`) when `base_url` points to
    `https://opencode.ai/inference/go/openai/v1`.
    """
    clean_base = base_url.strip().rstrip("/")
    if not clean_base:
        raise ValueError("Base URL 不能为空")

    chat_base = normalize_chat_base_url(clean_base)
    candidates: list[str] = []
    if clean_base.endswith("/models"):
        candidates.append(clean_base)
    if chat_base.endswith("/inference/go/openai/v1"):
        candidates.append(chat_base.replace("/inference/go/openai/v1", "/inference/go/v1") + "/models")
    elif chat_base.endswith("/inference/openai/v1"):
        candidates.append(chat_base.replace("/inference/openai/v1", "/inference/v1") + "/models")
    candidates.append(f"{chat_base}/models")
    candidates = list(dict.fromkeys(candidates))

    headers = {
        "x-opencode-session": str(uuid.uuid4()),
    }
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    last_error: Exception | None = None
    with httpx.Client(timeout=timeout_sec, headers=headers) as client:
        for url in candidates:
            try:
                resp = client.get(url)
                if resp.status_code == 404:
                    continue
                resp.raise_for_status()
                payload = resp.json()
                raw_list = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(raw_list, list):
                    continue
                models = sorted(
                    {
                        str(item["id"]).strip()
                        for item in raw_list
                        if isinstance(item, dict) and item.get("id")
                    }
                )
                if models:
                    return models
            except Exception as exc:
                last_error = exc

    if last_error is not None:
        raise last_error
    raise RuntimeError(f"未能从 {candidates[0]} 解析到模型列表")
