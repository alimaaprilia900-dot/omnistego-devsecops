"""Unit tests for cryptographic and bitstream framing modules."""

import numpy as np
import pytest

from app.core.bitstream import (
    HEADER_BITS,
    HEADER_SIZE,
    TYPE_FILE,
    TYPE_TEXT,
    CapacityExceededError,
    StegoNotFoundError,
    bits_to_bytes,
    bytes_to_bits,
    embed_bits_in_array,
    extract_bits_from_array,
    pack_frame,
    parse_header,
    unpack_frame,
)
from app.core.crypto import (
    PAYLOAD_TYPE_FILE,
    PAYLOAD_TYPE_TEXT,
    CryptoError,
    DecryptionError,
    decrypt_payload,
    derive_key,
    encrypt_payload,
    sha256_hex,
)


def test_encrypt_decrypt_text_roundtrip():
    secret = "Pesan rahasia dengan Unicode: 🔐 Steganografi!"
    password = "SuperStrongPassword!2026"
    blob = encrypt_payload(secret.encode("utf-8"), password, payload_type=PAYLOAD_TYPE_TEXT)

    ptype, fname, raw = decrypt_payload(blob, password)
    assert ptype == PAYLOAD_TYPE_TEXT
    assert fname == ""
    assert raw.decode("utf-8") == secret
    assert sha256_hex(raw) == sha256_hex(secret.encode("utf-8"))


def test_encrypt_decrypt_binary_file_roundtrip():
    binary_data = bytes(range(256)) * 8
    password = "file-secret-key"
    blob = encrypt_payload(
        binary_data,
        password,
        payload_type=PAYLOAD_TYPE_FILE,
        filename="rahasia.zip",
    )
    ptype, fname, raw = decrypt_payload(blob, password)
    assert ptype == PAYLOAD_TYPE_FILE
    assert fname == "rahasia.zip"
    assert raw == binary_data


def test_wrong_password_raises_decryption_error():
    blob = encrypt_payload(b"top secret", "correct-pass", payload_type=PAYLOAD_TYPE_TEXT)
    with pytest.raises(DecryptionError):
        decrypt_payload(blob, "wrong-pass")


def test_empty_password_and_min_iterations():
    with pytest.raises(CryptoError):
        encrypt_payload(b"abc", "")
    with pytest.raises(CryptoError):
        derive_key("pass", b"1" * 16, iterations=50_000)


def test_random_salt_produces_different_ciphertexts():
    b1 = encrypt_payload(b"same message", "same-password")
    b2 = encrypt_payload(b"same message", "same-password")
    assert b1 != b2


def test_bitstream_frame_and_lsb_1bit_2bit():
    payload = b"\x00\xff\x12\x34\xab\xcd" * 10
    frame = pack_frame(payload, payload_type=TYPE_FILE)
    assert len(frame) == HEADER_SIZE + len(payload)

    ptype, plen = parse_header(frame[:HEADER_SIZE])
    assert ptype == TYPE_FILE
    assert plen == len(payload)

    out_type, out_payload = unpack_frame(frame)
    assert out_type == TYPE_FILE
    assert out_payload == payload

    bits = bytes_to_bits(frame)
    assert len(bits) == len(frame) * 8
    assert bits_to_bytes(bits) == frame

    carrier = np.full(2000, 128, dtype=np.uint8)
    for lsb in (1, 2):
        stego = embed_bits_in_array(carrier, bits, lsb_bits=lsb)
        extracted = extract_bits_from_array(stego, len(bits), lsb_bits=lsb)
        assert bits_to_bytes(extracted) == frame


def test_parse_header_missing_magic():
    with pytest.raises(StegoNotFoundError):
        parse_header(b"NOTSTEG1234")


def test_capacity_exceeded():
    carrier = np.zeros(10, dtype=np.uint8)
    bits = np.ones(16, dtype=np.uint8)
    with pytest.raises(CapacityExceededError):
        embed_bits_in_array(carrier, bits, lsb_bits=1)

