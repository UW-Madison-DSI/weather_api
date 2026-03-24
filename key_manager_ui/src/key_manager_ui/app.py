import os
import httpx
import pandas as pd
import streamlit as st


# Configuration
API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")


def get_client():
    return httpx.Client(
        base_url=API_URL, 
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"}
    )


st.set_page_config(page_title="HRRR Data API Portal", layout="wide")

if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None



# --- AUTHENTICATION UI ---
if st.session_state.auth_cookies is None:
    st.title("🔐 HRRR Data API Portal")

    # Show success banner when redirected back after email confirmation
    if st.query_params.get("registered") == "true":
        st.success("Account confirmed! You can now log in.")

    # We use a selectbox or radio to switch between Login, Register, and Reset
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
                            error_detail = resp.json().get('detail', 'Unknown error')
                        except Exception:
                            error_detail = f"Server returned HTML (Status: {resp.status_code}). Check your API URL/Mount point."

                        st.error(f"Login failed: {error_detail}")

    elif choice == "Register":
        with st.form("reg_form"):
            reg_email = st.text_input("Email")
            reg_pass = st.text_input("Password", type="password")
            if st.form_submit_button("Request Access"):
                with httpx.Client(base_url=API_URL) as client:
                    resp = client.post("/register", data={"email": reg_email, "password": reg_pass})
                    if resp.status_code == 200:
                        st.success("Check your email for a confirmation link.")
                    else:
                        st.error(resp.json().get('detail'))

    elif choice == "Reset Password":
        st.info("Note: You must know your current password to reset it via this portal.")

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
                curr_p = st.text_input("Current Password", type="password")
                new_p = st.text_input("New Password", type="password")
                if st.form_submit_button("Update Password"):
                    with get_client() as client:
                        r = client.post("/reset-password", data={"current_password": curr_p, "new_password": new_p})
                        if r.status_code == 200:
                            st.success("Password Updated")
                        else:
                            st.error(r.json().get("detail"))

    # Fetch Dashboard Data
    with get_client() as client:
        dash_resp = client.get("/dashboard")
        if dash_resp.status_code != 200:
            st.session_state.auth_cookies = None
            st.rerun()
        data = dash_resp.json()

    st.title(f"👋 Dashboard")

    # --- SECTION 1: API KEYS (Always visible to everyone) ---
    st.header("🔑 Your API Keys")
    if data.get('user_keys'):
        # Convert to DataFrame for a cleaner look
        df_keys = pd.DataFrame(data['user_keys'])
        st.table(df_keys)
    else:
        st.info("No active API keys found.")

    if st.button("➕ Generate New Key", type="primary"):
        with get_client() as client:
            gen_resp = client.post("/keys/generate")
            if gen_resp.status_code == 200:
                new_key_data = gen_resp.json()
                st.warning("⚠️ SAVE THIS KEY NOW! It will not be shown again.")
                st.code(new_key_data['value'], language="text")
                if st.button("I've saved my key"):
                    st.rerun()
            else:
                try:
                    error_detail = gen_resp.json().get('detail', 'Unknown error')
                except Exception:
                    error_detail = f"Server returned HTML (Status: {gen_resp.status_code}). Check your API URL/Mount point."
                
                st.error(f"Login failed: {error_detail}")

    st.divider()

    # --- SECTION 2: ADMIN CONSOLE (Only visible to Admins) ---
    if data['role'] == "admin":
        st.header("🛠️ Admin Console")
        st.subheader("User Directory")
        if data.get('users'):
            df_users = pd.DataFrame(data['users'])
            st.dataframe(df_users, use_container_width=True)

            with st.expander("Manage Users"):
                u_to_del = st.selectbox("Select User ID to Delete", options=[u['id'] for u in data['users']])
                
                @st.dialog("Confirm Deletion")
                def delete_user_dialog(user_id):
                    st.error(f"DANGER: Permanent deletion of User ID: {user_id}")
                    if st.button("I understand, delete now", type="primary"):
                        with get_client() as client:
                            del_res = client.post(f"/users/{user_id}/delete")
                            if del_res.status_code == 200:
                                st.success("User deleted")
                                st.rerun()
                            else:
                                try:
                                    error_detail = del_res.json().get('detail', 'Unknown error')
                                except Exception:
                                    error_detail = f"Server returned HTML (Status: {del_res.status_code}). Check your API URL/Mount point."
                                
                                st.error(f"Login failed: {error_detail}: {del_res.json()}")

                if st.button("Delete User", key="del_btn"):
                    delete_user_dialog(u_to_del)
