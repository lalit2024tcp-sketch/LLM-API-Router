"""Streamlit entry point for the ModelSwitch user interface."""

import streamlit as st

from streamlit_app.gateway_client import check_gateway_health, send_chat_completion


DEFAULT_GATEWAY_URL = "http://127.0.0.1:8000"
MODEL_ALIAS_LABELS = {
    "fast": "Fast",
    "balanced": "Balanced",
    "reasoning": "Reasoning",
}


st.set_page_config(
    page_title="ModelSwitch",
    page_icon="🔀",
    layout="wide",
)

with st.sidebar:
    st.title("ModelSwitch")
    st.caption("Unified access to multiple LLM providers")
    st.divider()
    st.subheader("Gateway configuration")
    st.text_input(
        "Gateway URL",
        value=DEFAULT_GATEWAY_URL,
        key="gateway_base_url",
        help="Base URL of the ModelSwitch FastAPI gateway.",
    )
    st.text_input(
        "Gateway API key",
        type="password",
        key="gateway_api_key",
        help="Held in this Streamlit session for future use.",
    )
    st.selectbox(
        "Model",
        options=MODEL_ALIAS_LABELS,
        format_func=MODEL_ALIAS_LABELS.__getitem__,
        key="selected_model_alias",
        help="Choose a configured ModelSwitch model alias.",
    )
    st.caption("The health check does not send or validate the API key.")

    if st.button("Test Connection", type="primary"):
        is_healthy, feedback = check_gateway_health(st.session_state["gateway_base_url"])
        st.session_state["gateway_connection_feedback"] = (is_healthy, feedback)

    feedback_state = st.session_state.get("gateway_connection_feedback")
    if feedback_state:
        is_healthy, feedback = feedback_state
        if is_healthy:
            st.success(feedback)
        else:
            st.error(feedback)

st.title("Welcome to ModelSwitch")
st.write(
    "ModelSwitch provides a unified interface for working with multiple "
    "large language model (LLM) providers."
)

st.subheader("Getting started")
st.write(
    "Configure the gateway URL and API key in the sidebar, then send a message "
    "below to chat through the ModelSwitch gateway. Use **Test Connection** to "
    "check gateway health; that check does not validate the API key."
)

st.subheader("Chat")


def _render_response_metadata(metadata: object) -> None:
    if not isinstance(metadata, dict):
        return

    details = []
    alias = metadata.get("alias")
    alias_label = MODEL_ALIAS_LABELS.get(alias) if isinstance(alias, str) else None
    if alias_label:
        details.append(f"Alias: {alias_label}")
    for key, label in (("provider", "Provider"), ("provider_model_id", "Provider model")):
        value = metadata.get(key)
        if isinstance(value, str) and value:
            details.append(f"{label}: {value}")
    for key, label in (
        ("latency_ms", "Gateway latency"),
        ("prompt_tokens", "Input tokens"),
        ("completion_tokens", "Output tokens"),
        ("total_tokens", "Total tokens"),
    ):
        value = metadata.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            suffix = " ms" if key == "latency_ms" else ""
            details.append(f"{label}: {value:,}{suffix}")
    if details:
        st.caption(" · ".join(details))


def _fallback_metadata_for_state(metadata: object) -> dict[str, object] | None:
    if metadata is None:
        return None
    return {
        "attempted": metadata.attempted,
        "succeeded": metadata.succeeded,
        "primary_provider": metadata.primary_provider,
        "primary_model_id": metadata.primary_model_id,
        "failure_category": metadata.failure_category,
    }


def _render_fallback_success(fallback: object) -> None:
    if not isinstance(fallback, dict):
        return
    if fallback.get("attempted") is not True or fallback.get("succeeded") is not True:
        return

    primary_provider = fallback.get("primary_provider")
    primary_model_id = fallback.get("primary_model_id")
    primary = ""
    if isinstance(primary_provider, str) and isinstance(primary_model_id, str):
        primary = f" after {primary_provider} / {primary_model_id} failed"
    st.info(f"Fallback used{primary}. The fallback provider completed this response.")


def _render_failure_fallback(fallback: object) -> None:
    if not isinstance(fallback, dict):
        return
    attempted = fallback.get("attempted")
    succeeded = fallback.get("succeeded")
    if attempted is True and succeeded is False:
        primary_provider = fallback.get("primary_provider")
        primary_model_id = fallback.get("primary_model_id")
        primary = "The primary attempt failed. "
        if isinstance(primary_provider, str) and isinstance(primary_model_id, str):
            primary = f"Primary {primary_provider} / {primary_model_id} failed. "
        st.caption(f"{primary}The gateway attempted its fallback, but it also failed.")
    elif attempted is True and succeeded is True:
        st.caption("The gateway reports that fallback succeeded, but the completion still returned an error.")
    elif attempted is False:
        st.caption("The gateway confirms that no fallback was attempted.")


if st.button("Clear conversation"):
    st.session_state["chat_messages"] = []
    st.session_state.pop("chat_error", None)
    st.rerun()

if "chat_messages" not in st.session_state:
    st.session_state["chat_messages"] = []

for chat_message in st.session_state["chat_messages"]:
    with st.chat_message(chat_message["role"]):
        st.markdown(chat_message["content"])
        if chat_message["role"] == "assistant":
            _render_response_metadata(chat_message.get("metadata"))
            _render_fallback_success(chat_message.get("fallback"))

chat_error = st.session_state.get("chat_error")
if chat_error:
    if isinstance(chat_error, dict):
        st.error(chat_error.get("message", "The request could not be completed."))
        _render_failure_fallback(chat_error.get("fallback"))
    else:
        st.error(chat_error)

prompt = st.chat_input("Send a message")
if prompt is not None:
    if not prompt.strip():
        st.warning("Enter a message before sending.")
    else:
        st.session_state.pop("chat_error", None)
        user_message = {"role": "user", "content": prompt}
        st.session_state["chat_messages"].append(user_message)
        selected_alias = st.session_state["selected_model_alias"]
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Waiting for ModelSwitch..."):
                conversation = [
                    {"role": message["role"], "content": message["content"]}
                    for message in st.session_state["chat_messages"]
                ]
                gateway_response, gateway_failure = send_chat_completion(
                    st.session_state["gateway_base_url"],
                    st.session_state.get("gateway_api_key", ""),
                    selected_alias,
                    conversation,
                )
            if gateway_failure:
                fallback_state = _fallback_metadata_for_state(gateway_failure.fallback)
                st.session_state["chat_error"] = {
                    "message": gateway_failure.message,
                    "fallback": fallback_state,
                }
                st.error(gateway_failure.message)
                _render_failure_fallback(fallback_state)
            elif gateway_response is not None:
                assistant_metadata = {
                    "alias": selected_alias,
                    "provider": gateway_response.provider,
                    "provider_model_id": gateway_response.provider_model_id,
                    "latency_ms": gateway_response.latency_ms,
                    "prompt_tokens": gateway_response.prompt_tokens,
                    "completion_tokens": gateway_response.completion_tokens,
                    "total_tokens": gateway_response.total_tokens,
                }
                assistant_message = {
                    "role": "assistant",
                    "content": gateway_response.content,
                    "metadata": assistant_metadata,
                    "fallback": _fallback_metadata_for_state(gateway_response.fallback),
                }
                st.session_state["chat_messages"].append(assistant_message)
                st.markdown(gateway_response.content)
                _render_response_metadata(assistant_metadata)
                _render_fallback_success(assistant_message["fallback"])
