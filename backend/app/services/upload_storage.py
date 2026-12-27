from __future__ import annotations

import os
from pathlib import Path
import uuid

from fastapi import UploadFile

from app.config import settings


class UploadValidationError(ValueError):
    pass


SIGNATURES = {
    ".pdf": (b"%PDF-",),
    ".docx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".xlsx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    ".pptx": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
}


def _validate_signature(extension: str, first_bytes: bytes) -> None:
    signatures = SIGNATURES.get(extension)
    if signatures and not any(first_bytes.startswith(signature) for signature in signatures):
        raise UploadValidationError("文件内容与扩展名不匹配")
    if extension in {".md", ".txt"} and b"\x00" in first_bytes:
        raise UploadValidationError("Markdown/TXT 必须是纯文本文件")


async def store_upload(file: UploadFile, organization_id: str, extension: str) -> tuple[str, int]:
    base = Path(settings.UPLOAD_DIR).expanduser().resolve()
    target_dir = (base / organization_id).resolve()
    if not target_dir.is_relative_to(base):
        raise UploadValidationError("上传目录越界")
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{uuid.uuid4()}{extension}"
    partial = target.with_suffix(target.suffix + ".part")
    max_bytes = settings.UPLOAD_MAX_FILE_MB * 1024 * 1024
    total = 0
    first_bytes = b""
    try:
        with partial.open("xb") as handle:
            while chunk := await file.read(1024 * 1024):
                if not first_bytes:
                    first_bytes = chunk[:8192]
                    _validate_signature(extension, first_bytes)
                total += len(chunk)
                if total > max_bytes:
                    raise UploadValidationError(f"文件不能超过 {settings.UPLOAD_MAX_FILE_MB}MB")
                handle.write(chunk)
        if total == 0:
            raise UploadValidationError("不能上传空文件")
        os.replace(partial, target)
        return str(target), total
    except Exception:
        partial.unlink(missing_ok=True)
        target.unlink(missing_ok=True)
        raise
