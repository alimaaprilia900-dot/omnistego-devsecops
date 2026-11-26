"""End-to-end FastAPI API integration tests for OmniStego."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient
from PIL import Image

from app.core.crypto import sha256_hex
from app.main import app

client = TestClient(app)


def _png_bytes(width: int = 160, height: int = 120) -> bytes:
    rng = np.random.default_rng(123)
    arr = rng.integers(0, 256, size=(height, width, 3), dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr, mode="RGB").save(buf, format="PNG")
    return buf.getvalue()


def _wav_bytes(frames: int = 22050) -> bytes:
    t = np.linspace(0, 0.5, frames, endpoint=False)
    pcm = (0.35 * np.sin(2 * np.pi * 440.0 * t) * 32767.0).astype(np.int16)
    buf = io.BytesIO()
    sf.write(buf, pcm, 44100, subtype="PCM_16", format="WAV")
    return buf.getvalue()


def _mp4_bytes(tmp_path: Path) -> bytes:
    out = tmp_path / "sample.mp4"
    proc = subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=0.4:size=128x96:rate=10",
            "-pix_fmt",
            "yuv420p",
            str(out),
        ],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    return out.read_bytes()


def test_health_and_frontend():
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    home = client.get("/")
    assert home.status_code == 200
    assert "OmniStego" in home.text
    assert home.headers.get("Content-Security-Policy") == (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self'; "
        "img-src 'self' data: blob:; "
        "font-src 'self'; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "form-action 'self'; "
        "base-uri 'self'; "
        "object-src 'none';"
    )
    assert home.headers.get("X-Frame-Options") == "DENY"
    assert home.headers.get("X-Content-Type-Options") == "nosniff"
    assert home.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"


def test_api_image_file_payload_e2e():
    cover_png = _png_bytes()
    secret_zip = b"PK\x03\x04dummy-zip-archive-content" * 10

    cap = client.post(
        "/api/capacity",
        data={"media_type": "auto", "lsb_bits": "1"},
        files={"file": ("cover.png", cover_png, "image/png")},
    )
    assert cap.status_code == 200
    assert cap.json()["media_type"] == "image"
    assert cap.json()["usable_capacity_bytes"] > len(secret_zip)

    enc = client.post(
        "/api/encode",
        data={
            "media_type": "auto",
            "payload_mode": "file",
            "password": "StrongKey!99",
            "lsb_bits": "1",
            "randomized": "true",
            "output_format": "png",
        },
        files={
            "carrier_file": ("cover.png", cover_png, "image/png"),
            "secret_file": ("bundle.zip", secret_zip, "application/zip"),
        },
    )
    assert enc.status_code == 200, enc.text
    enc_json = enc.json()
    assert enc_json["payload_sha256"] == sha256_hex(secret_zip)

    dl = client.get(enc_json["download_url"])
    assert dl.status_code == 200
    stego_png = dl.content

    dec = client.post(
        "/api/decode",
        data={
            "media_type": "auto",
            "password": "StrongKey!99",
            "lsb_bits": "1",
            "randomized": "true",
        },
        files={"stego_file": ("stego.png", stego_png, "image/png")},
    )
    assert dec.status_code == 200, dec.text
    dec_json = dec.json()
    assert dec_json["payload_type"] == "file"
    assert dec_json["filename"] == "bundle.zip"
    assert dec_json["sha256"] == sha256_hex(secret_zip)

    dl_secret = client.get(dec_json["download_url"])
    assert dl_secret.status_code == 200
    assert dl_secret.content == secret_zip

    # Wrong password produces clean 400 error without crashing
    bad = client.post(
        "/api/decode",
        data={"media_type": "auto", "password": "wrong", "lsb_bits": "1", "randomized": "true"},
        files={"stego_file": ("stego.png", stego_png, "image/png")},
    )
    assert bad.status_code == 400
    assert "detail" in bad.json()


def test_api_audio_text_and_video_e2e(tmp_path: Path):
    # Audio E2E
    wav = _wav_bytes()
    enc_a = client.post(
        "/api/encode",
        data={
            "media_type": "auto",
            "payload_mode": "text",
            "secret_text": "Pesan rahasia audio WAV!",
            "password": "wav-password",
            "lsb_bits": "1",
            "output_format": "wav",
        },
        files={"carrier_file": ("tone.wav", wav, "audio/wav")},
    )
    assert enc_a.status_code == 200, enc_a.text
    stego_wav = client.get(enc_a.json()["download_url"]).content

    dec_a = client.post(
        "/api/decode",
        data={"media_type": "auto", "password": "wav-password", "lsb_bits": "1"},
        files={"stego_file": ("stego.wav", stego_wav, "audio/wav")},
    )
    assert dec_a.status_code == 200
    assert dec_a.json()["text"] == "Pesan rahasia audio WAV!"

    # Text ZWC E2E
    enc_t = client.post(
        "/api/encode",
        data={
            "media_type": "text",
            "payload_mode": "text",
            "cover_text": "Ini pesan publik yang tampak biasa.",
            "secret_text": "Rahasia Unicode ZWC!",
            "password": "zwc-password",
        },
    )
    assert enc_t.status_code == 200
    stego_txt = enc_t.json()["stego_text"]

    dec_t = client.post(
        "/api/decode",
        data={"media_type": "text", "stego_text": stego_txt, "password": "zwc-password"},
    )
    assert dec_t.status_code == 200
    assert dec_t.json()["text"] == "Rahasia Unicode ZWC!"

    # Video MP4 Metadata E2E
    mp4 = _mp4_bytes(tmp_path)
    enc_v = client.post(
        "/api/encode",
        data={
            "media_type": "auto",
            "payload_mode": "text",
            "secret_text": "Pesan di dalam MP4 uuid box",
            "password": "vid-password",
            "video_mode": "metadata",
        },
        files={"carrier_file": ("clip.mp4", mp4, "video/mp4")},
    )
    assert enc_v.status_code == 200, enc_v.text
    stego_mp4 = client.get(enc_v.json()["download_url"]).content

    dec_v = client.post(
        "/api/decode",
        data={"media_type": "auto", "password": "vid-password", "video_mode": "auto"},
        files={"stego_file": ("stego.mp4", stego_mp4, "video/mp4")},
    )
    assert dec_v.status_code == 200, dec_v.text
    assert dec_v.json()["text"] == "Pesan di dalam MP4 uuid box"

