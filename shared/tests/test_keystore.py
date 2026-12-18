import logging

import pytest
from cargoflow_shared.keystore import KeystoreError, SecretBox, last4
from cargoflow_shared.logging import _RedactFilter, redact
from cryptography.fernet import Fernet


def test_round_trip_and_ciphertext_is_not_the_key() -> None:
    box = SecretBox(Fernet.generate_key().decode())
    token = box.encrypt("sk-abcdefghijklmnop1234")
    assert "abcdefghijklmnop" not in token
    assert box.decrypt(token) == "sk-abcdefghijklmnop1234"
    assert last4("sk-abcdefghijklmnop1234") == "1234"


def test_without_a_master_key_nothing_is_stored() -> None:
    box = SecretBox(None)
    assert not box.configured
    with pytest.raises(KeystoreError, match="CARGOFLOW_MASTER_KEY"):
        box.encrypt("sk-abcdefghijklmnop1234")


def test_invalid_master_key_is_refused() -> None:
    with pytest.raises(KeystoreError, match="not a valid"):
        SecretBox("not-a-fernet-key")


def test_master_key_rotation_old_keys_still_decrypt() -> None:
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    token = SecretBox(old).encrypt("sk-abcdefghijklmnop1234")
    rotated = SecretBox(f"{new},{old}")
    assert rotated.decrypt(token) == "sk-abcdefghijklmnop1234"
    with pytest.raises(KeystoreError, match="cannot be decrypted"):
        SecretBox(new).decrypt(token)


def test_log_lines_are_redacted(caplog: pytest.LogCaptureFixture) -> None:
    assert "sk-proj-abcdefgh12345678" not in redact("calling with sk-proj-abcdefgh12345678 now")
    record = logging.LogRecord("x", logging.INFO, "f", 1, "key %s", ("sk-ant-abcdefgh12345678",), None)
    _RedactFilter().filter(record)
    assert "abcdefgh" not in record.getMessage()


def test_a_registered_secret_is_masked_even_without_a_key_shape() -> None:
    SecretBox(Fernet.generate_key().decode()).encrypt("plain-looking-secret-value")
    assert redact("oops plain-looking-secret-value") == "oops ***"
