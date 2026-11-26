"""Image steganography engine using password-seeded Randomized LSB (1-bit or 2-bit) and PSNR metrics."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
from PIL import Image

from app.core.bitstream import (
    HEADER_BITS,
    HEADER_SIZE,
    CapacityExceededError,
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

SUPPORTED_IMAGE_INPUT_EXTS = {".png", ".bmp", ".jpg", ".jpeg", ".webp", ".tiff", ".tif"}
SUPPORTED_IMAGE_OUTPUT_EXTS = {".png", ".bmp"}
CRYPTO_OVERHEAD_BYTES = 47  # 16 salt + 12 nonce + 16 GCM tag + 3 plaintext header
CHUNK_TARGET_SLOTS = 65_536


def _load_image_array(image_path: str | Path) -> tuple[np.ndarray, str]:
    """Load an image as RGB or RGBA uint8 NumPy array."""
    with Image.open(image_path) as img:
        has_alpha = img.mode in ("RGBA", "LA", "PA") or (
            img.mode == "P" and "transparency" in img.info
        )
        target_mode = "RGBA" if has_alpha else "RGB"
        converted = img.convert(target_mode)
        arr = np.array(converted, dtype=np.uint8)
    return arr, target_mode


def _chunk_bounds(total_slots: int) -> list[tuple[int, int]]:
    num_chunks = max(1, total_slots // CHUNK_TARGET_SLOTS)
    base, rem = divmod(total_slots, num_chunks)
    bounds: list[tuple[int, int]] = []
    offset = 0
    for i in range(num_chunks):
        size = base + (1 if i < rem else 0)
        bounds.append((offset, offset + size))
        offset += size
    return bounds


def _select_randomized_indices(total_slots: int, password: str, needed_slots: int) -> np.ndarray:
    """Deterministically generate pseudo-random unique pixel-channel slot indices seeded by password."""
    if needed_slots > total_slots:
        raise CapacityExceededError(
            f"Kapasitas gambar tidak mencukupi: butuh {needed_slots} slot, tersedia {total_slots} slot."
        )
    digest = hashlib.sha256(
        f"OMNISTEGO_IMG_V1:{total_slots}:".encode("utf-8") + password.encode("utf-8")
    ).digest()
    master_seed = int.from_bytes(digest[:16], "big")

    bounds = _chunk_bounds(total_slots)
    num_chunks = len(bounds)
    chunk_order = np.random.default_rng(master_seed).permutation(num_chunks)

    selected_parts: list[np.ndarray] = []
    collected = 0
    for pos in range(num_chunks):
        cid = int(chunk_order[pos])
        start, end = bounds[cid]
        chunk_len = end - start
        chunk_rng = np.random.default_rng(np.random.SeedSequence([master_seed, cid]))
        perm = chunk_rng.permutation(chunk_len) + start

        take = min(chunk_len, needed_slots - collected)
        selected_parts.append(perm[:take])
        collected += take
        if collected >= needed_slots:
            break

    return np.concatenate(selected_parts) if len(selected_parts) > 1 else selected_parts[0]


def calculate_psnr_mse(original: np.ndarray, stego: np.ndarray) -> tuple[float | None, float]:
    """Compute MSE and PSNR (dB) between two uint8 image arrays. Returns psnr=None if identical."""
    diff = original.astype(np.float64) - stego.astype(np.float64)
    mse = float(np.mean(diff * diff))
    if mse == 0.0:
        return None, 0.0
    psnr = 10.0 * math.log10((255.0 * 255.0) / mse)
    return round(psnr, 2), round(mse, 6)


def get_image_capacity(image_path: str | Path, lsb_bits: int = 1) -> dict:
    """Calculate maximum raw and usable payload capacity for an image."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")
    arr, mode = _load_image_array(image_path)
    height, width, channels = arr.shape
    total_slots = width * height * channels
    raw_capacity_bytes = (total_slots * lsb_bits) // 8
    usable_capacity_bytes = max(0, raw_capacity_bytes - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "image",
        "width": width,
        "height": height,
        "channels": channels,
        "mode": mode,
        "lsb_bits": lsb_bits,
        "raw_capacity_bytes": raw_capacity_bytes,
        "usable_capacity_bytes": usable_capacity_bytes,
    }


def encode_image(
    image_path: str | Path,
    output_path: str | Path,
    secret_data: bytes,
    password: str,
    payload_type: int = PAYLOAD_TYPE_TEXT,
    filename: str = "",
    lsb_bits: int = 1,
    randomized: bool = True,
    output_format: str = "png",
) -> dict:
    """Encrypt secret_data and embed into image using 1-bit or 2-bit (Randomized) LSB."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")
    fmt = output_format.lower().lstrip(".")
    if f".{fmt}" not in SUPPORTED_IMAGE_OUTPUT_EXTS:
        raise ValueError("Format output gambar harus 'png' atau 'bmp'.")

    orig_arr, mode = _load_image_array(image_path)
    encrypted = encrypt_payload(
        secret_data,
        password=password,
        payload_type=payload_type,
        filename=filename,
    )
    frame = pack_frame(encrypted, payload_type=payload_type)
    bits = bytes_to_bits(frame)

    total_slots = orig_arr.size
    needed_slots = (len(bits) + lsb_bits - 1) // lsb_bits
    indices = _select_randomized_indices(total_slots, password, needed_slots) if randomized else None

    stego_arr = embed_bits_in_array(orig_arr, bits, lsb_bits=lsb_bits, indices=indices)
    psnr_db, mse = calculate_psnr_mse(orig_arr, stego_arr)

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_img = Image.fromarray(stego_arr, mode=mode)
    save_img.save(out_path, format="PNG" if fmt == "png" else "BMP")

    raw_cap = (total_slots * lsb_bits) // 8
    usable_cap = max(0, raw_cap - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "image",
        "output_path": str(out_path),
        "output_format": fmt,
        "width": int(orig_arr.shape[1]),
        "height": int(orig_arr.shape[0]),
        "channels": int(orig_arr.shape[2]),
        "lsb_bits": lsb_bits,
        "randomized": randomized,
        "psnr_db": psnr_db,
        "mse": mse,
        "frame_bytes": len(frame),
        "raw_capacity_bytes": raw_cap,
        "usable_capacity_bytes": usable_cap,
        "payload_sha256": sha256_hex(secret_data),
    }


def decode_image(
    image_path: str | Path,
    password: str,
    lsb_bits: int = 1,
    randomized: bool = True,
) -> dict:
    """Extract and decrypt hidden payload from a stego image."""
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")
    if not password:
        raise ValueError("Password tidak boleh kosong.")

    arr, _ = _load_image_array(image_path)
    total_slots = arr.size

    header_slots = (HEADER_BITS + lsb_bits - 1) // lsb_bits
    if header_slots > total_slots:
        raise StegoNotFoundError("Gambar terlalu kecil untuk menampung data steganografi.")

    header_indices = _select_randomized_indices(total_slots, password, header_slots) if randomized else None
    header_bits = extract_bits_from_array(arr, HEADER_BITS, lsb_bits=lsb_bits, indices=header_indices)
    header_bytes = bits_to_bytes(header_bits)

    try:
        _, payload_len = parse_header(header_bytes)
    except StegoNotFoundError as exc:
        if randomized:
            raise StegoNotFoundError(
                "Tidak ditemukan pesan tersembunyi pada gambar ini atau password salah."
            ) from exc
        raise

    total_frame_bytes = HEADER_SIZE + payload_len
    total_bits = total_frame_bytes * 8
    needed_slots = (total_bits + lsb_bits - 1) // lsb_bits
    if needed_slots > total_slots:
        raise StegoFormatError("Panjang payload melebihi kapasitas gambar (data korup atau password salah).")

    full_indices = _select_randomized_indices(total_slots, password, needed_slots) if randomized else None
    all_bits = extract_bits_from_array(arr, total_bits, lsb_bits=lsb_bits, indices=full_indices)
    frame_bytes = bits_to_bytes(all_bits)
    encrypted_blob = frame_bytes[HEADER_SIZE:total_frame_bytes]

    decrypted_type, filename, raw_data = decrypt_payload(encrypted_blob, password=password)
    return {
        "media_type": "image",
        "payload_type": "file" if decrypted_type == PAYLOAD_TYPE_FILE else "text",
        "filename": filename,
        "data": raw_data,
        "size_bytes": len(raw_data),
        "sha256": sha256_hex(raw_data),
    }

