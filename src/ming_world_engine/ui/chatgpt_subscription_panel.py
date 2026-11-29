"""Local player controls for connecting the game's ChatGPT subscription provider."""

from __future__ import annotations

import streamlit as st

from ming_world_engine.llm import LLMConfig
from ming_world_engine.llm.chatgpt_subscription import (
    PROVIDER,
    SUBSCRIPTION_MODELS,
    ChatGPTSubscriptionClient,
    ChatGPTSubscriptionError,
    chatgpt_operation,
    subscription_available,
)
from ming_world_engine.player.llm_runtime import PlayerLLMRuntimeSession, clear_runtime_settings

from .player_load_host import PlayerHostHandle

_CATALOG_KEY = "_player_chatgpt_catalog"
_MODEL_KEY = "chatgpt_subscription_model"


def _catalog() -> tuple[str, tuple[str, ...]]:
    result = chatgpt_operation("models", timeout=45)
    models = result.get("models")
    profile = result.get("profile")
    if not isinstance(models, list) or not isinstance(profile, str) or not profile:
        raise ChatGPTSubscriptionError("sign_in_required")
    available = tuple(model for model in SUBSCRIPTION_MODELS if model in models)
    if not available:
        raise ChatGPTSubscriptionError("no_models")
    return profile, available


def render_chatgpt_subscription(handle: PlayerHostHandle) -> None:
    if st.get_option("server.address") != "127.0.0.1" or not subscription_available():
        return
    generation = handle.generation
    runtime = generation.llm
    with st.sidebar.expander("ChatGPT 套餐"):
        st.caption("启用后，问策会把输入和相关游戏局势发给 ChatGPT，使用你授权的套餐额度。月度命令仍由玩家提交。")
        if runtime.provider == PROVIDER and runtime.connected:
            st.success(f"本局已启用 {runtime.model}")
        sign_in = st.button("Continue with ChatGPT", key="chatgpt_subscription_login")
        restore = st.button("查看已授权模型", key="chatgpt_subscription_restore")
        if sign_in or restore:
            st.session_state.pop(_CATALOG_KEY, None)
            st.session_state.pop(_MODEL_KEY, None)
            try:
                with st.spinner("请在系统浏览器完成授权" if sign_in else "正在查询已授权模型"):
                    if sign_in:
                        result = chatgpt_operation("sign-in", timeout=255)
                        if result.get("sharing") is not True:
                            raise ChatGPTSubscriptionError("sharing_not_enabled")
                    st.session_state[_CATALOG_KEY] = _catalog()
            except ChatGPTSubscriptionError as error:
                st.warning(str(error))
        catalog = st.session_state.get(_CATALOG_KEY)
        if catalog:
            profile, models = catalog
            model = st.selectbox("套餐模型", models, key=_MODEL_KEY)
            if st.button("本局启用 AI 官员", key="chatgpt_subscription_enable"):
                with handle.mutation(generation) as admitted:
                    if not admitted:
                        st.warning("当前局正在处理另一操作。")
                    else:
                        _enable_subscription(runtime, profile=profile, model=model)
                        st.rerun()

        if st.button("断开 ChatGPT", key="chatgpt_subscription_disconnect"):
            with handle.mutation(generation) as admitted:
                if not admitted:
                    st.warning("当前局正在处理另一操作。")
                    return
                try:
                    with st.spinner("正在撤销 ChatGPT 授权"):
                        chatgpt_operation("disconnect", timeout=45)
                except ChatGPTSubscriptionError as error:
                    st.warning(str(error))
                    if error.code == "revocation_failed":
                        st.session_state.pop(_CATALOG_KEY, None)
                        if runtime.provider == PROVIDER:
                            clear_runtime_settings(runtime)
                else:
                    st.session_state.pop(_CATALOG_KEY, None)
                    if runtime.provider == PROVIDER:
                        clear_runtime_settings(runtime)
                    st.rerun()


def _enable_subscription(runtime: PlayerLLMRuntimeSession, *, profile: str, model: str) -> None:
    timeout = 180
    config = LLMConfig(
        provider=PROVIDER,
        model=model,
        base_url="",
        api_key=None,
        temperature=0.4,
        timeout_s=timeout,
        max_output_tokens=1_200,
        cache_enabled=False,
    )
    client = ChatGPTSubscriptionClient(model, profile, timeout_s=timeout)
    clear_runtime_settings(runtime)
    runtime.provider = PROVIDER
    runtime.model = model
    runtime.timeout_s = timeout
    runtime.advisor_mode = "llm"
    runtime.config = config
    runtime.client = client
    runtime.configured = runtime.connected = True
    runtime.status = "ready"
    runtime.message = "本局已启用 ChatGPT 套餐问策。"
