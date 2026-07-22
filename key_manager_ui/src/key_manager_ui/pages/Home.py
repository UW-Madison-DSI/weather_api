import os

import httpx
import pandas as pd
import streamlit as st

from key_manager_ui.api_client import safe_get

# Configuration
API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")
MINIMUM_PASSWORD_LENGTH = int(os.environ.get("MINIMUM_PASSWORD_LENGTH", 8))


def get_client():
    return httpx.Client(
        base_url=API_URL,
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"},
    )


st.set_page_config(page_title="HRRR Data API User Portal", layout="wide", page_icon="⛈️")

# --- AUTHENTICATION UI ---
if st.session_state.auth_cookies is None:
    st.title("HRRR Data API User Portal")

    # Show success banners when redirected back after email confirmation or password reset
    if st.query_params.get("registered") == "true":
        st.success("Account confirmed! You can now log in.")
    if st.query_params.get("password_reset") == "true":
        st.success("Password updated! You can now log in.")
    if st.query_params.get("registration_sent") == "true":
        st.success("Check your email for a confirmation link.")

    # If a reset token is present in the URL, show the set-new-password form directly
    reset_token = st.query_params.get("reset_token")
    if reset_token:
        st.subheader("Set New Password")
        with st.form("complete_reset_form"):
            new_pass = st.text_input("New Password", type="password")
            if st.form_submit_button("Set New Password"):
                with httpx.Client(base_url=API_URL) as client:
                    resp = client.post(
                        "/complete-password-reset",
                        data={"token": reset_token, "new_password": new_pass},
                    )
                    if resp.status_code == 200:
                        st.query_params.clear()
                        st.query_params["password_reset"] = "true"
                        st.rerun()
                    else:
                        try:
                            st.error(resp.json().get("detail", "Reset failed."))
                        except Exception:
                            st.error(f"Reset failed (status {resp.status_code}).")
    else:
        choice = st.radio("Choose Action", ["Login", "Register", "Reset Password"], horizontal=True)

        if choice == "Login":
            with st.form("login_form"):
                email = st.text_input("Email")
                password = st.text_input("Password", type="password")
                if st.form_submit_button("Sign In"):
                    with httpx.Client(base_url=API_URL) as client:
                        resp = client.post("/login", data={"email": email, "password": password})
                        if resp.status_code == 200:
                            st.session_state.auth_cookies = resp.cookies
                            st.session_state.user_info = resp.json()
                            st.rerun()
                        else:
                            try:
                                error_detail = resp.json().get("detail", "Unknown error")
                            except Exception:
                                error_detail = f"Server returned HTML (Status: {resp.status_code}). Check your API URL/Mount point."
                            st.error(f"Login failed: {error_detail}")

        elif choice == "Register":
            with st.form("reg_form"):
                reg_email = st.text_input("Email (@wisc.edu)")
                reg_pass = st.text_input(
                    f"Password (minimum {MINIMUM_PASSWORD_LENGTH} characters)", type="password"
                )
                reg_pass_confirm = st.text_input("Confirm Password", type="password")
                if st.form_submit_button("Request Access"):
                    if len(reg_pass) < MINIMUM_PASSWORD_LENGTH:
                        st.error(f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.")
                    elif reg_pass != reg_pass_confirm:
                        st.error("Passwords do not match.")
                    else:
                        with httpx.Client(base_url=API_URL) as client:
                            resp = client.post(
                                "/register", data={"email": reg_email, "password": reg_pass}
                            )
                            if resp.status_code == 200:
                                st.query_params["registration_sent"] = "true"
                                st.rerun()
                            else:
                                st.error(resp.json().get("detail"))

        elif choice == "Reset Password":
            with st.form("request_reset_form"):
                reset_email = st.text_input("Email")
                if st.form_submit_button("Send Reset Link"):
                    with httpx.Client(base_url=API_URL) as client:
                        resp = client.post("/request-password-reset", data={"email": reset_email})
                        if resp.status_code == 200:
                            st.success(
                                resp.json().get(
                                    "message",
                                    "If that email is registered, you'll receive a reset link.",
                                )
                            )
                        else:
                            try:
                                st.error(resp.json().get("detail", "Request failed."))
                            except Exception:
                                st.error(f"Request failed (status {resp.status_code}).")

# --- MAIN DASHBOARD ---
else:
    with st.sidebar:
        st.write(f"Logged in as: **{st.session_state.user_info.get('email')}**")
        if st.button("Logout"):
            with get_client() as client:
                client.get("/logout")
            st.session_state.auth_cookies = None
            st.session_state.user_info = None
            st.rerun()

        st.divider()
        with st.expander("Security Settings"):
            with st.form("reset_pwd_sidebar"):
                st.caption(f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.")
                curr_p = st.text_input("Current Password", type="password")
                new_p = st.text_input("New Password", type="password")
                new_p_confirm = st.text_input("Confirm New Password", type="password")
                if st.form_submit_button("Update Password"):
                    if len(new_p) < MINIMUM_PASSWORD_LENGTH:
                        st.error(
                            f"New password must be at least {MINIMUM_PASSWORD_LENGTH} characters."
                        )
                    elif new_p != new_p_confirm:
                        st.error("New passwords do not match.")
                    else:
                        with get_client() as client:
                            r = client.post(
                                "/reset-password",
                                data={"current_password": curr_p, "new_password": new_p},
                            )
                        if r.status_code == 200:
                            st.success("Password Updated")
                        else:
                            st.error(r.json().get("detail"))

    # Fetch Dashboard Data (safe_get clears the session only on a real 401/403)
    dash_resp = safe_get("/dashboard")
    if dash_resp.status_code != 200:
        st.error("Could not load your dashboard. Please retry in a moment.")
        st.stop()
    data = dash_resp.json()

    st.title("Dashboard")

    # --- SECTION 1: API KEYS (Always visible to everyone) ---
    st.header("Your API Keys")
    if data.get("user_keys"):
        df_keys = pd.DataFrame(data["user_keys"])
        st.table(df_keys)
    else:
        st.info("No active API keys found.")

    if st.button("Generate New Key", type="primary"):
        with get_client() as client:
            gen_resp = client.post("/keys/generate")
            if gen_resp.status_code == 200:
                new_key_data = gen_resp.json()
                st.warning("SAVE THIS KEY NOW! It will not be shown again.")
                key_val = new_key_data.get("value", "")
                hash_val = new_key_data.get("key_hash", "")
                st.code(f"Key:  {key_val}\nHash: {hash_val}", language="text")
                if st.button("I've saved my key"):
                    st.rerun()
            else:
                try:
                    error_detail = gen_resp.json().get("detail", "Unknown error")
                except Exception:
                    error_detail = f"Server returned HTML (Status: {gen_resp.status_code}). Check your API URL/Mount point."
                st.error(f"Login failed: {error_detail}")
