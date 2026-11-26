"""FastAPI REST endpoints for OmniStego (/capacity, /encode, /decode, /download, /health)."""

from __future__ import annotations

import mimetypes
import time
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse

from app.core.bitstream import CapacityExceededError, StegoFormatError, StegoNotFoundError
from app.core.crypto import PAYLOAD_TYPE_FILE, PAYLOAD_TYPE_TEXT, CryptoError, DecryptionError
from app.core.temp_store import store
from app.engines.audio_stego import (
    SUPPORTED_AUDIO_INPUT_EXTS,
    decode_audio,
    encode_audio,
    get_audio_capacity,
)
from app.engines.image_stego import (
    SUPPORTED_IMAGE_INPUT_EXTS,
    decode_image,
    encode_image,
    get_image_capacity,
)
from app.engines.text_stego import decode_text, encode_text, get_text_capacity
from app.engines.video_stego import (
    SUPPORTED_VIDEO_INPUT_EXTS,
    decode_video,
    encode_video,
    get_video_capacity,
)

router = APIRouter(prefix="/api", tags=["OmniStego"])


def detect_media_type(filename: str | None, content_type: str | None = None) -> str:
    """Auto-detect carrier media type from extension or MIME type (FR-06.2)."""
    ext = Path(filename or "").suffix.lower()
    if ext in SUPPORTED_IMAGE_INPUT_EXTS:
        return "image"
    if ext in SUPPORTED_AUDIO_INPUT_EXTS:
        return "audio"
    if ext in SUPPORTED_VIDEO_INPUT_EXTS:
        return "video"

    ctype = (content_type or "").lower()
    if ctype.startswith("image/"):
        return "image"
    if ctype.startswith("audio/"):
        return "audio"
    if ctype.startswith("video/"):
        return "video"
    if ctype.startswith("text/"):
        return "text"

    raise HTTPException(
        status_code=400,
        detail=f"Format media '{ext or ctype or 'unknown'}' tidak didukung.",
    )


async def _save_upload(upload: UploadFile, dest_dir: Path, fallback_name: str) -> Path:
    safe_name = Path(upload.filename or fallback_name).name
    dest = dest_dir / safe_name
    content = await upload.read()
    if not content:
        raise HTTPException(status_code=400, detail="File yang diunggah kosong.")
    dest.write_bytes(content)
    return dest


def _handle_domain_error(exc: Exception) -> HTTPException:
    if isinstance(exc, (StegoNotFoundError, DecryptionError)):
        return HTTPException(status_code=400, detail=str(exc))
    if isinstance(exc, (CapacityExceededError, StegoFormatError, CryptoError, ValueError)):
        return HTTPException(status_code=400, detail=str(exc))
    return HTTPException(status_code=500, detail=f"Kesalahan pemrosesan: {exc}")


@router.get("/health")
async def health_check():
    return {"status": "ok", "service": "OmniStego"}


@router.post("/capacity")
async def check_capacity(
    media_type: Annotated[str, Form()] = "auto",
    lsb_bits: Annotated[int, Form()] = 1,
    video_mode: Annotated[str, Form()] = "frame_lsb",
    cover_text: Annotated[str | None, Form()] = None,
    file: UploadFile | None = File(default=None),
):
    """Calculate maximum steganography capacity and auto-detect media type."""
    resolved_type = media_type.lower().strip()
    if resolved_type == "text" or (resolved_type == "auto" and file is None and cover_text is not None):
        try:
            return get_text_capacity(cover_text or "")
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    if file is None:
        raise HTTPException(status_code=400, detail="Unggah file media atau masukkan cover text.")

    if resolved_type == "auto":
        resolved_type = detect_media_type(file.filename, file.content_type)

    workdir = store.create_workdir()
    try:
        in_path = await _save_upload(file, workdir, "carrier.bin")
        if resolved_type == "image":
            return get_image_capacity(in_path, lsb_bits=lsb_bits)
        if resolved_type == "audio":
            return get_audio_capacity(in_path, lsb_bits=lsb_bits)
        if resolved_type == "video":
            return get_video_capacity(in_path, mode=video_mode, lsb_bits=lsb_bits)
        raise HTTPException(status_code=400, detail=f"Media type '{resolved_type}' tidak valid.")
    except HTTPException:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    finally:
        store.cleanup_dir(workdir)


@router.post("/encode")
async def encode_endpoint(
    password: Annotated[str, Form()],
    media_type: Annotated[str, Form()] = "auto",
    payload_mode: Annotated[str, Form()] = "text",
    secret_text: Annotated[str | None, Form()] = None,
    cover_text: Annotated[str | None, Form()] = None,
    lsb_bits: Annotated[int, Form()] = 1,
    randomized: Annotated[bool, Form()] = True,
    output_format: Annotated[str | None, Form()] = None,
    video_mode: Annotated[str, Form()] = "frame_lsb",
    video_codec: Annotated[str, Form()] = "ffv1",
    secret_file: UploadFile | None = File(default=None),
    carrier_file: UploadFile | None = File(default=None),
):
    """Encrypt secret text or binary file and embed into image, audio, video, or text."""
    started = time.perf_counter()

    if not password:
        raise HTTPException(status_code=400, detail="Password wajib diisi.")

    # Resolve secret payload
    if payload_mode == "file":
        if secret_file is None:
            raise HTTPException(status_code=400, detail="Pilih file rahasia yang akan disisipkan.")
        secret_bytes = await secret_file.read()
        if not secret_bytes:
            raise HTTPException(status_code=400, detail="File rahasia tidak boleh kosong.")
        p_type = PAYLOAD_TYPE_FILE
        p_filename = Path(secret_file.filename or "secret.bin").name
    else:
        if not secret_text:
            raise HTTPException(status_code=400, detail="Pesan teks rahasia tidak boleh kosong.")
        secret_bytes = secret_text.encode("utf-8")
        p_type = PAYLOAD_TYPE_TEXT
        p_filename = ""

    resolved_type = media_type.lower().strip()
    if resolved_type == "auto":
        if carrier_file is not None:
            resolved_type = detect_media_type(carrier_file.filename, carrier_file.content_type)
        elif cover_text is not None:
            resolved_type = "text"
        else:
            raise HTTPException(status_code=400, detail="Berikan media carrier (file atau teks sampul).")

    if resolved_type == "text":
        if not cover_text:
            raise HTTPException(status_code=400, detail="Teks sampul (cover text) wajib diisi.")
        try:
            res = encode_text(
                cover_text=cover_text,
                secret_data=secret_bytes,
                password=password,
                payload_type=p_type,
                filename=p_filename,
            )
            res["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
            return res
        except Exception as exc:
            raise _handle_domain_error(exc) from exc

    if carrier_file is None:
        raise HTTPException(status_code=400, detail="File media carrier wajib diunggah.")

    workdir = store.create_workdir()
    try:
        in_path = await _save_upload(carrier_file, workdir, "carrier.bin")
        stem = Path(carrier_file.filename or "stego").stem

        if resolved_type == "image":
            fmt = (output_format or "png").lower().lstrip(".")
            out_name = f"{stem}_stego.{fmt}"
            out_path = workdir / out_name
            res = encode_image(
                image_path=in_path,
                output_path=out_path,
                secret_data=secret_bytes,
                password=password,
                payload_type=p_type,
                filename=p_filename,
                lsb_bits=lsb_bits,
                randomized=randomized,
                output_format=fmt,
            )
            mime = "image/png" if fmt == "png" else "image/bmp"

        elif resolved_type == "audio":
            in_ext = in_path.suffix.lower().lstrip(".") or "wav"
            fmt = (output_format or in_ext).lower().lstrip(".")
            out_name = f"{stem}_stego.{fmt}"
            out_path = workdir / out_name
            res = encode_audio(
                audio_path=in_path,
                output_path=out_path,
                secret_data=secret_bytes,
                password=password,
                payload_type=p_type,
                filename=p_filename,
                lsb_bits=lsb_bits,
                output_format=fmt,
            )
            mime = "audio/flac" if fmt == "flac" else "audio/wav"

        elif resolved_type == "video":
            if video_mode == "metadata":
                fmt = "mp4"
            else:
                fmt = (output_format or "mkv").lower().lstrip(".")
            out_name = f"{stem}_stego.{fmt}"
            out_path = workdir / out_name
            res = encode_video(
                video_path=in_path,
                output_path=out_path,
                secret_data=secret_bytes,
                password=password,
                payload_type=p_type,
                filename=p_filename,
                mode=video_mode,
                lsb_bits=lsb_bits,
                codec=video_codec,
                output_format=fmt,
            )
            mime = mimetypes.types_map.get(f".{fmt}", "application/octet-stream")
        else:
            raise HTTPException(status_code=400, detail=f"Media type '{resolved_type}' tidak valid.")

        artifact = store.register_file(out_path, out_name, media_type_header=mime)
        res.pop("output_path", None)
        res["download_url"] = f"/api/download/{artifact.token}"
        res["preview_url"] = f"/api/download/{artifact.token}?inline=1"
        res["filename"] = artifact.download_name
        res["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
        return res
    except HTTPException:
        raise
    except Exception as exc:
        raise _handle_domain_error(exc) from exc
    finally:
        store.cleanup_dir(workdir)


@router.post("/decode")
async def decode_endpoint(
    password: Annotated[str, Form()],
    media_type: Annotated[str, Form()] = "auto",
    stego_text: Annotated[str | None, Form()] = None,
    lsb_bits: Annotated[int, Form()] = 1,
    randomized: Annotated[bool, Form()] = True,
    video_mode: Annotated[str, Form()] = "auto",
    stego_file: UploadFile | None = File(default=None),
):
    """Extract and decrypt hidden text or binary file from stego media."""
    started = time.perf_counter()
    if not password:
        raise HTTPException(status_code=400, detail="Password wajib diisi.")

    resolved_type = media_type.lower().strip()
    if resolved_type == "auto":
        if stego_file is not None:
            resolved_type = detect_media_type(stego_file.filename, stego_file.content_type)
        elif stego_text is not None:
            resolved_type = "text"
        else:
            raise HTTPException(status_code=400, detail="Unggah file stego atau tempel teks stego.")

    if resolved_type == "text":
        if not stego_text:
            raise HTTPException(status_code=400, detail="Teks stego tidak boleh kosong.")
        try:
            res = decode_text(stego_text=stego_text, password=password)
        except Exception as exc:
            raise _handle_domain_error(exc) from exc
    else:
        if stego_file is None:
            raise HTTPException(status_code=400, detail="File stego wajib diunggah.")
        workdir = store.create_workdir()
        try:
            in_path = await _save_upload(stego_file, workdir, "stego.bin")
            if resolved_type == "image":
                res = decode_image(
                    image_path=in_path,
                    password=password,
                    lsb_bits=lsb_bits,
                    randomized=randomized,
                )
            elif resolved_type == "audio":
                res = decode_audio(
                    audio_path=in_path,
                    password=password,
                    lsb_bits=lsb_bits,
                )
            elif resolved_type == "video":
                res = decode_video(
                    video_path=in_path,
                    password=password,
                    mode=video_mode,
                    lsb_bits=lsb_bits,
                )
            else:
                raise HTTPException(status_code=400, detail=f"Media type '{resolved_type}' tidak valid.")
        except HTTPException:
            raise
        except Exception as exc:
            raise _handle_domain_error(exc) from exc
        finally:
            store.cleanup_dir(workdir)

    raw_data: bytes = res.pop("data")
    if res["payload_type"] == "file":
        fname = res.get("filename") or "extracted_secret.bin"
        mime = mimetypes.guess_type(fname)[0] or "application/octet-stream"
        artifact = store.register_bytes(raw_data, fname, media_type_header=mime)
        res["download_url"] = f"/api/download/{artifact.token}"
        res["text"] = None
    else:
        res["text"] = raw_data.decode("utf-8", errors="replace")
        res["download_url"] = None

    res["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return res


@router.get("/download/{token}")
async def download_artifact(
    token: str,
    inline: bool = Query(default=False),
):
    """Download or inline-preview an ephemeral encoded/decoded artifact."""
    artifact = store.get(token)
    if artifact is None:
        raise HTTPException(
            status_code=404,
            detail="File sesi tidak ditemukan atau sudah kedaluwarsa (batas 15 menit).",
        )
    disposition = "inline" if inline else "attachment"
    return FileResponse(
        path=artifact.file_path,
        media_type=artifact.media_type_header,
        headers={
            "Content-Disposition": f'{disposition}; filename="{artifact.download_name}"',
            "Cache-Control": "no-store",
        },
    )

