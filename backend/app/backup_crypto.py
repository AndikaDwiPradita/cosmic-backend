"""Streaming authenticated encryption for off-site database backup files."""
from __future__ import annotations

import base64
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

MAGIC = b"CBK1"
NONCE_BYTES = 12
TAG_BYTES = 16
CHUNK_BYTES = 1024 * 1024


def _key() -> bytes:
    raw = os.environ.get("COSMIC_BACKUP_ENCRYPTION_KEY", "").strip()
    if not raw:
        raise RuntimeError("COSMIC_BACKUP_ENCRYPTION_KEY is required")
    try:
        key = base64.urlsafe_b64decode(raw.encode("ascii"))
    except Exception as exc:
        raise RuntimeError("Backup encryption key must be URL-safe base64") from exc
    if len(key) != 32:
        raise RuntimeError("Backup encryption key must decode to exactly 32 bytes")
    return key


def encrypt_file(source: str | Path, destination: str | Path) -> None:
    source, destination = Path(source), Path(destination)
    nonce = os.urandom(NONCE_BYTES)
    encryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce)).encryptor()
    temporary_ciphertext = destination.with_name(destination.name + ".ciphertext")
    try:
        with source.open("rb") as src, temporary_ciphertext.open("wb") as encrypted:
            while chunk := src.read(CHUNK_BYTES):
                encrypted.write(encryptor.update(chunk))
            encrypted.write(encryptor.finalize())
        with destination.open("wb") as output, temporary_ciphertext.open("rb") as encrypted:
            output.write(MAGIC + nonce + encryptor.tag)
            while chunk := encrypted.read(CHUNK_BYTES):
                output.write(chunk)
    finally:
        temporary_ciphertext.unlink(missing_ok=True)


def decrypt_file(source: str | Path, destination: str | Path) -> None:
    source, destination = Path(source), Path(destination)
    with source.open("rb") as encrypted:
        header = encrypted.read(len(MAGIC) + NONCE_BYTES + TAG_BYTES)
        if len(header) != len(MAGIC) + NONCE_BYTES + TAG_BYTES or not header.startswith(MAGIC):
            raise RuntimeError("Backup format is invalid or unsupported")
        nonce = header[len(MAGIC):len(MAGIC) + NONCE_BYTES]
        tag = header[-TAG_BYTES:]
        decryptor = Cipher(algorithms.AES(_key()), modes.GCM(nonce, tag)).decryptor()
        with destination.open("wb") as output:
            while chunk := encrypted.read(CHUNK_BYTES):
                output.write(decryptor.update(chunk))
            try:
                output.write(decryptor.finalize())
            except Exception as exc:
                destination.unlink(missing_ok=True)
                raise RuntimeError("Backup authentication failed: wrong key or damaged file") from exc
