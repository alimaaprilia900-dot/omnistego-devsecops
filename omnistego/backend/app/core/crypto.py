"""Cryptographic engine for OmniStego using AES-256-GCM and PBKDF2-HMAC-SHA256."""

from __future__ import annotations

import hashlib
import os
import struct
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

SALT_SIZE = 16
NONCE_SIZE = 12
KEY_SIZE = 32
PBKDF2_ITERATIONS = 100_000
AAD_MAGIC = b"OMNISTEGO_V1"

PAYLOAD_TYPE_TEXT = 0x01
PAYLOAD_TYPE_FILE = 0x02


class CryptoError(Exception):
    """Base exception for cryptographic errors."""


class DecryptionError(CryptoError):
    """Raised when decryption fails due to wrong password or corrupted ciphertext."""


def derive_key(password: str, salt: bytes, iterations: int = PBKDF2_ITERATIONS) -> bytes:
    """Derive a 256-bit key from password and 16-byte salt using PBKDF2-HMAC-SHA256."""
    if not password:
        raise CryptoError("Password tidak boleh kosong.")
    if len(salt) != SALT_SIZE:
        raise CryptoError(f"Salt harus berukuran {SALT_SIZE} byte.")
    if iterations < 100_000:
        raise CryptoError("Jumlah iterasi PBKDF2 minimal 100.000.")

    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=KEY_SIZE,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(password.encode("utf-8"))


def _pack_plaintext(data: bytes, payload_type: int, filename: str = "") -> bytes:
    if payload_type not in (PAYLOAD_TYPE_TEXT, PAYLOAD_TYPE_FILE):
        raise CryptoError("Tipe payload tidak valid.")
    name_bytes = filename.encode("utf-8") if filename else b""
    if len(name_bytes) > 65535:
        raise CryptoError("Nama file terlalu panjang.")
    return struct.pack(">BH", payload_type, len(name_bytes)) + name_bytes + data


def _unpack_plaintext(plaintext: bytes) -> tuple[int, str, bytes]:
    if len(plaintext) < 3:
        raise DecryptionError("Struktur payload dekripsi tidak valid.")
    payload_type, name_len = struct.unpack(">BH", plaintext[:3])
    if len(plaintext) < 3 + name_len:
        raise DecryptionError("Metadata nama file terkorupsi.")
    filename = plaintext[3 : 3 + name_len].decode("utf-8", errors="replace")
    data = plaintext[3 + name_len :]
    return payload_type, filename, data


def encrypt_payload(
    data: bytes,
    password: str,
    payload_type: int = PAYLOAD_TYPE_TEXT,
    filename: str = "",
    iterations: int = PBKDF2_ITERATIONS,
) -> bytes:
    """Encrypt text or binary file payload using AES-256-GCM with random salt and nonce."""
    if not isinstance(data, (bytes, bytearray)):
        raise CryptoError("Data payload harus berupa bytes.")
    salt = os.urandom(SALT_SIZE)
    nonce = os.urandom(NONCE_SIZE)
    key = derive_key(password, salt, iterations=iterations)

    plaintext = _pack_plaintext(bytes(data), payload_type, filename)
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext, AAD_MAGIC)
    return salt + nonce + ciphertext


def decrypt_payload(
    encrypted_blob: bytes,
    password: str,
    iterations: int = PBKDF2_ITERATIONS,
) -> tuple[int, str, bytes]:
    """Decrypt AES-256-GCM payload blob and return (payload_type, filename, data)."""
    min_len = SALT_SIZE + NONCE_SIZE + 16 + 3
    if len(encrypted_blob) < min_len:
        raise DecryptionError("Data terenkripsi tidak lengkap atau rusak.")

    salt = encrypted_blob[:SALT_SIZE]
    nonce = encrypted_blob[SALT_SIZE : SALT_SIZE + NONCE_SIZE]
    ciphertext = encrypted_blob[SALT_SIZE + NONCE_SIZE :]

    key = derive_key(password, salt, iterations=iterations)
    aesgcm = AESGCM(key)
    try:
        plaintext = aesgcm.decrypt(nonce, ciphertext, AAD_MAGIC)
    except InvalidTag as exc:
        raise DecryptionError("Password salah atau data tersembunyi telah rusak.") from exc

    return _unpack_plaintext(plaintext)


def sha256_hex(data: bytes) -> str:
    """Return lowercase SHA-256 hex digest of bytes."""
    return hashlib.sha256(data).hexdigest()

