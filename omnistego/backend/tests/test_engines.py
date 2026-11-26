"""Unit and integration tests for Image, Audio, Text, and Video steganography engines."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from PIL import Image

from app.core.bitstream import CapacityExceededError, StegoNotFoundError
from app.core.crypto import PAYLOAD_TYPE_FILE, PAYLOAD_TYPE_TEXT, DecryptionError, sha256_hex
from app.engines.audio_stego import decode_audio, encode_audio, get_audio_capacity
from app.engines.image_stego import decode_image, encode_image, get_image_capacity
from app.engines.text_stego import decode_text, encode_text, get_text_capacity
from app.engines.video_stego import decode_video, encode_video, get_video_capacity


def _make_sample_image(path: Path, width: int = 240, height: int = 180, mode: str = "RGB") -> Path:
    rng = np.random.default_rng(42)
    channels = 4 if mode == "RGBA" else 3
    arr = rng.integers(0, 256, size=(height, width, channels), dtype=np.uint8)
    Image.fromarray(arr, mode=mode).save(path)
    return path


def _make_sample_audio(path: Path, subtype: str = "PCM_16", frames: int = 44100, channels: int = 2) -> Path:
    t = np.linspace(0, 1.0, frames, endpoint=False)
    wave_f = 0.4 * np.sin(2 * np.pi * 440.0 * t)
    if channels == 2:
        stereo = np.stack([wave_f, 0.3 * np.sin(2 * np.pi * 554.37 * t)], axis=1)
    else:
        stereo = wave_f

    fmt = "FLAC" if path.suffix.lower() == ".flac" else "WAV"
    if subtype == "PCM_16":
        pcm = (stereo * 32767.0).astype(np.int16)
        sf.write(str(path), pcm, 44100, subtype="PCM_16", format=fmt)
    elif subtype == "PCM_24":
        pcm24 = (stereo * 8388607.0).astype(np.int32) << 8
        sf.write(str(path), pcm24, 44100, subtype="PCM_24", format=fmt)
    return path


def _make_sample_mp4(path: Path, frames: int = 12, width: int = 160, height: int = 120) -> Path:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=duration={frames/12:.2f}:size={width}x{height}:rate=12",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return path


@pytest.mark.parametrize("lsb_bits", [1, 2])
@pytest.mark.parametrize("out_fmt", ["png", "bmp"])
def test_image_text_and_file_roundtrip(tmp_path: Path, lsb_bits: int, out_fmt: str):
    src = _make_sample_image(tmp_path / "cover.jpg")
    stego = tmp_path / f"stego.{out_fmt}"
    secret = "Rahasia gambar 🔐 123".encode("utf-8")

    cap = get_image_capacity(src, lsb_bits=lsb_bits)
    assert cap["usable_capacity_bytes"] > len(secret)

    res = encode_image(
        src,
        stego,
        secret,
        password="img-password",
        payload_type=PAYLOAD_TYPE_TEXT,
        lsb_bits=lsb_bits,
        randomized=True,
        output_format=out_fmt,
    )
    assert res["psnr_db"] is None or res["psnr_db"] > 40.0

    dec = decode_image(stego, password="img-password", lsb_bits=lsb_bits, randomized=True)
    assert dec["payload_type"] == "text"
    assert dec["data"] == secret
    assert dec["sha256"] == sha256_hex(secret)

    # Wrong password on randomized LSB must raise informative StegoNotFoundError
    with pytest.raises((StegoNotFoundError, DecryptionError)):
        decode_image(stego, password="wrong-password", lsb_bits=lsb_bits, randomized=True)

    # Plain image without hidden message
    with pytest.raises(StegoNotFoundError):
        decode_image(src, password="img-password", lsb_bits=lsb_bits, randomized=True)


def test_image_binary_file_and_capacity_exceeded(tmp_path: Path):
    src = _make_sample_image(tmp_path / "cover.png", width=100, height=100, mode="RGBA")
    stego = tmp_path / "stego.png"
    blob = bytes(range(256)) * 4
    encode_image(
        src,
        stego,
        blob,
        password="pw",
        payload_type=PAYLOAD_TYPE_FILE,
        filename="archive.zip",
        lsb_bits=1,
    )
    dec = decode_image(stego, password="pw", lsb_bits=1)
    assert dec["payload_type"] == "file"
    assert dec["filename"] == "archive.zip"
    assert dec["data"] == blob

    too_big = b"A" * 50_000
    with pytest.raises(CapacityExceededError):
        encode_image(src, stego, too_big, password="pw", lsb_bits=1)


@pytest.mark.parametrize("ext,subtype", [("wav", "PCM_16"), ("wav", "PCM_24"), ("flac", "PCM_16"), ("flac", "PCM_24")])
def test_audio_wav_flac_roundtrip(tmp_path: Path, ext: str, subtype: str):
    src = _make_sample_audio(tmp_path / f"cover.{ext}", subtype=subtype)
    stego = tmp_path / f"stego.{ext}"
    secret = f"Audio secret {ext} {subtype} 🎵".encode("utf-8")

    cap = get_audio_capacity(src, lsb_bits=1)
    assert cap["usable_capacity_bytes"] > len(secret)

    res = encode_audio(
        src,
        stego,
        secret,
        password="audio-pass",
        payload_type=PAYLOAD_TYPE_TEXT,
        lsb_bits=1,
        output_format=ext,
    )
    assert len(res["waveform_before"]) > 0
    assert len(res["waveform_after"]) > 0

    dec = decode_audio(stego, password="audio-pass", lsb_bits=1)
    assert dec["data"] == secret

    with pytest.raises(DecryptionError):
        decode_audio(stego, password="bad-password", lsb_bits=1)

    with pytest.raises(StegoNotFoundError):
        decode_audio(src, password="audio-pass", lsb_bits=1)


def test_text_zero_width_roundtrip():
    cover = "Selamat pagi, ini adalah pesan teks biasa."
    secret = "Top Secret Text 🕵️‍♂️".encode("utf-8")
    cap = get_text_capacity(cover)
    assert cap["usable_capacity_bytes"] > len(secret)

    res = encode_text(cover, secret, password="text-pw", payload_type=PAYLOAD_TYPE_TEXT)
    stego_text = res["stego_text"]
    # Simulate copy-paste whitespace stripping
    pasted = stego_text.strip()

    dec = decode_text(pasted, password="text-pw")
    assert dec["data"] == secret

    with pytest.raises(DecryptionError):
        decode_text(pasted, password="wrong")

    with pytest.raises(StegoNotFoundError):
        decode_text(cover, password="text-pw")


def test_video_metadata_mp4_roundtrip(tmp_path: Path):
    src = _make_sample_mp4(tmp_path / "cover.mp4")
    stego = tmp_path / "stego_meta.mp4"
    secret_file = b"%PDF-1.4\nDummy PDF payload for MP4 uuid box test\n%%EOF"

    cap = get_video_capacity(src, mode="metadata")
    assert cap["usable_capacity_bytes"] > len(secret_file)

    encode_video(
        src,
        stego,
        secret_file,
        password="mp4-pw",
        payload_type=PAYLOAD_TYPE_FILE,
        filename="secret.pdf",
        mode="metadata",
    )

    dec = decode_video(stego, password="mp4-pw", mode="auto")
    assert dec["mode"] == "metadata"
    assert dec["payload_type"] == "file"
    assert dec["filename"] == "secret.pdf"
    assert dec["data"] == secret_file

    with pytest.raises(DecryptionError):
        decode_video(stego, password="wrong", mode="metadata")

    with pytest.raises(StegoNotFoundError):
        decode_video(src, password="mp4-pw", mode="metadata")


@pytest.mark.parametrize("container,codec", [("mkv", "ffv1"), ("mkv", "png"), ("avi", "ffv1")])
def test_video_frame_lsb_lossless_roundtrip(tmp_path: Path, container: str, codec: str):
    src = _make_sample_mp4(tmp_path / "cover.mp4", frames=6, width=160, height=120)
    stego = tmp_path / f"stego_{codec}.{container}"
    secret = b"Frame-LSB lossless video payload!" * 4

    res = encode_video(
        src,
        stego,
        secret,
        password="vid-lsb-pw",
        payload_type=PAYLOAD_TYPE_TEXT,
        mode="frame_lsb",
        lsb_bits=1,
        codec=codec,
        output_format=container,
    )
    assert res["psnr_db"] is None or res["psnr_db"] > 40.0

    dec = decode_video(stego, password="vid-lsb-pw", mode="auto", lsb_bits=1)
    assert dec["mode"] == "frame_lsb"
    assert dec["data"] == secret

    with pytest.raises(DecryptionError):
        decode_video(stego, password="wrong-pw", mode="frame_lsb", lsb_bits=1)

