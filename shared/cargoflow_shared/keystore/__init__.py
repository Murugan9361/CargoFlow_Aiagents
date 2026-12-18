"""Encrypts API keys at rest with Fernet. The master key comes from the environment only.

CARGOFLOW_MASTER_KEY may hold several comma-separated keys: the first encrypts, all can decrypt,
which is how the master key is rotated.
"""

import os

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from cargoflow_shared.logging import register_secret

ENV = "CARGOFLOW_MASTER_KEY"


class KeystoreError(Exception):
    pass


class SecretBox:
    def __init__(self, master_keys: str | None) -> None:
        self._fernet: MultiFernet | None = None
        keys = [k.strip() for k in (master_keys or "").split(",") if k.strip()]
        if keys:
            try:
                self._fernet = MultiFernet([Fernet(k) for k in keys])
            except (ValueError, TypeError):
                raise KeystoreError(f"{ENV} is not a valid Fernet key") from None

    @classmethod
    def from_env(cls) -> "SecretBox":
        return cls(os.environ.get(ENV))

    @property
    def configured(self) -> bool:
        return self._fernet is not None

    def encrypt(self, plaintext: str) -> str:
        if self._fernet is None:
            raise KeystoreError(f"{ENV} is not set, so keys cannot be stored")
        register_secret(plaintext)
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        if self._fernet is None:
            raise KeystoreError(f"{ENV} is not set")
        try:
            value = self._fernet.decrypt(token.encode()).decode()
        except InvalidToken:
            raise KeystoreError("stored key cannot be decrypted with the current master key") from None
        register_secret(value)
        return value


def last4(key: str) -> str:
    return key[-4:]
