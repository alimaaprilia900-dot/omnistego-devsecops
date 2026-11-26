"""Ephemeral stateless temp file store with automatic 15-minute expiration (NFR-02)."""

from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

TEMP_ROOT = Path(os.environ.get("OMNISTEGO_TMP_DIR", Path(tempfile.gettempdir()) / "omnistego_sessions"))
MAX_TTL_SECONDS = 15 * 60  # 15 minutes max retention per NFR-02


@dataclass
class TempArtifact:
    token: str
    file_path: Path
    download_name: str
    media_type_header: str
    created_at: float


class EphemeralStore:
    """Manages temporary stego/decoded output files and purges expired artifacts."""

    def __init__(self, root: Path = TEMP_ROOT, ttl_seconds: int = MAX_TTL_SECONDS) -> None:
        self.root = root
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, TempArtifact] = {}
        self.root.mkdir(parents=True, exist_ok=True)

    def create_workdir(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        work = self.root / f"work_{uuid.uuid4().hex}"
        work.mkdir(parents=True, exist_ok=True)
        return work

    def cleanup_dir(self, path: Path) -> None:
        shutil.rmtree(path, ignore_errors=True)

    def register_file(
        self,
        file_path: Path,
        download_name: str,
        media_type_header: str = "application/octet-stream",
    ) -> TempArtifact:
        self.purge_expired()
        token = uuid.uuid4().hex
        artifact_dir = self.root / f"art_{token}"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        dest = artifact_dir / Path(download_name).name
        if file_path.resolve() != dest.resolve():
            shutil.move(str(file_path), str(dest))
        item = TempArtifact(
            token=token,
            file_path=dest,
            download_name=Path(download_name).name,
            media_type_header=media_type_header,
            created_at=time.time(),
        )
        self._items[token] = item
        return item

    def register_bytes(
        self,
        data: bytes,
        download_name: str,
        media_type_header: str = "application/octet-stream",
    ) -> TempArtifact:
        self.purge_expired()
        token = uuid.uuid4().hex
        artifact_dir = self.root / f"art_{token}"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(download_name or "extracted.bin").name
        dest = artifact_dir / safe_name
        dest.write_bytes(data)
        item = TempArtifact(
            token=token,
            file_path=dest,
            download_name=safe_name,
            media_type_header=media_type_header,
            created_at=time.time(),
        )
        self._items[token] = item
        return item

    def get(self, token: str) -> TempArtifact | None:
        self.purge_expired()
        item = self._items.get(token)
        if item and item.file_path.exists():
            return item
        self._items.pop(token, None)
        return None

    def purge_expired(self) -> int:
        now = time.time()
        removed = 0
        for tok, item in list(self._items.items()):
            if now - item.created_at > self.ttl_seconds:
                self._items.pop(tok, None)
                shutil.rmtree(item.file_path.parent, ignore_errors=True)
                removed += 1

        if self.root.exists():
            for child in self.root.iterdir():
                try:
                    if now - child.stat().st_mtime > self.ttl_seconds:
                        shutil.rmtree(child, ignore_errors=True)
                except OSError:
                    pass
        return removed

    def purge_all(self) -> None:
        self._items.clear()
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)


store = EphemeralStore()


async def periodic_cleanup_loop(stop_event: asyncio.Event, interval_seconds: int = 60) -> None:
    """Background loop to enforce NFR-02 max 15-minute temporary file retention."""
    while not stop_event.is_set():
        store.purge_expired()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
        except asyncio.TimeoutError:
            continue

