import streamlit as st

st.set_page_config(page_title="HRRR Data API User Portal", layout="wide")

st.markdown(
    "<style>#MainMenu {visibility: hidden;}</style>",
    unsafe_allow_html=True,
)

if "auth_cookies" not in st.session_state:
    st.session_state.auth_cookies = None
if "user_info" not in st.session_state:
    st.session_state.user_info = None

# Hide sidebar entirely when not logged in
if st.session_state.auth_cookies is None:
    st.markdown(
        """<style>
        [data-testid="stSidebar"] {display: none;}
        [data-testid="collapsedControl"] {display: none;}
        </style>""",
        unsafe_allow_html=True,
    )

is_admin = bool((st.session_state.user_info or {}).get("is_admin"))

pages = [st.Page("pages/Home.py", title="Dashboard", default=True)]
if is_admin:
    pages += [
        st.Page("pages/1_Admin_User_Management.py", title="Admin: User Management"),
        st.Page("pages/2_Admin_Key_Usage.py", title="Admin: Key Usage"),
        st.Page("pages/3_Admin_Raster_Catalog.py", title="Admin: Raster Catalog"),
        st.Page("pages/4_Admin_Batch_Jobs.py", title="Admin: Batch Jobs"),
    ]

st.navigation(pages).run()
