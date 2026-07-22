"""Unit tests for weather_api.auth.password (bcrypt password hashing)."""

from weather_api.auth.password import hash_password, verify_password


def test_hash_verify_roundtrip():
    hashed = hash_password("correct horse battery staple")
    assert verify_password("correct horse battery staple", hashed) is True


def test_verify_rejects_wrong_password():
    hashed = hash_password("secret-value")
    assert verify_password("not-the-password", hashed) is False


def test_hash_is_not_plaintext():
    assert hash_password("secret-value") != "secret-value"


def test_hashes_are_salted():
    # Same input hashed twice must differ (random salt), yet both verify.
    h1 = hash_password("same-input")
    h2 = hash_password("same-input")
    assert h1 != h2
    assert verify_password("same-input", h1)
    assert verify_password("same-input", h2)
