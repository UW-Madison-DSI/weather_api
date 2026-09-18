"""Shared HTTP client for the admin UI.

Every page's first action is an API call, so a transient backend blip must not
crash the page or silently log the admin out. ``safe_get`` centralises that
resilience: transport failures and 5xx are surfaced as messages, and only a
genuine auth failure (401/403) clears the session.
"""

import os

import httpx
import streamlit as st

API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")


def get_client() -> httpx.Client:
    """httpx client carrying the logged-in admin's session cookies."""
    return httpx.Client(
        base_url=API_URL,
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"},
    )


def safe_get(path: str, **kwargs) -> httpx.Response:
    """GET ``path`` tolerating a flaky backend.

    - Transport error (API unreachable) -> show a message and halt this run.
    - 401/403 -> the session really is invalid: clear it and return to login.
    - Any other status is returned unchanged for the caller to handle.
    """
    try:
        with get_client() as client:
            resp = client.get(path, **kwargs)
    except httpx.RequestError:
        st.error("The API is unreachable right now. Please retry in a moment.")
        st.stop()

    if resp.status_code in (401, 403):
        st.session_state.auth_cookies = None
        st.session_state.user_info = None
        st.warning("Your session has expired. Please log in again.")
        st.rerun()

    return resp
