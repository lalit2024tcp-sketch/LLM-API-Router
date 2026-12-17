"""Streamlit entry point for the ModelSwitch user interface."""

import streamlit as st


st.set_page_config(
    page_title="ModelSwitch",
    page_icon="🔀",
    layout="wide",
)

with st.sidebar:
    st.title("ModelSwitch")
    st.caption("Unified access to multiple LLM providers")
    st.divider()
    st.subheader("Configuration")
    st.caption("Configuration options will be available here in a future phase.")

st.title("Welcome to ModelSwitch")
st.write(
    "ModelSwitch provides a unified interface for working with multiple "
    "large language model (LLM) providers."
)

st.subheader("Getting started")
st.write(
    "This interface is the starting point for the ModelSwitch web application. "
    "Use the sidebar for future configuration options. Chat and gateway "
    "features will be added in a later phase."
)
