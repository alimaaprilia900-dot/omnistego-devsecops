"""Video steganography engine supporting Frame-LSB (lossless FFV1/PNG in MKV/AVI) and MP4 UUID Box injection."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path

import cv2
import numpy as np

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
    unpack_frame,
)
from app.core.crypto import (
    PAYLOAD_TYPE_FILE,
    PAYLOAD_TYPE_TEXT,
    decrypt_payload,
    encrypt_payload,
    sha256_hex,
)

SUPPORTED_VIDEO_INPUT_EXTS = {".mp4", ".avi", ".mkv"}
SUPPORTED_VIDEO_MODES = {"frame_lsb", "metadata"}
CRYPTO_OVERHEAD_BYTES = 47

OMNISTEGO_MP4_UUID = uuid.UUID("7f3b8c9a-4e21-4d8b-9a1c-5f6e7d8c9b0a").bytes
PRACTICAL_MP4_BOX_MAX_BYTES = 16 * 1024 * 1024  # 16 MB metadata box ceiling


def _probe_video(video_path: str | Path) -> dict:
    cap = cv2.VideoCapture(str(video_path))
    if cap.isOpened():
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            fps = float(cap.get(cv2.CAP_PROP_FPS)) or 24.0
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            if frame_count <= 0:
                count = 0
                while True:
                    ok, _ = cap.read()
                    if not ok:
                        break
                    count += 1
                frame_count = count
            if width > 0 and height > 0 and frame_count > 0:
                return {
                    "width": width,
                    "height": height,
                    "fps": fps,
                    "frame_count": frame_count,
                }
        finally:
            cap.release()

    if shutil.which("ffprobe"):
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=width,height,r_frame_rate,nb_frames",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
        )
        if proc.returncode == 0:
            lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
            if len(lines) >= 3:
                width = int(lines[0])
                height = int(lines[1])
                num, _, den = lines[2].partition("/")
                fps = float(num) / float(den) if den and float(den) != 0 else float(num or 24.0)
                frame_count = int(lines[3]) if len(lines) >= 4 and lines[3].isdigit() else 1
                if width > 0 and height > 0:
                    return {
                        "width": width,
                        "height": height,
                        "fps": fps,
                        "frame_count": max(1, frame_count),
                    }

    raise StegoFormatError("Tidak dapat membuka file video. Pastikan format dan codec valid.")


def _iter_video_frames_bgr(video_path: str | Path):
    """Yield BGR uint8 frames one by one using OpenCV, falling back to ffmpeg rawvideo pipe."""
    cap = cv2.VideoCapture(str(video_path))
    if cap.isOpened():
        try:
            while True:
                ok, frame = cap.read()
                if not ok:
                    break
                yield frame
            return
        finally:
            cap.release()

    if not shutil.which("ffmpeg"):
        raise StegoFormatError("Tidak dapat membuka file video.")

    meta = _probe_video(video_path)
    width, height = meta["width"], meta["height"]
    frame_bytes = width * height * 3
    proc = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(video_path),
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(frame_bytes)
            if len(raw) < frame_bytes:
                break
            yield np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))
    finally:
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


def _has_audio_stream(video_path: str | Path) -> bool:
    if not shutil.which("ffprobe"):
        return False
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a",
            "-show_entries",
            "stream=index",
            "-of",
            "csv=p=0",
            str(video_path),
        ],
        capture_output=True,
        text=True,
    )
    return proc.returncode == 0 and bool(proc.stdout.strip())


def _iter_mp4_boxes(file_path: Path):
    """Yield (offset, total_box_size, box_type, header_size) for top-level MP4 boxes."""
    file_size = file_path.stat().st_size
    with file_path.open("rb") as f:
        offset = 0
        while offset + 8 <= file_size:
            f.seek(offset)
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            size32, box_type = struct.unpack(">I4s", hdr)
            if size32 == 1:
                ext = f.read(8)
                if len(ext) < 8:
                    raise StegoFormatError("Header box MP4 64-bit terpotong.")
                box_size = struct.unpack(">Q", ext)[0]
                hdr_len = 16
            elif size32 == 0:
                box_size = file_size - offset
                hdr_len = 8
            else:
                box_size = size32
                hdr_len = 8

            if box_size < hdr_len or offset + box_size > file_size:
                raise StegoFormatError("Struktur atom/box MP4 tidak valid.")
            yield offset, box_size, box_type, hdr_len
            offset += box_size

        if offset != file_size:
            raise StegoFormatError("Struktur box MP4 tidak lengkap hingga akhir file.")


def _copy_range(src, dst, length: int, chunk_size: int = 1024 * 1024) -> None:
    remaining = length
    while remaining > 0:
        buf = src.read(min(chunk_size, remaining))
        if not buf:
            break
        dst.write(buf)
        remaining -= len(buf)


def _inject_mp4_uuid_box(input_mp4: Path, output_mp4: Path, frame_bytes: bytes) -> None:
    boxes = list(_iter_mp4_boxes(input_mp4))
    if not boxes or boxes[0][2] != b"ftyp":
        raise StegoFormatError("File input bukan container MP4/ISOBMFF yang valid.")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    with input_mp4.open("rb") as src, output_mp4.open("wb") as dst:
        for offset, box_size, box_type, hdr_len in boxes:
            if box_type == b"uuid" and box_size >= hdr_len + 16:
                src.seek(offset + hdr_len)
                if src.read(16) == OMNISTEGO_MP4_UUID:
                    # Skip previous OmniStego box to replace cleanly
                    continue

            src.seek(offset)
            # If last box used size32==0, rewrite explicit size before appending uuid box
            raw_hdr = src.read(4)
            size32 = struct.unpack(">I", raw_hdr)[0]
            if size32 == 0:
                if box_size <= 0xFFFFFFFF:
                    dst.write(struct.pack(">I4s", box_size, box_type))
                    src.seek(offset + 8)
                    _copy_range(src, dst, box_size - 8)
                else:
                    dst.write(struct.pack(">I4sQ", 1, box_type, box_size))
                    src.seek(offset + 8)
                    _copy_range(src, dst, box_size - 8)
            else:
                src.seek(offset)
                _copy_range(src, dst, box_size)

        # Append OmniStego UUID box
        payload_len = 8 + 16 + len(frame_bytes)
        if payload_len <= 0xFFFFFFFF:
            dst.write(struct.pack(">I4s16s", payload_len, b"uuid", OMNISTEGO_MP4_UUID))
        else:
            dst.write(struct.pack(">I4sQ16s", 1, b"uuid", payload_len + 8, OMNISTEGO_MP4_UUID))
        dst.write(frame_bytes)


def _extract_mp4_uuid_box(input_mp4: Path) -> bytes | None:
    try:
        boxes = list(_iter_mp4_boxes(input_mp4))
    except StegoFormatError:
        return None
    if not boxes or boxes[0][2] != b"ftyp":
        return None

    with input_mp4.open("rb") as f:
        for offset, box_size, box_type, hdr_len in boxes:
            if box_type == b"uuid" and box_size > hdr_len + 16:
                f.seek(offset + hdr_len)
                if f.read(16) == OMNISTEGO_MP4_UUID:
                    data_len = box_size - hdr_len - 16
                    return f.read(data_len)
    return None


def get_video_capacity(
    video_path: str | Path,
    mode: str = "frame_lsb",
    lsb_bits: int = 1,
) -> dict:
    """Calculate video steganography capacity for frame_lsb or metadata mode."""
    if mode not in SUPPORTED_VIDEO_MODES:
        raise ValueError("Mode video harus 'frame_lsb' atau 'metadata'.")
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    meta = _probe_video(video_path)
    if mode == "metadata":
        raw_cap = PRACTICAL_MP4_BOX_MAX_BYTES
    else:
        total_slots = meta["width"] * meta["height"] * 3 * meta["frame_count"]
        raw_cap = (total_slots * lsb_bits) // 8

    usable_cap = max(0, raw_cap - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "video",
        "mode": mode,
        "width": meta["width"],
        "height": meta["height"],
        "fps": round(meta["fps"], 3),
        "frame_count": meta["frame_count"],
        "lsb_bits": lsb_bits,
        "raw_capacity_bytes": raw_cap,
        "usable_capacity_bytes": usable_cap,
    }


def encode_video(
    video_path: str | Path,
    output_path: str | Path,
    secret_data: bytes,
    password: str,
    payload_type: int = PAYLOAD_TYPE_TEXT,
    filename: str = "",
    mode: str = "frame_lsb",
    lsb_bits: int = 1,
    codec: str = "ffv1",
    output_format: str | None = None,
) -> dict:
    """Encrypt secret_data and embed into video via Frame-LSB (lossless MKV/AVI) or MP4 UUID Box."""
    if mode not in SUPPORTED_VIDEO_MODES:
        raise ValueError("Mode video harus 'frame_lsb' atau 'metadata'.")
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    in_path = Path(video_path)
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    encrypted = encrypt_payload(
        secret_data,
        password=password,
        payload_type=payload_type,
        filename=filename,
    )
    frame = pack_frame(encrypted, payload_type=payload_type)

    if mode == "metadata":
        if len(frame) > PRACTICAL_MP4_BOX_MAX_BYTES:
            raise CapacityExceededError("Payload melebihi batas maksimal 16 MB untuk MP4 box.")
        with tempfile.TemporaryDirectory() as tmpdir:
            mp4_source = in_path
            if in_path.suffix.lower() != ".mp4":
                if not shutil.which("ffmpeg"):
                    raise StegoFormatError("FFmpeg diperlukan untuk mengonversi kontainer ke MP4.")
                remuxed = Path(tmpdir) / "remuxed.mp4"
                proc = subprocess.run(
                    ["ffmpeg", "-y", "-i", str(in_path), "-c", "copy", str(remuxed)],
                    capture_output=True,
                    text=True,
                )
                if proc.returncode != 0:
                    raise StegoFormatError(f"Gagal remux video ke MP4: {proc.stderr[-300:]}")
                mp4_source = remuxed

            _inject_mp4_uuid_box(mp4_source, out_path, frame)

        return {
            "media_type": "video",
            "mode": "metadata",
            "output_path": str(out_path),
            "output_format": "mp4",
            "psnr_db": None,
            "frame_bytes": len(frame),
            "raw_capacity_bytes": PRACTICAL_MP4_BOX_MAX_BYTES,
            "usable_capacity_bytes": PRACTICAL_MP4_BOX_MAX_BYTES - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES,
            "payload_sha256": sha256_hex(secret_data),
        }

    # Mode: frame_lsb (streaming frame-by-frame to lossless FFV1 or PNG container)
    if not shutil.which("ffmpeg"):
        raise StegoFormatError("FFmpeg tidak ditemukan di sistem untuk encoding video lossless.")

    fmt = (output_format or out_path.suffix.lstrip(".") or "mkv").lower()
    if fmt not in ("mkv", "avi"):
        raise ValueError("Container lossless untuk Frame-LSB harus 'mkv' atau 'avi'.")

    codec_lower = codec.lower()
    if codec_lower not in ("ffv1", "png"):
        raise ValueError("Codec lossless harus 'ffv1' atau 'png'.")

    meta = _probe_video(in_path)
    width, height, fps, frame_count = meta["width"], meta["height"], meta["fps"], meta["frame_count"]

    bits = bytes_to_bits(frame)
    total_bits = len(bits)
    frame_slots = width * height * 3
    frame_bits_cap = frame_slots * lsb_bits
    total_video_bits_cap = frame_bits_cap * frame_count
    if total_bits > total_video_bits_cap:
        raise CapacityExceededError(
            f"Kapasitas video tidak cukup: butuh {total_bits} bit, tersedia {total_video_bits_cap} bit."
        )

    has_audio = _has_audio_stream(in_path)
    video_pix_fmt = "bgr0" if codec_lower == "ffv1" else "rgb24"

    cmd = [
        "ffmpeg",
        "-y",
        "-f",
        "rawvideo",
        "-vcodec",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{width}x{height}",
        "-r",
        f"{fps}",
        "-i",
        "-",
    ]
    if has_audio:
        cmd.extend(["-i", str(in_path), "-map", "0:v:0", "-map", "1:a?"])
    else:
        cmd.extend(["-map", "0:v:0"])

    cmd.extend(["-c:v", codec_lower, "-pix_fmt", video_pix_fmt])
    if has_audio:
        cmd.extend(["-c:a", "copy" if fmt == "mkv" else "pcm_s16le"])
    cmd.append(str(out_path))

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )

    cap = cv2.VideoCapture(str(in_path))
    bit_offset = 0
    sse_sum = 0.0
    modified_pixels = 0
    try:
        while True:
            ok, img_frame = cap.read()
            if not ok:
                break
            if bit_offset < total_bits:
                chunk_bits = bits[bit_offset : bit_offset + frame_bits_cap]
                stego_frame = embed_bits_in_array(img_frame, chunk_bits, lsb_bits=lsb_bits)
                diff = img_frame.astype(np.float64) - stego_frame.astype(np.float64)
                sse_sum += float(np.sum(diff * diff))
                modified_pixels += img_frame.size
                bit_offset += len(chunk_bits)
                out_bytes = stego_frame.tobytes()
            else:
                out_bytes = img_frame.tobytes()

            assert proc.stdin is not None
            proc.stdin.write(out_bytes)
    finally:
        cap.release()
        if proc.stdin:
            proc.stdin.close()

    _, stderr_data = proc.communicate()
    if proc.returncode != 0:
        raise StegoFormatError(
            f"FFmpeg gagal membuat video lossless: {stderr_data.decode(errors='replace')[-400:]}"
        )

    psnr_db = None
    if modified_pixels > 0:
        mse = sse_sum / modified_pixels
        if mse > 0:
            psnr_db = round(10.0 * math.log10((255.0 * 255.0) / mse), 2)

    raw_cap = total_video_bits_cap // 8
    usable_cap = max(0, raw_cap - HEADER_SIZE - CRYPTO_OVERHEAD_BYTES)
    return {
        "media_type": "video",
        "mode": "frame_lsb",
        "codec": codec_lower,
        "output_path": str(out_path),
        "output_format": fmt,
        "width": width,
        "height": height,
        "frame_count": frame_count,
        "lsb_bits": lsb_bits,
        "psnr_db": psnr_db,
        "frame_bytes": len(frame),
        "raw_capacity_bytes": raw_cap,
        "usable_capacity_bytes": usable_cap,
        "payload_sha256": sha256_hex(secret_data),
    }


def decode_video(
    video_path: str | Path,
    password: str,
    mode: str = "auto",
    lsb_bits: int = 1,
) -> dict:
    """Extract and decrypt hidden payload from MP4 metadata box or lossless Frame-LSB video."""
    if not password:
        raise ValueError("Password tidak boleh kosong.")
    if mode not in ("auto", "frame_lsb", "metadata"):
        raise ValueError("Mode decode harus 'auto', 'frame_lsb', atau 'metadata'.")
    if lsb_bits not in (1, 2):
        raise ValueError("lsb_bits harus 1 atau 2.")

    in_path = Path(video_path)

    if mode in ("auto", "metadata"):
        box_frame = _extract_mp4_uuid_box(in_path)
        if box_frame is not None:
            _, encrypted_blob = unpack_frame(box_frame)
            decrypted_type, filename, raw_data = decrypt_payload(encrypted_blob, password=password)
            return {
                "media_type": "video",
                "mode": "metadata",
                "payload_type": "file" if decrypted_type == PAYLOAD_TYPE_FILE else "text",
                "filename": filename,
                "data": raw_data,
                "size_bytes": len(raw_data),
                "sha256": sha256_hex(raw_data),
            }
        if mode == "metadata":
            raise StegoNotFoundError("Tidak ditemukan pesan tersembunyi pada metadata video MP4 ini.")

    # Decode via Frame-LSB streaming
    frame_iter = _iter_video_frames_bgr(in_path)
    try:
        first_frame = next(frame_iter, None)
        if first_frame is None:
            raise StegoNotFoundError("Video tidak memiliki frame untuk didekode.")

        frame_bits_cap = first_frame.size * lsb_bits
        if frame_bits_cap < HEADER_BITS:
            raise StegoNotFoundError("Resolusi frame terlalu kecil untuk menampung header steganografi.")

        header_bits = extract_bits_from_array(first_frame, HEADER_BITS, lsb_bits=lsb_bits)
        _, payload_len = parse_header(bits_to_bytes(header_bits))

        total_frame_bytes = HEADER_SIZE + payload_len
        total_bits = total_frame_bytes * 8

        bit_chunks: list[np.ndarray] = []
        take_first = min(total_bits, frame_bits_cap)
        bit_chunks.append(extract_bits_from_array(first_frame, take_first, lsb_bits=lsb_bits))
        collected = take_first

        while collected < total_bits:
            next_frame = next(frame_iter, None)
            if next_frame is None:
                raise StegoFormatError("Video berakhir sebelum seluruh payload terbaca.")
            next_cap = next_frame.size * lsb_bits
            take = min(total_bits - collected, next_cap)
            bit_chunks.append(extract_bits_from_array(next_frame, take, lsb_bits=lsb_bits))
            collected += take
    finally:
        frame_iter.close()

    all_bits = np.concatenate(bit_chunks) if len(bit_chunks) > 1 else bit_chunks[0]
    frame_bytes = bits_to_bytes(all_bits)
    encrypted_blob = frame_bytes[HEADER_SIZE:total_frame_bytes]

    decrypted_type, filename, raw_data = decrypt_payload(encrypted_blob, password=password)
    return {
        "media_type": "video",
        "mode": "frame_lsb",
        "payload_type": "file" if decrypted_type == PAYLOAD_TYPE_FILE else "text",
        "filename": filename,
        "data": raw_data,
        "size_bytes": len(raw_data),
        "sha256": sha256_hex(raw_data),
    }

