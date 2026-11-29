"""Use the local Sign in with ChatGPT DevKit without exposing OAuth credentials."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from threading import Lock
from typing import Any

from .json_utils import extract_json_object
from .provider import LLMMessage, LLMResponse

PROVIDER = "chatgpt_subscription"
SUBSCRIPTION_MODELS = ("gpt-6-luna", "gpt-6-terra")
_BRIDGE = Path(__file__).resolve().parents[3] / "tools" / "chatgpt" / "bridge.mjs"
_DEVKIT = _BRIDGE.parents[2] / "artifacts" / "chatgpt-devkit" / "packages" / "local" / "dist" / "index.js"
_GATE = Lock()
_ERRORS = {
    "access_denied": "ChatGPT 授权被取消或拒绝。",
    "bridge_unavailable": "请先在 Windows 上安装 ChatGPT 登录组件。",
    "browser_unavailable": "无法打开系统浏览器，请检查默认浏览器。",
    "busy": "已有 ChatGPT 操作正在进行，请稍候。",
    "callback_timeout": "浏览器授权已超时，请重新登录。",
    "cancelled": "ChatGPT 操作已取消或超时，请重试。",
    "credential_encryption_unavailable": "Windows 无法加密或读取此账号连接。",
    "network_error": "无法连接 ChatGPT，请检查网络后重试。",
    "no_models": "此套餐当前没有可用的 Luna 或 Terra 模型。",
    "unsupported_model": "游戏的 ChatGPT 套餐仅支持 Luna 和 Terra。",
    "revocation_failed": "本地连接已移除。请到 ChatGPT 设置确认应用授权已撤销。",
    "sharing_not_enabled": "请在 ChatGPT 授权时允许此游戏使用套餐额度。",
    "sign_in_required": "请登录 ChatGPT 并在侧栏为本局启用模型。",
    "subscription_sharing_user_not_eligible": "此 ChatGPT 账号或工作区暂不支持套餐共享。",
    "subscription_sharing_usage_limit_exceeded": "ChatGPT 套餐共享额度已用完。",
    "timeout": "ChatGPT 操作超时，请重试。",
}


class ChatGPTSubscriptionError(RuntimeError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(_ERRORS.get(code, "ChatGPT 连接暂时不可用，请稍后重试。"))


def subscription_available() -> bool:
    return os.name == "nt" and _BRIDGE.is_file() and _DEVKIT.is_file() and bool(shutil.which("node"))


def chatgpt_operation(
    operation: str, *, timeout: float, payload: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Run one bounded operation. Only the DevKit reads the encrypted credential store."""
    if not subscription_available():
        raise ChatGPTSubscriptionError("bridge_unavailable")
    if not _GATE.acquire(blocking=False):
        raise ChatGPTSubscriptionError("busy")
    try:
        result = subprocess.run(
            [shutil.which("node"), str(_BRIDGE), operation],
            input=json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload else b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            env={key: value for key, value in os.environ.items() if not key.upper().startswith("OPENAI_")},
        )
    except subprocess.TimeoutExpired:
        raise ChatGPTSubscriptionError("timeout") from None
    except OSError:
        raise ChatGPTSubscriptionError("bridge_unavailable") from None
    finally:
        _GATE.release()
    try:
        data = json.loads(result.stdout)
    except (UnicodeError, ValueError):
        raise ChatGPTSubscriptionError("bridge_error") from None
    if not isinstance(data, dict):
        raise ChatGPTSubscriptionError("bridge_error")
    if result.returncode:
        code = data.get("code")
        raise ChatGPTSubscriptionError(code if isinstance(code, str) else "bridge_error")
    return data


class ChatGPTSubscriptionClient:
    provider_name = PROVIDER

    def __init__(self, model: str, profile: str, *, timeout_s: int):
        if model not in SUBSCRIPTION_MODELS:
            raise ChatGPTSubscriptionError("unsupported_model")
        self.model = model
        self._profile = profile
        self._timeout_s = timeout_s

    def generate_text(
        self,
        messages: list[LLMMessage],
        *,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        # The subscription route supports developer messages and instructions,
        # but disallows sampling parameters and an explicit output-token limit.
        instructions = []
        turns = []
        for message in messages:
            if message.role == "system" and not turns:
                instructions.append(message.content)
            else:
                role = "developer" if message.role == "system" else message.role
                turns.append({"role": role, "content": message.content})
        if max_tokens is not None:
            instructions.append(f"Keep the answer within approximately {max_tokens} tokens.")
        payload = {"model": self.model, "profile": self._profile, "messages": turns}
        if instructions:
            payload["instructions"] = "\n\n".join(instructions)
        try:
            response = chatgpt_operation("respond", timeout=self._timeout_s, payload=payload)
        except ChatGPTSubscriptionError as error:
            return LLMResponse("", self.provider_name, self.model, error=error.code)
        answer = response.get("text")
        if not isinstance(answer, str) or not answer.strip():
            return LLMResponse("", self.provider_name, self.model, error="invalid response")
        return LLMResponse(answer, self.provider_name, self.model)

    def generate_json(
        self,
        messages: list[LLMMessage],
        *,
        schema: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any] | None, LLMResponse]:
        instruction = "Return one valid JSON object only, without markdown."
        if schema is not None:
            instruction += "\nJSON Schema: " + json.dumps(schema, ensure_ascii=False)
        response = self.generate_text(
            [*messages, LLMMessage("developer", instruction)], max_tokens=max_tokens
        )
        if response.error:
            return None, response
        parsed = extract_json_object(response.text)
        if parsed is None:
            response.error = "invalid JSON response"
        return parsed, response
