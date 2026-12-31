from __future__ import annotations

from cryptography.fernet import Fernet

from app.core.config import settings

_fernet: Fernet | None = None


def _get_fernet() -> Fernet:
    global _fernet
    if _fernet is None:
        settings.ensure_dirs()
        path = settings.secret_key_path
        if not path.exists():
            path.write_bytes(Fernet.generate_key())
        _fernet = Fernet(path.read_bytes().strip())
    return _fernet


def encrypt_secret(value: str) -> str:
    if not value:
        return ""
    return _get_fernet().encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_secret(value: str) -> str:
    if not value:
        return ""
    return _get_fernet().decrypt(value.encode("ascii")).decode("utf-8")


def mask_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:3]}****{value[-4:]}"
