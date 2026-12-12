"""Fail-closed password authentication for local Streamlit prototypes."""
from __future__ import annotations
import hashlib
import hmac
import secrets
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError

ITERATIONS = 310_000

def make_password_hash(password: str, salt_hex: str | None = None) -> str:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"

def verify_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt, expected = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256": return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iterations)).hex()
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False

def configured_users() -> list:
    """Return configured accounts, treating an absent secrets.toml as setup-needed."""
    try:
        return list(st.secrets.get("users", []))
    except StreamlitSecretNotFoundError:
        return []

def require_login() -> dict | None:
    users = configured_users()
    if not users:
        st.title("Set up secure employee access")
        st.error("Tracking is locked until account credentials are configured.")
        st.markdown("Follow the **Secure access setup** section in `README.md`, generate password hashes with `python create_auth_user.py`, and save the resulting accounts in `.streamlit/secrets.toml`.")
        return None
    current = st.session_state.get("authenticated_user")
    if current: return current
    st.title("DecMobile · secure sign in")
    with st.form("secure_login"):
        username = st.text_input("Username", max_chars=80).strip().casefold()
        password = st.text_input("Password", type="password", max_chars=256)
        submitted = st.form_submit_button("Sign in", type="primary")
    if submitted:
        for raw in users:
            account = dict(raw)
            if str(account.get("username", "")).casefold() == username and verify_password(password, str(account.get("password_hash", ""))):
                if account.get("role") not in {"manager", "employee"}:
                    st.error("This account has no valid role."); return None
                if account.get("role") == "employee" and not account.get("employee_id"):
                    st.error("This employee account has no assigned profile."); return None
                account.pop("password_hash", None)
                st.session_state["authenticated_user"] = account
                st.rerun()
        st.error("Username or password is incorrect.")
    return None
