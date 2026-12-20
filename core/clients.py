"""模型服务客户端（OpenAI 兼容，基于官方 openai SDK）。

解决：统一调用本地/远程的 OpenAI 兼容服务（Ollama、vLLM、Laya、云端网关），
      由 SDK 负责重试、超时、错误分类；本模块只做配置装配与错误转译。
边界：只做 HTTP 调用与异常映射，不做业务判断（工具语义在 tools.py）。

为什么用 SDK 而不是手写 httpx：
- 重试/退避、超时、SSE 解析、错误类型都由 SDK 维护，少一处自研代码；
- 换供应商只改 base_url + model，符合「模型全部外置」；
- 本地地址需要绕过系统代理，通过自定义 http_client 保留该行为。
"""

from __future__ import annotations

import httpx
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI

from core.errors import DecisionUnavailable

_LOOPBACK = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}


class _BaseClient:
    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        model: str = "",
        timeout: int = 20,
        max_retries: int = 2,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or "not-needed"
        self.model = model
        self.timeout = timeout
        self.max_retries = max_retries
        self._client = OpenAI(
            base_url=self.base_url,
            api_key=self.api_key,
            timeout=timeout,
            max_retries=max_retries,
            http_client=self._http_client(),
        )

    def _http_client(self) -> httpx.Client:
        """本地地址绕过系统代理；远程地址沿用代理设置。"""
        host = httpx.URL(self.base_url).host or ""
        return httpx.Client(
            timeout=self.timeout,
            trust_env=host not in _LOOPBACK,
        )

    @staticmethod
    def _describe(exc: Exception) -> str:
        """把 SDK 异常压成一行可读信息，避免把整个 traceback 抛给上游。"""
        if isinstance(exc, APITimeoutError):
            return "模型服务响应超时"
        if isinstance(exc, APIConnectionError):
            return f"无法连接模型服务（{exc.__cause__ or exc}）"
        if isinstance(exc, APIStatusError):
            detail = ""
            try:
                body = exc.response.json()
                detail = str(body.get("error", {}).get("message") or body)[:200]
            except Exception:  # noqa: BLE001
                detail = (exc.response.text or "")[:200]
            return f"模型服务返回 {exc.status_code}：{detail}"
        return str(exc)[:200]

    def close(self) -> None:
        self._client.close()


class ChatClient(_BaseClient):
    """OpenAI 兼容 /chat/completions，用于决策与工具调用。"""

    def chat(
        self,
        messages: list[dict],
        max_tokens: int = 512,
        temperature: float = 0.0,
    ) -> str:
        msg = self.chat_message(messages, max_tokens=max_tokens, temperature=temperature)
        return msg.content or ""

    def chat_message(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
        max_tokens: int = 800,
        temperature: float = 0.0,
    ):
        """返回原始 message 对象（含 tool_calls），由调用方决定如何回填。"""
        kwargs: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice
        try:
            resp = self._client.chat.completions.create(**kwargs)
            return resp.choices[0].message
        except Exception as exc:  # noqa: BLE001 - 统一转为领域异常
            raise DecisionUnavailable(self._describe(exc)) from exc

    def stream_message(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str = "auto",
        max_tokens: int = 800,
        temperature: float = 0.0,
    ):
        """流式调用：边产文本边累积 tool_calls。

        产出 ("content", 片段) 与结尾的一次 ("tools", {index: {id,name,arguments}})。
        """
        kwargs: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        pending: dict[int, dict] = {}
        try:
            stream = self._client.chat.completions.create(**kwargs)
            for chunk in stream:
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta is None:
                    continue
                if getattr(delta, "content", None):
                    yield "content", delta.content
                for part in getattr(delta, "tool_calls", None) or []:
                    idx = part.index if part.index is not None else 0
                    slot = pending.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if part.id:
                        slot["id"] = part.id
                    fn = getattr(part, "function", None)
                    if fn is not None:
                        if fn.name:
                            slot["name"] = fn.name
                        if fn.arguments:
                            slot["arguments"] += fn.arguments
            yield "tools", pending
        except Exception as exc:  # noqa: BLE001
            raise DecisionUnavailable(self._describe(exc)) from exc

