"""Audio steganography engine for lossless PCM WAV (16-bit/24-bit) and FLAC using LSB substitution."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import soundfile as sf

from app.core.bitstream import (
    HEADER_BITS,
    HEADER_SIZE,
    StegoFormatError,
    StegoNotFoundError,
    bits_to_bytes,
    bytes_to_bits,
    embed_bits_in_array,
    extract_bits_from_array,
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

SUPPORTED_AUDIO_INPUT_EXTS = {".wav", ".flac"}
SUPPORTED_AUDIO_OUTPUT_EXTS = {".wav", ".flac"}
CRYPTO_OVERHEAD_BYTES = 47


def _load_pcm_samples(audio_path: str | Path, target_format: str | None = None) -> tuple[np.ndarray, int, str, int]:
    """
    Load audio samples as exact integer PCM array ready for LSB operations.

    Returns (samples_int, samplerate, write_subtype, bit_depth).
    For PCM_24, samples are normalized to signed 24-bit integer range (shifted right by 8 from libsndfile int32).
    """
    info = sf.info(str(audio_path))
    subtype = info.subtype
    sr = info.samplerate

    if subtype == "PCM_16":
        data, sr = sf.read(str(audio_path), dtype="int16", always_2d=False)
        return data, sr, "PCM_16", 16

    if subtype == "PCM_24":
        data, sr = sf.read(str(audio_path), dtype="int32", always_2d=False)
        samples_24 = (data >> 8).astype(np.int32)
        return samples_24, sr, "PCM_24", 24

    if subtype == "PCM_32":
        data, sr = sf.read(str(audio_path), dtype="int32", always_2d=False)
        if target_format == "flac":
            # FLAC supports up to 24-bit PCM; convert cleanly before embedding
            samples_24 = (data >> 8).astype(np.int32)
            return samples_24, sr, "PCM_24", 24
        return data, sr, "PCM_32", 32

    # Fallback for PCM_U8 / FLOAT / DOUBLE -> convert to PCM_16 before embedding
    float_data, sr = sf.read(str(audio_path), dtype="float64", always_2d=False)
    pcm16 = np.clip(np.round(float_data * 32767.0), -32768, 32767).astype(np.int16)
    return pcm16, sr, "PCM_16", 16


def _save_pcm_samples(
    output_path: str | Path,
    samples: np.ndarray,
    samplerate: int,
    subtype: str,
    fmt: str,
) -> None:
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sf_format = "FLAC" if fmt == "flac" else "WAV"

    if subtype == "PCM_24":
        to_write = (samples.astype(np.int32) << 8)
        sf.write(str(out), to_write, samplerate, subtype="PCM_24", format=sf_format)
    else:
        sf.write(str(out), samples, samplerate, subtype=subtype, format=sf_format)


def _compute_audio_snr(original: np.ndarray, stego: np.ndarray, bit_depth: int) -> float | None:
    orig_f = original.astype(np.float64)
    diff = orig_f - stego.astype(np.float64)
    noise_power = float(np.mean(diff * diff))
    if noise_power == 0.0:
        return None
    max_amp = float((1 << (bit_depth - 1)) - 1)
    psnr = 10.0 * math.log10((max_amp * max_amp) / noise_power)
    return round(psnr, 2)


def _waveform_preview(samples: np.ndarray, bit_depth: int, buckets: int = 80) -> list[float]:
    """Return normalized [0..1] peak envelope points for UI waveform display."""
    mono = np.mean(np.abs(samples.astype(np.float64)), axis=1) if samples.ndim > 1 else np.abs(samples.astype(np.float64))
    if len(mono) == 0:
        return []
    max_val = float(1 << (bit_depth - 1))
    splits = np.array_split(mono, min(buckets, len(mono)))
    return [round(min(1.0, float(np.max(chunk)) / max_val), 4) for chunk in splits]


def get_audio_capacity(audio_path: str | Path, lsb_bits: int = 1) -> dict:
    """Calculate maximum capacity of a WAV/FLAC audio carrier."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")
    info = sf.info(str(audio_path))
    total_samples = info.frames * info.channels
    raw_capacity_bytes = (total_samples * lsb_bits) // 8
    usable_capacity_bytes = max(0, raw_capacity_bytes - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "audio",
        "samplerate": info.samplerate,
        "channels": info.channels,
        "frames": info.frames,
        "duration_seconds": round(info.duration, 3),
        "subtype": info.subtype,
        "lsb_bits": lsb_bits,
        "raw_capacity_bytes": raw_capacity_bytes,
        "usable_capacity_bytes": usable_capacity_bytes,
    }


def encode_audio(
    audio_path: str | Path,
    output_path: str | Path,
    secret_data: bytes,
    password: str,
    payload_type: int = PAYLOAD_TYPE_TEXT,
    filename: str = "",
    lsb_bits: int = 1,
    output_format: str | None = None,
) -> dict:
    """Encrypt secret_data and embed into WAV/FLAC PCM audio samples via LSB substitution."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    in_ext = Path(audio_path).suffix.lower().lstrip(".")
    fmt = (output_format or in_ext or "wav").lower().lstrip(".")
    if f".{fmt}" not in SUPPORTED_AUDIO_OUTPUT_EXTS:
        raise ValueError("Format output audio harus 'wav' atau 'flac'.")

    samples, sr, subtype, bit_depth = _load_pcm_samples(audio_path, target_format=fmt)

    encrypted = encrypt_payload(
        secret_data,
        password=password,
        payload_type=payload_type,
        filename=filename,
    )
    frame = pack_frame(encrypted, payload_type=payload_type)
    bits = bytes_to_bits(frame)

    stego_samples = embed_bits_in_array(samples, bits, lsb_bits=lsb_bits)
    _save_pcm_samples(output_path, stego_samples, sr, subtype, fmt)

    snr_db = _compute_audio_snr(samples, stego_samples, bit_depth)
    raw_cap = (samples.size * lsb_bits) // 8
    usable_cap = max(0, raw_cap - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)

    return {
        "media_type": "audio",
        "output_path": str(output_path),
        "output_format": fmt,
        "subtype": subtype,
        "samplerate": sr,
        "channels": 1 if samples.ndim == 1 else int(samples.shape[1]),
        "lsb_bits": lsb_bits,
        "psnr_db": snr_db,
        "frame_bytes": len(frame),
        "raw_capacity_bytes": raw_cap,
        "usable_capacity_bytes": usable_cap,
        "waveform_before": _waveform_preview(samples, bit_depth),
        "waveform_after": _waveform_preview(stego_samples, bit_depth),
        "payload_sha256": sha256_hex(secret_data),
    }


def decode_audio(
    audio_path: str | Path,
    password: str,
    lsb_bits: int = 1,
) -> dict:
    """Extract and decrypt hidden payload from a stego WAV/FLAC file."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")
    if not password:
        raise ValueError("Password tidak boleh kosong.")

    samples, _, _, _ = _load_pcm_samples(audio_path)
    total_slots = samples.size
    header_slots = (HEADER_BITS + lsb_bits - 1) // lsb_bits
    if header_slots > total_slots:
        raise StegoNotFoundError("File audio terlalu kecil untuk menampung data steganografi.")

    header_bits = extract_bits_from_array(samples, HEADER_BITS, lsb_bits=lsb_bits)
    header_bytes = bits_to_bytes(header_bits)
    _, payload_len = parse_header(header_bytes)

    total_frame_bytes = HEADER_SIZE + payload_len
    total_bits = total_frame_bytes * 8
    needed_slots = (total_bits + lsb_bits - 1) // lsb_bits
    if needed_slots > total_slots:
        raise StegoFormatError("Panjang payload melebihi ukuran sampel audio.")

    all_bits = extract_bits_from_array(samples, total_bits, lsb_bits=lsb_bits)
    frame_bytes = bits_to_bytes(all_bits)
    encrypted_blob = frame_bytes[HEADER_SIZE:total_frame_bytes]

    decrypted_type, filename, raw_data = decrypt_payload(encrypted_blob, password=password)
    return {
        "media_type": "audio",
        "payload_type": "file" if decrypted_type == PAYLOAD_TYPE_FILE else "text",
        "filename": filename,
        "data": raw_data,
        "size_bytes": len(raw_data),
        "sha256": sha256_hex(raw_data),
    }

