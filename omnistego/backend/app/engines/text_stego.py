"""Text steganography engine using invisible Unicode Zero-Width Characters (U+200B, U+200C, U+200D, U+2060)."""

from __future__ import annotations

from app.core.bitstream import (
    HEADER_BITS,
    HEADER_SIZE,
    StegoFormatError,
    StegoNotFoundError,
    bits_to_bytes,
    bytes_to_bits,
    pack_frame,
    parse_header,
)
from app.core.crypto import (
    PAYLOAD_TYPE_FILE,
    PAYLOAD_TYPE_TEXT,
    decrypt_payload,
    encrypt_payload,
    sha256_hex,
)

# 2 bits per zero-width character (4 distinct invisible codepoints per FR-05.1)
ZWC_ENCODE_MAP = {
    (0, 0): "\u200b",  # ZERO WIDTH SPACE
    (0, 1): "\u200c",  # ZERO WIDTH NON-JOINER
    (1, 0): "\u200d",  # ZERO WIDTH JOINER
    (1, 1): "\u2060",  # WORD JOINER
}
ZWC_DECODE_MAP = {v: k for k, v in ZWC_ENCODE_MAP.items()}
ZWC_CHARS = set(ZWC_DECODE_MAP.keys())

PRACTICAL_MAX_ZWC_CHARS = 131_072  # ~32 KB binary capacity for messaging-safe text
CRYPTO_OVERHEAD_BYTES = 47


def strip_zwc(text: str) -> str:
    """Remove any steganographic zero-width characters from cover text."""
    return "".join(ch for ch in text if ch not in ZWC_CHARS)


def get_text_capacity(cover_text: str) -> dict:
    """Return practical text steganography capacity info."""
    clean = strip_zwc(cover_text)
    raw_capacity_bytes = PRACTICAL_MAX_ZWC_CHARS // 4
    usable_capacity_bytes = max(0, raw_capacity_bytes - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "text",
        "cover_length": len(clean),
        "raw_capacity_bytes": raw_capacity_bytes,
        "usable_capacity_bytes": usable_capacity_bytes,
    }


def _bits_to_zwc(bits) -> str:
    chars: list[str] = []
    for i in range(0, len(bits), 2):
        b0 = int(bits[i])
        b1 = int(bits[i + 1]) if i + 1 < len(bits) else 0
        chars.append(ZWC_ENCODE_MAP[(b0, b1)])
    return "".join(chars)


def _zwc_to_bits(zwc_chars: list[str]) -> list[int]:
    bits: list[int] = []
    for ch in zwc_chars:
        b0, b1 = ZWC_DECODE_MAP[ch]
        bits.append(b0)
        bits.append(b1)
    return bits


def encode_text(
    cover_text: str,
    secret_data: bytes,
    password: str,
    payload_type: int = PAYLOAD_TYPE_TEXT,
    filename: str = "",
) -> dict:
    """Encrypt secret_data and hide inside cover_text using Zero-Width Unicode characters."""
    clean_cover = strip_zwc(cover_text)
    if not clean_cover.strip():
        raise StegoFormatError("Teks sampul (cover text) tidak boleh kosong.")

    encrypted = encrypt_payload(
        secret_data,
        password=password,
        payload_type=payload_type,
        filename=filename,
    )
    frame = pack_frame(encrypted, payload_type=payload_type)
    bits = bytes_to_bits(frame)
    zwc_payload = _bits_to_zwc(bits)

    # Insert after the first non-whitespace character (so trim/strip on copy-paste never removes ZWC)
    insert_pos = 1
    for idx, ch in enumerate(clean_cover):
        if not ch.isspace():
            insert_pos = idx + 1
            break

    stego_text = clean_cover[:insert_pos] + zwc_payload + clean_cover[insert_pos:]
    return {
        "media_type": "text",
        "stego_text": stego_text,
        "cover_length": len(clean_cover),
        "stego_length": len(stego_text),
        "zwc_count": len(zwc_payload),
        "frame_bytes": len(frame),
        "payload_sha256": sha256_hex(secret_data),
    }


def decode_text(stego_text: str, password: str) -> dict:
    """Extract Zero-Width Unicode bits from stego_text and decrypt secret payload."""
    if not password:
        raise ValueError("Password tidak boleh kosong.")

    zwc_chars = [ch for ch in stego_text if ch in ZWC_DECODE_MAP]
    min_header_zwc = HEADER_BITS // 2  # 44 characters
    if len(zwc_chars) < min_header_zwc:
        raise StegoNotFoundError("Tidak ditemukan pesan tersembunyi pada teks ini.")

    header_bits = _zwc_to_bits(zwc_chars[:min_header_zwc])
    header_bytes = bits_to_bytes(header_bits)
    _, payload_len = parse_header(header_bytes)

    total_frame_bytes = HEADER_SIZE + payload_len
    needed_zwc = total_frame_bytes * 4
    if len(zwc_chars) < needed_zwc:
        raise StegoFormatError("Pesan tersembunyi pada teks terpotong atau tidak lengkap.")

    all_bits = _zwc_to_bits(zwc_chars[:needed_zwc])
    frame_bytes = bits_to_bytes(all_bits)
    encrypted_blob = frame_bytes[HEADER_SIZE:total_frame_bytes]

    decrypted_type, filename, raw_data = decrypt_payload(encrypted_blob, password=password)
    return {
        "media_type": "text",
        "payload_type": "file" if decrypted_type == PAYLOAD_TYPE_FILE else "text",
        "filename": filename,
        "data": raw_data,
        "size_bytes": len(raw_data),
        "sha256": sha256_hex(raw_data),
    }

