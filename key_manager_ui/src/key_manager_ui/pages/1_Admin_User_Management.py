import os
import httpx
import pandas as pd
import streamlit as st

API_URL = os.environ.get("API_URL", "http://weatherapi:80/admin")


def get_client():
    return httpx.Client(
        base_url=API_URL,
        cookies=st.session_state.auth_cookies,
        headers={"Accept": "application/json"},
    )


st.set_page_config(page_title="Admin: User Management", layout="wide", page_icon="⛈️")

st.markdown(
    "<style>#MainMenu {visibility: hidden;}</style>",
    unsafe_allow_html=True,
)

# --- SESSION STATE INIT ---
if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None
for _key, _default in [
    ("um_search", ""),
    ("um_search_type", "email"),
    ("um_page", 1),
    ("um_page_size", 50),
]:
    if _key not in st.session_state:
        st.session_state[_key] = _default

# --- AUTH GATE ---
if st.session_state.auth_cookies is None:
    st.warning("You must be logged in to access this page.")
    st.stop()

if not st.session_state.user_info.get("is_admin"):
    st.error("Admin access required.")
    st.stop()

# --- DIALOG AND HELPER DEFINITIONS ---

@st.dialog("Confirm: Promote to Admin")
def promote_dialog(user_ids: list):
    st.warning(f"Grant admin privileges to {len(user_ids)} user(s)?")
    st.caption("User IDs: " + ", ".join(str(i) for i in user_ids))
    if st.button("Confirm Promote", type="primary"):
        errors = []
        for uid in user_ids:
            with get_client() as client:
                r = client.post(f"/users/{uid}/promote")
            if r.status_code != 200:
                errors.append(f"User {uid}: {r.json().get('detail', 'error')}")
        if errors:
            st.error("\n".join(errors))
        else:
            st.success(f"Promoted {len(user_ids)} user(s) to admin.")
            st.rerun()


@st.dialog("Confirm: Delete Users")
def delete_users_dialog(user_ids: list):
    st.error(
        f"DANGER: Permanently delete {len(user_ids)} user(s) "
        "and all their API keys and sessions."
    )
    st.caption("User IDs: " + ", ".join(str(i) for i in user_ids))
    confirm_text = st.text_input('Type "DELETE" to confirm')
    if st.button("Delete permanently", type="primary"):
        if confirm_text != "DELETE":
            st.error('You must type "DELETE" exactly.')
        else:
            with get_client() as client:
                r = client.post("/users/bulk-delete", json={"user_ids": user_ids})
            if r.status_code == 200:
                st.success(r.json().get("message", "Users deleted."))
                st.rerun()
            else:
                st.error(r.json().get("detail", "Deletion failed."))


@st.dialog("Confirm: Deactivate Key")
def deactivate_key_dialog(key_id: int, preview: str):
    st.warning(f"Deactivate key `{preview}`? The key will stop working but can be reactivated.")
    if st.button("Deactivate Key", type="primary"):
        with get_client() as client:
            r = client.post(f"/keys/{key_id}/deactivate")
        if r.status_code == 200:
            st.success("Key deactivated.")
            st.rerun()
        else:
            st.error(r.json().get("detail", "Failed."))


@st.dialog("Confirm: Permanently Delete Key")
def delete_key_dialog(key_id: int, preview: str):
    st.error(f"DANGER: Permanently delete key `{preview}`? This cannot be undone.")
    if st.button("Delete Key Permanently", type="primary"):
        with get_client() as client:
            r = client.post(f"/keys/{key_id}/delete")
        if r.status_code == 200:
            st.success("Key deleted.")
            st.rerun()
        else:
            st.error(r.json().get("detail", "Failed."))


def _render_key_row(key: dict):
    k_col1, k_col2, k_col3 = st.columns([6, 1, 1])
    status = "Active" if key["is_active"] else "Inactive"
    status_color = "green" if key["is_active"] else "red"
    last_used = key.get("last_used") or "Never"
    k_col1.markdown(
        f"**`{key['key_hash_preview']}`**  "
        f"Tier: `{key['tier']}`  "
        f"Last used: `{last_used}`  "
        f":{status_color}[{status}]"
    )
    with k_col2:
        if key["is_active"]:
            if st.button("Deactivate", key=f"deact_{key['id']}"):
                deactivate_key_dialog(key["id"], key["key_hash_preview"])
        else:
            if st.button("Reactivate", key=f"react_{key['id']}"):
                with get_client() as client:
                    r = client.post(f"/keys/{key['id']}/reactivate")
                if r.status_code == 200:
                    st.success("Key reactivated.")
                    st.rerun()
                else:
                    st.error(r.json().get("detail", "Failed."))
    with k_col3:
        if st.button("Delete", key=f"del_key_{key['id']}", type="primary"):
            delete_key_dialog(key["id"], key["key_hash_preview"])


# --- SIDEBAR ---
with st.sidebar:
    st.write(f"Logged in as: **{st.session_state.user_info.get('email')}**")
    if st.button("Logout"):
        with get_client() as client:
            client.get("/logout")
        st.session_state.auth_cookies = None
        st.session_state.user_info = None
        st.rerun()

# --- PAGE TITLE ---
st.title("Admin: User Management")

# --- SEARCH BAR ---
col_type, col_input, col_btn = st.columns([2, 5, 1], vertical_alignment="bottom")
with col_type:
    search_type = st.selectbox(
        "Search by",
        options=["email", "key_prefix"],
        format_func=lambda x: "Email" if x == "email" else "Key Hash Prefix",
        index=0 if st.session_state.um_search_type == "email" else 1,
        key="search_type_input",
    )
with col_input:
    search_query = st.text_input(
        "Search",
        value=st.session_state.um_search,
        placeholder="Enter email fragment or key hash prefix...",
        label_visibility="collapsed",
        key="search_query_input",
    )
with col_btn:
    search_clicked = st.button("Search", type="primary")

if search_clicked:
    st.session_state.um_search = search_query
    st.session_state.um_search_type = search_type
    st.session_state.um_page = 1
    st.rerun()

# --- FETCH USERS ---
with get_client() as client:
    resp = client.get(
        "/users",
        params={
            "search": st.session_state.um_search or None,
            "search_type": st.session_state.um_search_type,
            "page": st.session_state.um_page,
            "page_size": st.session_state.um_page_size,
        },
    )

if resp.status_code != 200:
    st.error(f"Failed to load users: {resp.status_code}")
    st.stop()

result = resp.json()
users_data = result.get("users", [])
total_pages = result.get("pages", 1)
total_users = result.get("total", 0)

# --- RESULTS TABLE ---
selected_user_ids = []
if not users_data:
    st.info("No users found.")
else:
    df = pd.DataFrame(users_data)
    column_config = {
        "id": st.column_config.NumberColumn("ID", width="small"),
        "email": st.column_config.TextColumn("Email"),
        "is_admin": st.column_config.CheckboxColumn("Admin"),
        "key_count": st.column_config.NumberColumn("Keys"),
        "key_count_limit": st.column_config.NumberColumn("Key Limit"),
        "created": st.column_config.TextColumn("Created"),
    }
    event = st.dataframe(
        df,
        width='stretch',
        hide_index=True,
        column_config=column_config,
        on_select="rerun",
        selection_mode="multi-row",
        key="users_table",
    )
    selected_rows = event.selection.rows
    selected_user_ids = df.iloc[selected_rows]["id"].tolist() if selected_rows else []

# --- PAGINATION ---
col_prev, col_info, col_next = st.columns([1, 4, 1])
with col_prev:
    if st.button("← Previous", disabled=(st.session_state.um_page <= 1)):
        st.session_state.um_page -= 1
        st.rerun()
with col_info:
    st.caption(
        f"Page {st.session_state.um_page} of {total_pages}  |  {total_users:,} total users"
        + (f"  |  {len(selected_user_ids)} selected" if selected_user_ids else "")
    )
with col_next:
    if st.button("Next →", disabled=(st.session_state.um_page >= total_pages)):
        st.session_state.um_page += 1
        st.rerun()

# --- BULK ACTIONS ---
st.divider()
st.subheader("Actions on Selected Users")
nothing_selected = len(selected_user_ids) == 0

col_promote, col_delete, _ = st.columns([2, 2, 6])
with col_promote:
    promote_clicked = st.button(
        f"Promote to Admin ({len(selected_user_ids)})",
        disabled=nothing_selected,
    )
with col_delete:
    delete_clicked = st.button(
        f"Delete Users ({len(selected_user_ids)})",
        disabled=nothing_selected,
        type="primary",
    )

if promote_clicked:
    promote_dialog(selected_user_ids)
if delete_clicked:
    delete_users_dialog(selected_user_ids)

# --- KEY MANAGEMENT ---
st.divider()
st.subheader("Key Management")

if len(selected_user_ids) == 1 and users_data:
    target_id = selected_user_ids[0]
    target_email = next(
        (u["email"] for u in users_data if u["id"] == target_id), str(target_id)
    )
    with st.expander(f"Keys for {target_email}", expanded=True):
        with get_client() as client:
            keys_resp = client.get(f"/users/{target_id}/keys")
        if keys_resp.status_code != 200:
            st.error("Could not load keys.")
        else:
            keys_data = keys_resp.json().get("keys", [])
            if not keys_data:
                st.info("This user has no API keys.")
            else:
                for key in keys_data:
                    _render_key_row(key)
elif len(selected_user_ids) > 1:
    st.info("Select a single user to manage their API keys.")
else:
    st.info("Select a user from the table above to manage their keys.")
