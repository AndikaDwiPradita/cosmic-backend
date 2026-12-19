import os

import pytest

from app.backup_crypto import decrypt_file, encrypt_file


def test_backup_encryption_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("COSMIC_BACKUP_ENCRYPTION_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    source = tmp_path / "source.dump"
    encrypted = tmp_path / "backup.dump.enc"
    restored = tmp_path / "restored.dump"
    source.write_bytes((b"cosmic-backup-data-" * 10000) + bytes(range(256)))
    encrypt_file(source, encrypted)
    assert encrypted.read_bytes().startswith(b"CBK1")
    assert encrypted.read_bytes() != source.read_bytes()
    decrypt_file(encrypted, restored)
    assert restored.read_bytes() == source.read_bytes()


def test_backup_encryption_rejects_tampering(tmp_path, monkeypatch):
    monkeypatch.setenv("COSMIC_BACKUP_ENCRYPTION_KEY", "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY=")
    source = tmp_path / "source.dump"
    encrypted = tmp_path / "backup.dump.enc"
    restored = tmp_path / "restored.dump"
    source.write_bytes(b"important database data")
    encrypt_file(source, encrypted)
    data = bytearray(encrypted.read_bytes())
    data[-1] ^= 0x01
    encrypted.write_bytes(data)
    with pytest.raises(RuntimeError, match="authentication failed"):
        decrypt_file(encrypted, restored)
    assert not restored.exists()


def test_backup_encryption_requires_32_byte_key(tmp_path, monkeypatch):
    monkeypatch.setenv("COSMIC_BACKUP_ENCRYPTION_KEY", "MDEyMzQ1Njc4OWFiY2RlZg==")
    source = tmp_path / "source.dump"
    source.write_bytes(b"data")
    with pytest.raises(RuntimeError, match="32 bytes"):
        encrypt_file(source, tmp_path / "backup.dump.enc")
