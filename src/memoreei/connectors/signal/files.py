"""Signal Desktop's attachment files, read for memoreei.attachments.

Signal keeps each file under ``attachments.noindex/`` in its data folder. Since Signal
Desktop 7 a file there is encrypted with its own key, the attachment's ``localKey`` (64
bytes, base64: an AES-256 key then an HMAC-SHA256 key), laid out as Signal sends files:

    IV (16 bytes) | AES-256-CBC ciphertext, PKCS#7 | HMAC-SHA256 of IV + ciphertext (32)

and padded inside with zeros to a size bucket, so the plaintext is cut to the
attachment's ``size``. A file from before then has no localKey and is the file itself.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
from pathlib import Path


class FileUnreadable(Exception):
    pass


def attachment_path(signal_dir: Path, relative: str) -> Path:
    path = (signal_dir / "attachments.noindex" / relative).resolve()
    if not path.is_relative_to((signal_dir / "attachments.noindex").resolve()):
        raise FileUnreadable("an attachment path outside Signal's folder")
    return path


def decrypt(data: bytes, local_key: str, size: int | None) -> bytes:
    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    try:
        keys = base64.b64decode(local_key)
    except ValueError as exc:
        raise FileUnreadable("the attachment's key isn't readable") from exc
    if len(keys) != 64 or len(data) < 16 + 16 + 32:
        raise FileUnreadable("the attachment isn't in a form memoreei knows")
    aes_key, mac_key = keys[:32], keys[32:]
    body, tag = data[:-32], data[-32:]
    if not hmac.compare_digest(hmac.new(mac_key, body, hashlib.sha256).digest(), tag):
        raise FileUnreadable("the attachment doesn't match its key")
    decryptor = Cipher(algorithms.AES(aes_key), modes.CBC(body[:16])).decryptor()
    padded = decryptor.update(body[16:]) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    try:
        plain = unpadder.update(padded) + unpadder.finalize()
    except ValueError as exc:
        raise FileUnreadable("the attachment didn't decrypt") from exc
    return plain[:size] if size else plain


def read(signal_dir: Path, relative: str, local_key: str | None, size: int | None) -> bytes:
    """An attachment's bytes, decrypted when Signal encrypted it."""
    data = attachment_path(signal_dir, relative).read_bytes()
    return decrypt(data, local_key, size) if local_key else data


def encrypt(plain: bytes, local_key: str, pad_to: int | None = None) -> bytes:
    """The other way, as Signal does it: for tests, and for nothing else."""
    import os

    from cryptography.hazmat.primitives import padding
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    keys = base64.b64decode(local_key)
    padded_plain = plain + b"\0" * max(0, (pad_to or 0) - len(plain))
    padder = padding.PKCS7(128).padder()
    blocks = padder.update(padded_plain) + padder.finalize()
    iv = os.urandom(16)
    encryptor = Cipher(algorithms.AES(keys[:32]), modes.CBC(iv)).encryptor()
    body = iv + encryptor.update(blocks) + encryptor.finalize()
    return body + hmac.new(keys[32:], body, hashlib.sha256).digest()
