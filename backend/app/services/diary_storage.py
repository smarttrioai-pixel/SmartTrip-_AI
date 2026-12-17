"""
Photo storage utility for Travel Diary & Journal.

Uses Firebase Cloud Storage when FIREBASE_STORAGE_BUCKET is configured,
with an automatic local filesystem fallback served safely via
GET /api/v1/diary/photos/{user_id}/{filename}.
Image bytes are never stored inside Firestore documents.
"""
from __future__ import annotations

import logging
import os
import re
import uuid
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.firebase import get_firebase_app

logger = logging.getLogger(__name__)

_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_ALLOWED_MIME: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_EXT_TO_MIME: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
MAX_PHOTO_BYTES = 8 * 1024 * 1024  # 8 MB per photo


def _storage_root() -> Path:
    custom = os.environ.get("SMARTTRIP_UPLOAD_DIR", "").strip()
    if custom:
        root = Path(custom)
    else:
        root = Path(__file__).resolve().parents[2] / "uploads" / "diary_photos"
    root.mkdir(parents=True, exist_ok=True)
    return root


class DiaryPhotoStorage:
    """Stores and retrieves travel diary photos cleanly outside Firestore."""

    def save_photo(
        self,
        *,
        user_id: str,
        trip_id: str,
        content: bytes,
        content_type: str | None,
        original_filename: str | None = None,
    ) -> dict[str, Any]:
        if not content:
            raise ValueError("Uploaded image file is empty.")
        if len(content) > MAX_PHOTO_BYTES:
            raise ValueError("Image exceeds 8 MB size limit.")

        norm_mime = (content_type or "").split(";")[0].strip().lower()
        ext = _ALLOWED_MIME.get(norm_mime)
        if ext is None and original_filename:
            candidate_ext = Path(original_filename).suffix.lower()
            if candidate_ext in _EXT_TO_MIME:
                ext = ".jpg" if candidate_ext == ".jpeg" else candidate_ext
                norm_mime = _EXT_TO_MIME[candidate_ext]
        if ext is None:
            raise ValueError("Unsupported image format. Please upload JPEG, PNG, WebP, or GIF.")

        photo_id = uuid.uuid4().hex
        safe_uid = re.sub(r"[^A-Za-z0-9._-]", "_", user_id)[:80] or "user"
        filename = f"{photo_id}{ext}"

        # 1. Try Firebase Storage if explicitly configured
        bucket_name = (get_settings().FIREBASE_STORAGE_BUCKET or "").strip()
        if bucket_name:
            try:
                from firebase_admin import storage as fb_storage

                app = get_firebase_app()
                bucket = fb_storage.bucket(bucket_name, app=app)
                blob_path = f"diary_photos/{safe_uid}/{trip_id}/{filename}"
                blob = bucket.blob(blob_path)
                blob.upload_from_string(content, content_type=norm_mime)
                try:
                    blob.make_public()
                    public_url = blob.public_url
                except Exception:
                    public_url = f"/api/v1/diary/photos/{safe_uid}/{filename}"
                return {
                    "photo_id": photo_id,
                    "filename": filename,
                    "url": public_url,
                    "storage": "firebase",
                }
            except Exception as exc:
                logger.warning("Firebase Storage upload unavailable (%s) — using local storage fallback", exc)

        # 2. Local filesystem storage (always also keep local copy or fallback)
        user_dir = _storage_root() / safe_uid
        user_dir.mkdir(parents=True, exist_ok=True)
        dest = user_dir / filename
        dest.write_bytes(content)

        return {
            "photo_id": photo_id,
            "filename": filename,
            "url": f"/api/v1/diary/photos/{safe_uid}/{filename}",
            "storage": "local",
        }

    def read_local_photo(self, user_id: str, filename: str) -> tuple[bytes, str] | None:
        if not (_SAFE_SEGMENT_RE.match(user_id) and _SAFE_SEGMENT_RE.match(filename)):
            return None
        root = _storage_root().resolve()
        candidate = (root / user_id / filename).resolve()
        if root not in candidate.parents or not candidate.is_file():
            return None
        ext = candidate.suffix.lower()
        mime = _EXT_TO_MIME.get(ext, "application/octet-stream")
        return candidate.read_bytes(), mime

    def read_bytes_from_photo_record(self, photo: dict[str, Any]) -> bytes | None:
        """Load image bytes from a stored diary photo dict for PDF embedding."""
        url = str(photo.get("url") or "").strip()
        marker = "/diary/photos/"
        if marker in url:
            tail = url.split(marker, 1)[1].split("?", 1)[0]
            parts = [p for p in tail.split("/") if p]
            if len(parts) == 2:
                loaded = self.read_local_photo(parts[0], parts[1])
                if loaded:
                    return loaded[0]
        if url.startswith("http://") or url.startswith("https://"):
            try:
                import httpx
                with httpx.Client(timeout=4.0) as client:
                    resp = client.get(url)
                if resp.status_code == 200 and resp.content:
                    return resp.content
            except Exception:
                return None
        return None


_photo_storage = DiaryPhotoStorage()


def get_diary_photo_storage() -> DiaryPhotoStorage:
    return _photo_storage
