"""Bitstream framing, magic header validation, and fast byte<->bit conversions."""

from __future__ import annotations

import struct
import numpy as np

MAGIC_HEADER = b"STEGv1"
HEADER_FORMAT = ">6sBI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # 11 bytes
HEADER_BITS = HEADER_SIZE * 8  # 88 bits

TYPE_TEXT = 0x01
TYPE_FILE = 0x02


class StegoFormatError(Exception):
    """Base error for steganography framing or capacity issues."""


class StegoNotFoundError(StegoFormatError):
    """Raised when magic header is missing in carrier media."""


class CapacityExceededError(StegoFormatError):
    """Raised when payload exceeds carrier media capacity."""


def pack_frame(encrypted_payload: bytes, payload_type: int = TYPE_TEXT) -> bytes:
    """Wrap encrypted payload with STEGv1 magic header, payload type, and 32-bit length."""
    if payload_type not in (TYPE_TEXT, TYPE_FILE):
        raise StegoFormatError("Tipe payload framing tidak valid.")
    header = struct.pack(HEADER_FORMAT, MAGIC_HEADER, payload_type, len(encrypted_payload))
    return header + encrypted_payload


def parse_header(header_bytes: bytes) -> tuple[int, int]:
    """Parse 11-byte STEGv1 header and return (payload_type, payload_length)."""
    if len(header_bytes) < HEADER_SIZE:
        raise StegoNotFoundError("Tidak ditemukan pesan tersembunyi pada media ini.")
    magic, payload_type, payload_len = struct.unpack(HEADER_FORMAT, header_bytes[:HEADER_SIZE])
    if magic != MAGIC_HEADER or payload_type not in (TYPE_TEXT, TYPE_FILE) or payload_len == 0:
        raise StegoNotFoundError("Tidak ditemukan pesan tersembunyi pada media ini.")
    return payload_type, payload_len


def unpack_frame(frame_bytes: bytes) -> tuple[int, bytes]:
    """Validate header and extract (payload_type, encrypted_payload) from full frame."""
    payload_type, payload_len = parse_header(frame_bytes)
    total_len = HEADER_SIZE + payload_len
    if len(frame_bytes) < total_len:
        raise StegoFormatError("Data tersembunyi terpotong atau tidak lengkap.")
    return payload_type, frame_bytes[HEADER_SIZE:total_len]


def bytes_to_bits(data: bytes) -> np.ndarray:
    """Convert bytes into a flat uint8 NumPy array of 0/1 bits (MSB-first per byte)."""
    arr = np.frombuffer(data, dtype=np.uint8)
    return np.unpackbits(arr, bitorder="big")


def bits_to_bytes(bits: np.ndarray | list[int]) -> bytes:
    """Convert a 1D sequence/array of 0/1 bits (MSB-first) into bytes."""
    bit_arr = np.asarray(bits, dtype=np.uint8)
    usable = (len(bit_arr) // 8) * 8
    if usable == 0:
        return b""
    return np.packbits(bit_arr[:usable], bitorder="big").tobytes()


def embed_bits_in_array(carrier: np.ndarray, bits: np.ndarray, lsb_bits: int = 1, indices: np.ndarray | None = None) -> np.ndarray:
    """Embed 0/1 bit array into uint8/int carrier elements using 1-bit or 2-bit LSB."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    flat = carrier.reshape(-1)
    needed_slots = (len(bits) + lsb_bits - 1) // lsb_bits
    max_slots = len(flat) if indices is None else len(indices)
    if needed_slots > max_slots:
        raise CapacityExceededError(
            f"Kapasitas media tidak mencukupi: butuh {len(bits)} bit, tersedia {max_slots * lsb_bits} bit."
        )

    out = flat.copy()
    target_idx = np.arange(needed_slots) if indices is None else indices[:needed_slots]

    if lsb_bits == 1:
        vals = out[target_idx].astype(np.int64)
        vals = (vals & ~1) | bits.astype(np.int64)
        out[target_idx] = vals.astype(carrier.dtype)
    else:
        padded_len = needed_slots * 2
        if len(bits) < padded_len:
            padded = np.zeros(padded_len, dtype=np.uint8)
            padded[: len(bits)] = bits
        else:
            padded = bits
        pairs = padded.reshape(-1, 2)
        packed_2bit = (pairs[:, 0].astype(np.int64) << 1) | pairs[:, 1].astype(np.int64)
        vals = out[target_idx].astype(np.int64)
        vals = (vals & ~3) | packed_2bit
        out[target_idx] = vals.astype(carrier.dtype)

    return out.reshape(carrier.shape)


def extract_bits_from_array(carrier: np.ndarray, num_bits: int, lsb_bits: int = 1, indices: np.ndarray | None = None) -> np.ndarray:
    """Extract num_bits 0/1 bits from uint8/int carrier elements using 1-bit or 2-bit LSB."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    flat = carrier.reshape(-1)
    needed_slots = (num_bits + lsb_bits - 1) // lsb_bits
    max_slots = len(flat) if indices is None else len(indices)
    if needed_slots > max_slots:
        raise StegoFormatError("Media tidak cukup besar untuk menampung panjang header/payload yang diminta.")

    target_idx = np.arange(needed_slots) if indices is None else indices[:needed_slots]
    vals = flat[target_idx].astype(np.int64)

    if lsb_bits == 1:
        return (vals & 1).astype(np.uint8)[:num_bits]

    low2 = vals & 3
    bits = np.empty(needed_slots * 2, dtype=np.uint8)
    bits[0::2] = (low2 >> 1) & 1
    bits[1::2] = low2 & 1
    return bits[:num_bits]

