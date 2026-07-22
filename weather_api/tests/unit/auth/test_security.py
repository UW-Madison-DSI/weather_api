"""Unit tests for weather_api.auth.security (key/session generation, admin gate)."""

import hashlib
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from weather_api.auth.security import admin_only, generate_api_key, generate_session_token


class TestGenerateApiKey:
    def test_returns_plain_hashed_prefix(self):
        plain, hashed, prefix = generate_api_key()
        assert plain.startswith("wx_")
        assert hashed == hashlib.sha256(plain.encode()).hexdigest()
        assert len(hashed) == 64

    def test_prefix_matches_real_key(self):
        # Regression: the stored prefix used to be a hardcoded "sk_" that did not
        # match the real "wx_" key. It must now be derived from the real key.
        plain, _, prefix = generate_api_key()
        assert prefix == plain[:12]
        assert prefix.startswith("wx_")
        assert len(prefix) == 12

    def test_keys_are_unique(self):
        assert generate_api_key()[0] != generate_api_key()[0]


class TestGenerateSessionToken:
    def test_returns_nonempty_string(self):
        token = generate_session_token()
        assert isinstance(token, str)
        assert len(token) >= 32

    def test_tokens_are_unique(self):
        assert generate_session_token() != generate_session_token()


class TestAdminOnly:
    def test_allows_admin(self):
        user = SimpleNamespace(is_admin=True)
        assert admin_only(user) is user

    def test_rejects_non_admin(self):
        user = SimpleNamespace(is_admin=False)
        with pytest.raises(HTTPException) as exc:
            admin_only(user)
        assert exc.value.status_code == 403
