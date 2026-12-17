"""Streamlit entry point for the ModelSwitch user interface."""

import streamlit as st

from streamlit_app.gateway_client import check_gateway_health


DEFAULT_GATEWAY_URL = "http://127.0.0.1:8000"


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
    "Configure the gateway URL and optionally enter an API key in the sidebar. "
    "Use **Test Connection** to check whether the gateway health endpoint is "
    "reachable and healthy. A successful check does not validate the API key."
)
