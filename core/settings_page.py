"""Model configuration for a local ResearchMate installation."""
import streamlit as st

from core import config, model_settings
from generation import live

_PROVIDERS = {"tongji": "同济大学 AGI", "qwen": "阿里云百炼（Qwen）",
              "custom": "自定义 OpenAI 兼容接口"}
_KEYS = {"tongji": "TONGJI_API_KEY", "qwen": "QWEN_API_KEY", "custom": "CUSTOM_API_KEY"}
_MODELS = {"tongji": "TONGJI_MODEL", "qwen": "QWEN_MODEL", "custom": "CUSTOM_MODEL"}
_DEFAULTS = {"tongji": "DeepSeek-V4.1-Flash", "qwen": "qwen-plus", "custom": ""}


def render(task_id: str) -> None:
    st.title("模型设置")
    st.caption("用于 AI 搜索、论文大意和辅助写作。设置保存在本机。")
    if message := st.session_state.pop("model-settings-notice", None):
        st.success(message)
    settings = config.load_settings()
    current = settings.get("LLM_PROVIDER", "qwen")
    if current not in _PROVIDERS:
        current = "qwen"
    with st.container(border=True):
        provider = st.selectbox("模型服务商", list(_PROVIDERS),
                                index=list(_PROVIDERS).index(current), format_func=_PROVIDERS.get)
        key_field = _KEYS[provider]
        model_field = _MODELS[provider]
        model = st.text_input("模型 ID", value=settings.get(model_field, _DEFAULTS[provider]),
                              key=f"model-id:{provider}")
        if provider == "custom":
            url = st.text_input("API Base URL", value=settings.get("CUSTOM_API_URL", ""),
                                placeholder="https://api.openai.com/v1", key="custom-api-url")
        elif provider == "qwen":
            workspace = st.text_input("北京业务空间 ID（可选）",
                                      value=settings.get("QWEN_WORKSPACE_ID", ""), key="qwen-workspace")
        has_key = bool(settings.get(key_field))
        secret_widget = f"model-key:{provider}"
        if st.session_state.pop("clear-model-key-input", None) == provider:
            st.session_state.pop(secret_widget, None)
        secret = st.text_input("API Key", type="password", key=secret_widget,
                               placeholder="已配置，留空沿用" if has_key else "输入你的 API Key")
        st.caption("密钥仅保存在本机模型设置中。测试连接会发送一条简短测试消息，可能产生少量用量。")
        values = model_settings.read()
        values.update({"LLM_PROVIDER": provider, model_field: model.strip()})
        if secret:
            values[key_field] = secret.strip()
        elif has_key:
            values[key_field] = settings[key_field]
        if provider == "custom":
            values["CUSTOM_API_URL"] = url.strip()
        elif provider == "qwen":
            values["QWEN_WORKSPACE_ID"] = workspace.strip()
        candidate = {**settings, **values}
        save, test, remove = st.columns(3)
        if save.button("保存设置", type="primary", width="stretch"):
            try:
                live.configuration(candidate)
                if not live.valid_api_key(candidate.get(key_field, "")):
                    raise ValueError("请输入有效的 API Key。")
                model_settings.save(values)
                st.session_state["model-settings-notice"] = "模型设置已保存。"
                st.session_state["clear-model-key-input"] = provider
                st.rerun()
            except (ValueError, OSError) as error:
                st.error(str(error))
        if test.button("测试连接", width="stretch"):
            try:
                with st.spinner("正在测试连接…"):
                    live.test_connection(candidate)
                st.success("连接成功，模型可用。")
            except (ValueError, RuntimeError) as error:
                st.error(str(error))
        if remove.button("清除密钥", width="stretch", disabled=not has_key):
            stored = model_settings.read()
            stored[key_field] = ""
            model_settings.save(stored)
            st.session_state["model-settings-notice"] = "该服务商的密钥已清除。"
            st.session_state["clear-model-key-input"] = provider
            st.rerun()
        st.divider()
        try:
            _, endpoint = live.configuration(candidate)
            st.caption(f"请求地址 · {endpoint}")
        except ValueError:
            pass
