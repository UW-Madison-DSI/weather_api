import os
import httpx
import pandas as pd
import streamlit as st


# Configuration
API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")
MINIMUM_PASSWORD_LENGTH = int(os.environ.get("MINIMUM_PASSWORD_LENGTH", 8))


def get_client():
    return httpx.Client(
        base_url=API_URL, 
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"}
    )


st.set_page_config(page_title="HRRR Data API Portal", layout="wide")

st.markdown(
    "<style>#MainMenu {visibility: hidden;}</style>",
    unsafe_allow_html=True,
)

if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None



# --- AUTHENTICATION UI ---
if st.session_state.auth_cookies is None:
    st.title("HRRR Data API Portal")

    # Show success banners when redirected back after email confirmation or password reset
    if st.query_params.get("registered") == "true":
        st.success("Account confirmed! You can now log in.")
    if st.query_params.get("password_reset") == "true":
        st.success("Password updated! You can now log in.")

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
                        data={"token": reset_token, "new_password": new_pass}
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
                reg_email = st.text_input("Email (@wisc.edu)")
                reg_pass = st.text_input(f"Password (minimum {MINIMUM_PASSWORD_LENGTH} characters)", type="password")
                reg_pass_confirm = st.text_input("Confirm Password", type="password")
                if st.form_submit_button("Request Access"):
                    if len(reg_pass) < MINIMUM_PASSWORD_LENGTH:
                        st.error(f"Password must be at least {MINIMUM_PASSWORD_LENGTH} characters.")
                    elif reg_pass != reg_pass_confirm:
                        st.error("Passwords do not match.")
                    else:
                        with httpx.Client(base_url=API_URL) as client:
                            resp = client.post("/register", data={"email": reg_email, "password": reg_pass})
                            if resp.status_code == 200:
                                st.success("Check your email for a confirmation link.")
                            else:
                                st.error(resp.json().get('detail'))

        elif choice == "Reset Password":
            with st.form("request_reset_form"):
                reset_email = st.text_input("Email")
                if st.form_submit_button("Send Reset Link"):
                    with httpx.Client(base_url=API_URL) as client:
                        resp = client.post("/request-password-reset", data={"email": reset_email})
                        if resp.status_code == 200:
                            st.success(resp.json().get("message", "If that email is registered, you'll receive a reset link."))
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

    st.title(f"Dashboard")

    # --- SECTION 1: API KEYS (Always visible to everyone) ---
    st.header("Your API Keys")
    if data.get('user_keys'):
        # Convert to DataFrame for a cleaner look
        df_keys = pd.DataFrame(data['user_keys'])
        st.table(df_keys)
    else:
        st.info("No active API keys found.")

    if st.button("Generate New Key", type="primary"):
        with get_client() as client:
            gen_resp = client.post("/keys/generate")
            if gen_resp.status_code == 200:
                new_key_data = gen_resp.json()
                st.warning("SAVE THIS KEY NOW! It will not be shown again.")
                key_val = new_key_data.get('value', '')
                hash_val = new_key_data.get('key_hash', '')
                st.code(f"Key:  {key_val}\nHash: {hash_val}", language="text")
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
        st.header("Admin Console")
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

        st.divider()

        # --- SECTION 3: API KEY USAGE ---
        _col_key_hdr, _col_key_btn = st.columns([8, 1])
        _col_key_hdr.subheader("API Key Usage")
        _col_key_btn.button("Refresh", key="refresh_keys")
        with get_client() as client:
            keys_resp = client.get("/all-keys")
        if keys_resp.status_code == 200:
            keys_data = keys_resp.json().get("keys", [])
            if keys_data:
                df_all_keys = pd.DataFrame(keys_data)
                # Put user_email first for readability
                col_order = ["user_email", "key_id", "prefix", "tier", "key_type",
                             "is_active", "created", "expiry", "last_used"]
                col_order = [c for c in col_order if c in df_all_keys.columns]
                st.dataframe(df_all_keys[col_order], use_container_width=True)
            else:
                st.info("No API keys have been generated yet.")
        else:
            st.error("Could not load key usage data.")

        st.divider()

        # --- SECTION 4: RASTER CATALOG ---
        _col_cat_hdr, _col_cat_btn = st.columns([8, 1])
        _col_cat_hdr.subheader("Raster Catalog")
        _col_cat_btn.button("Refresh", key="refresh_catalog")
        with get_client() as client:
            cat_resp = client.get("/catalog-stats")
        if cat_resp.status_code == 200:
            cat_data = cat_resp.json()
            summary = cat_data.get("summary", {})

            col1, col2, col3 = st.columns(3)
            col1.metric("Total Tiles", f"{summary.get('total_tiles', 0):,}")
            oldest = summary.get("oldest_timepoint", "")
            newest = summary.get("newest_timepoint", "")
            col2.metric("Oldest Timepoint", oldest[:16].replace("T", " ") if oldest else "—")
            col3.metric("Newest Timepoint", newest[:16].replace("T", " ") if newest else "—")

            by_var = cat_data.get("by_variable", [])
            if by_var:
                df_cat = pd.DataFrame(by_var)

                # Bar chart: total tiles per variable
                chart_df = df_cat.groupby("data_var")["tile_count"].sum().rename("Tiles")
                st.bar_chart(chart_df)

                # Storage type breakdown if mixed
                if df_cat["storage_type"].nunique() > 1:
                    st.caption("Breakdown by variable and storage type")
                    pivot = df_cat.pivot_table(
                        index="data_var", columns="storage_type",
                        values="tile_count", aggfunc="sum", fill_value=0
                    )
                    st.bar_chart(pivot)

                st.caption("Full detail")
                st.dataframe(df_cat, use_container_width=True)
        elif cat_resp.status_code == 503:
            st.warning(f"Raster catalog unavailable: {cat_resp.json().get('detail')}")
        else:
            st.error("Could not load catalog statistics.")
