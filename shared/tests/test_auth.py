import pytest

from cargoflow_shared.auth import InvalidTokenError, create_token, decode_token

SECRET = "test-secret-that-is-at-least-32-bytes"


def test_round_trip() -> None:
    assert decode_token(create_token("admin", SECRET), SECRET)["sub"] == "admin"


def test_wrong_secret() -> None:
    with pytest.raises(InvalidTokenError):
        decode_token(create_token("admin", SECRET), "another-secret-that-is-32-bytes!!")


def test_expired() -> None:
    with pytest.raises(InvalidTokenError):
        decode_token(create_token("admin", SECRET, ttl_minutes=-1), SECRET)
