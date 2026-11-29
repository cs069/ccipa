"""Symmetric encryption for secrets stored in the database (OAuth tokens).

Uses Fernet (AES-128-CBC + HMAC-SHA256) via MultiFernet so keys can be rotated:
the first key encrypts, every configured key may decrypt.
"""

from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import Text
from sqlalchemy.types import TypeDecorator

from app.core.config import get_settings


class EncryptionNotConfiguredError(RuntimeError):
    pass


class DecryptionError(RuntimeError):
    pass


@lru_cache
def _fernet() -> MultiFernet:
    raw = get_settings().token_encryption_keys
    keys = [k.strip() for k in raw.split(",") if k.strip()]
    if not keys:
        raise EncryptionNotConfiguredError(
            "TOKEN_ENCRYPTION_KEYS is not configured; generate one with "
            "`python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'`"
        )
    return MultiFernet([Fernet(k.encode()) for k in keys])


def reset_crypto_cache() -> None:
    _fernet.cache_clear()


def encrypt_str(value: str) -> str:
    return _fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_str(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken as exc:  # wrong key or tampered ciphertext
        raise DecryptionError("Unable to decrypt stored secret") from exc


class EncryptedText(TypeDecorator[str]):
    """Column type that transparently encrypts on write and decrypts on read."""

    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: object) -> str | None:
        return None if value is None else encrypt_str(value)

    def process_result_value(self, value: str | None, dialect: object) -> str | None:
        return None if value is None else decrypt_str(value)
