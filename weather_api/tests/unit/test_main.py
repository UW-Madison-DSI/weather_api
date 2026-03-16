"""Unit tests for weather_api.main — API key verification and key gating."""
import hashlib
import pytest
from fastapi import HTTPException

from weather_api.main import verify_hashed_key, get_api_key


# The key whose SHA-256 hash is hardcoded in main.py as authorised.
# SHA-256("password") = 5e884898da28047151d0e56f8dc6292773603d0d6aabbdd62a11ef721d1542d8
VALID_KEY = "password"
INVALID_KEY = "wrong-key"


class TestVerifyHashedKey:
    def test_valid_key_returns_true(self):
        assert verify_hashed_key(VALID_KEY) is True

    def test_invalid_key_returns_false(self):
        assert verify_hashed_key(INVALID_KEY) is False

    def test_empty_string_returns_false(self):
        assert verify_hashed_key("") is False

    def test_near_miss_key_returns_false(self):
        """A key that is one character off must not be accepted."""
        assert verify_hashed_key(VALID_KEY + "x") is False
        assert verify_hashed_key(VALID_KEY[:-1]) is False

    def test_hash_comparison_is_case_sensitive(self):
        assert verify_hashed_key(VALID_KEY.upper()) is False

    def test_key_is_compared_by_hash_not_plain_text(self):
        """Passing the raw SHA-256 hex digest as the key must be rejected —
        it would only be accepted if the hash of the hash were in the list."""
        raw_hash = hashlib.sha256(VALID_KEY.encode()).hexdigest()
        assert verify_hashed_key(raw_hash) is False

    def test_whitespace_variants_rejected(self):
        assert verify_hashed_key(f" {VALID_KEY}") is False
        assert verify_hashed_key(f"{VALID_KEY} ") is False
        assert verify_hashed_key(f"{VALID_KEY}\n") is False


class TestGetApiKey:
    def test_valid_key_is_returned(self):
        result = get_api_key(VALID_KEY)
        assert result == VALID_KEY

    def test_invalid_key_raises_http_403(self):
        with pytest.raises(HTTPException) as exc_info:
            get_api_key(INVALID_KEY)
        assert exc_info.value.status_code == 403

    def test_403_detail_mentions_invalid_key(self):
        with pytest.raises(HTTPException) as exc_info:
            get_api_key(INVALID_KEY)
        assert "Invalid API Key" in exc_info.value.detail

    def test_empty_key_raises_403(self):
        with pytest.raises(HTTPException) as exc_info:
            get_api_key("")
        assert exc_info.value.status_code == 403
