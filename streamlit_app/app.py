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
if st.button("Clear conversation"):
    st.session_state["chat_messages"] = []
    st.session_state.pop("chat_error", None)
    st.rerun()

if "chat_messages" not in st.session_state:
    st.session_state["chat_messages"] = []

for chat_message in st.session_state["chat_messages"]:
    with st.chat_message(chat_message["role"]):
        st.markdown(chat_message["content"])

chat_error = st.session_state.get("chat_error")
if chat_error:
    with st.chat_message("assistant"):
        st.error(chat_error)

prompt = st.chat_input("Send a message")
if prompt is not None:
    if not prompt.strip():
        st.warning("Enter a message before sending.")
    else:
        st.session_state.pop("chat_error", None)
        user_message = {"role": "user", "content": prompt}
        st.session_state["chat_messages"].append(user_message)
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("Waiting for ModelSwitch..."):
                assistant_content, error_message = send_chat_completion(
                    st.session_state["gateway_base_url"],
                    st.session_state.get("gateway_api_key", ""),
                    st.session_state["selected_model_alias"],
                    st.session_state["chat_messages"],
                )
            if error_message:
                st.session_state["chat_error"] = error_message
                st.error(error_message)
            elif assistant_content is not None:
                assistant_message = {"role": "assistant", "content": assistant_content}
                st.session_state["chat_messages"].append(assistant_message)
                st.markdown(assistant_content)
