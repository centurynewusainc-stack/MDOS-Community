from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Mapping


logger = logging.getLogger("mdos.document_processor")

SUPPORTED_DOCUMENT_EXTENSIONS = frozenset(
    {".md", ".markdown", ".txt", ".pdf", ".doc", ".docx", ".xlsx", ".pptx"}
)
PARSER_ADAPTER_VERSION = "1"
DEFAULT_PARSE_TIMEOUT_SECONDS = 30.0
LIBREOFFICE_TIMEOUT_SECONDS = 20.0
_MARKITDOWN_ENV_LOCK = threading.Lock()

_MIME_TYPES = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".txt": "text/plain",
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}
_COMPATIBILITY_FALLBACK_EXTENSIONS = frozenset(
    {".md", ".markdown", ".txt", ".docx", ".xlsx", ".pptx"}
)


@dataclass(frozen=True)
class ParsedDocument:
    markdown: str
    parser_name: str
    parser_version: str
    source_extension: str
    mime_type: str | None = None
    metadata: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    quality_score: float = 1.0
    duration_ms: int = 0

    @property
    def source_mime_type(self) -> str | None:
        """Backward-compatible name used by the persisted ParseArtifact model."""

        return self.mime_type


class DocumentProcessingError(ValueError):
    """Raised when a document cannot produce a trustworthy parse result."""


class _PrimaryParserError(RuntimeError):
    """Internal signal that permits a compatibility reader for safe formats."""


def supported_extensions() -> set[str]:
    return set(SUPPORTED_DOCUMENT_EXTENSIONS)


def parse_artifact_from_result(
    result: Mapping[str, Any],
    *,
    expected_extension: str,
    expected_mime_type: str | None,
) -> ParsedDocument:
    """Rebuild a canonical artifact bound to the parent parser request."""

    try:
        expected_extension = _normalize_extension(expected_extension)
        if expected_extension not in SUPPORTED_DOCUMENT_EXTENSIONS:
            raise TypeError("expected_extension is unsupported")
        if expected_mime_type is not None and (
            not isinstance(expected_mime_type, str)
            or not expected_mime_type
            or len(expected_mime_type) > 120
        ):
            raise TypeError("expected_mime_type is invalid")
        markdown = result["markdown"]
        parser_name = result["parser_name"]
        parser_version = result["parser_version"]
        source_extension = result["source_extension"]
        mime_type = result.get("mime_type")
        metadata = result.get("metadata", {})
        warnings = result.get("warnings", [])
        quality_score = result["quality_score"]
        duration_ms = result["duration_ms"]
        if not isinstance(markdown, str) or not markdown.strip():
            raise TypeError("markdown must be a non-empty string")
        allowed_parsers = {
            ("markitdown", _package_version("markitdown", "unknown")),
        }
        if expected_extension in _COMPATIBILITY_FALLBACK_EXTENSIONS:
            allowed_parsers.add(("mdos_compatibility", PARSER_ADAPTER_VERSION))
        if (parser_name, parser_version) not in allowed_parsers:
            raise TypeError("parser identity is unsupported")
        if source_extension != expected_extension:
            raise TypeError("source_extension does not match the request")
        if mime_type is not None and (
            not isinstance(mime_type, str) or not mime_type or len(mime_type) > 120
        ):
            raise TypeError("mime_type must be null or a bounded string")
        if expected_mime_type is not None and mime_type != expected_mime_type:
            raise TypeError("mime_type does not match the request")
        if (
            expected_mime_type is None
            and mime_type is not None
            and mime_type != _MIME_TYPES[expected_extension]
        ):
            raise TypeError("mime_type does not match the request")
        if not isinstance(metadata, dict):
            raise TypeError("metadata must be an object")
        if expected_extension == ".pdf":
            page_count = metadata.get("page_count")
            if (
                isinstance(page_count, bool)
                or not isinstance(page_count, int)
                or page_count <= 0
            ):
                raise TypeError("PDF page_count must be a positive integer")
        if expected_extension == ".txt" and metadata.get("encoding") not in {
            "utf-8",
            "gb18030",
        }:
            raise TypeError("TXT encoding is unsupported")
        if not isinstance(warnings, list) or not all(
            isinstance(warning, str) for warning in warnings
        ):
            raise TypeError("warnings must be a list of strings")
        if (
            isinstance(quality_score, bool)
            or not isinstance(quality_score, (int, float))
            or not 0 <= quality_score <= 1
        ):
            raise TypeError("quality_score must be between zero and one")
        if (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, int)
            or duration_ms < 0
        ):
            raise TypeError("duration_ms must be a non-negative integer")
        parsed = ParsedDocument(
            markdown=markdown,
            parser_name=parser_name,
            parser_version=parser_version,
            source_extension=source_extension,
            mime_type=mime_type,
            metadata=dict(metadata),
            warnings=list(warnings),
            quality_score=float(quality_score),
            duration_ms=duration_ms,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise DocumentProcessingError("invalid parser worker result") from exc
    return parsed


async def process_document_content(file_path: str, ext: str) -> str:
    """Convert a supported document to canonical Markdown."""

    artifact = await process_document_artifact(file_path, ext)
    return artifact.markdown


async def process_document_artifact(
    file_path: str,
    ext: str,
    source_mime_type: str | None = None,
) -> ParsedDocument:
    """Preserve the existing async ingestion contract around the isolated parser."""

    normalized_ext = _normalize_extension(ext)
    path = Path(file_path)
    return await asyncio.to_thread(
        parse_document_isolated,
        path,
        timeout_seconds=DEFAULT_PARSE_TIMEOUT_SECONDS,
        mime_type=source_mime_type,
        source_extension=normalized_ext,
    )


def parse_document(
    path: Path,
    *,
    mime_type: str | None = None,
    source_extension: str | None = None,
) -> ParsedDocument:
    """Parse one local file, applying format-specific trust checks first."""

    source_path = Path(path)
    ext = _normalize_extension(source_extension or source_path.suffix)
    if ext not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise DocumentProcessingError(f"unsupported document format: {ext}")
    if not source_path.is_file():
        raise DocumentProcessingError("document file does not exist or is unreadable")
    if ext in {".docx", ".xlsx", ".pptx"}:
        _validate_openxml(source_path, ext)

    started = time.perf_counter()
    resolved_mime = mime_type or _MIME_TYPES.get(ext) or mimetypes.guess_type(source_path.name)[0]
    metadata: dict[str, Any] = {}

    if ext == ".pdf":
        metadata["page_count"] = _validate_pdf(source_path)
    if ext == ".txt":
        decoded_text, encoding = _read_text_with_encoding(source_path)
        metadata["encoding"] = encoding
        primary = lambda: _convert_decoded_text_with_markitdown(decoded_text)
    elif ext == ".doc":
        primary = lambda: _convert_doc_with_libreoffice(source_path)
    else:
        markitdown_ext = ".md" if ext == ".markdown" else ext
        primary = lambda: _convert_with_markitdown(source_path, markitdown_ext)

    try:
        content = primary().strip()
        if not content:
            raise _PrimaryParserError("parser returned no extractable text")
        return _artifact(
            content,
            parser_name="markitdown",
            parser_version=_package_version("markitdown", "unknown"),
            ext=ext,
            mime_type=resolved_mime,
            metadata=metadata,
            started=started,
        )
    except DocumentProcessingError:
        raise
    except Exception as primary_error:
        if ext not in _COMPATIBILITY_FALLBACK_EXTENSIONS:
            message = (
                "legacy .doc conversion or parsing failed"
                if ext == ".doc"
                else "PDF MarkItDown parsing failed"
            )
            raise DocumentProcessingError(message) from primary_error
        logger.warning(
            "markitdown_conversion_failed path=%s extension=%s error=%s; using compatibility reader",
            source_path.name,
            ext,
            type(primary_error).__name__,
        )
        try:
            fallback = _legacy_convert(source_path, ext).strip()
        except Exception as fallback_error:
            raise DocumentProcessingError("document parsing failed") from fallback_error
        if not fallback:
            raise DocumentProcessingError("document has no extractable text") from primary_error
        return _artifact(
            fallback,
            parser_name="mdos_compatibility",
            parser_version=PARSER_ADAPTER_VERSION,
            ext=ext,
            mime_type=resolved_mime,
            metadata=metadata,
            warnings=["primary_parser_failed"],
            started=started,
        )


def parse_document_isolated(
    path: Path,
    *,
    timeout_seconds: float = DEFAULT_PARSE_TIMEOUT_SECONDS,
    mime_type: str | None = None,
    source_extension: str | None = None,
) -> ParsedDocument:
    """Parse in a spawned worker whose only output is a JSON-safe envelope."""

    from app.services.parse_worker import (
        ParseWorkerError,
        ParseWorkerTimeout,
        run_parse_worker,
    )

    source_path = Path(path)
    ext = _normalize_extension(source_extension or source_path.suffix)
    if ext not in SUPPORTED_DOCUMENT_EXTENSIONS:
        raise DocumentProcessingError(f"unsupported document format: {ext}")
    if not source_path.is_file():
        raise DocumentProcessingError("document file does not exist or is unreadable")
    try:
        envelope = run_parse_worker(
            source_path,
            timeout_seconds=timeout_seconds,
            mime_type=mime_type,
            source_extension=ext,
        )
    except ParseWorkerTimeout as exc:
        raise DocumentProcessingError(
            f"document parsing timeout after {timeout_seconds:g} seconds"
        ) from exc
    except ParseWorkerError as exc:
        raise DocumentProcessingError(str(exc)) from exc

    if envelope.get("status") != "ok":
        error = envelope.get("error")
        if not isinstance(error, dict):
            raise DocumentProcessingError("parser worker returned an invalid error envelope")
        error_type = str(error.get("type") or "DocumentProcessingError")
        message = str(error.get("message") or "document parsing failed")
        raise DocumentProcessingError(f"{error_type}: {message}")
    result = envelope.get("result")
    if not isinstance(result, dict):
        raise DocumentProcessingError("parser worker returned an invalid success envelope")
    return parse_artifact_from_result(
        result,
        expected_extension=ext,
        expected_mime_type=mime_type,
    )


def _normalize_extension(ext: str) -> str:
    value = ext.lower()
    return value if value.startswith(".") else f".{value}"


def _package_version(distribution: str, fallback: str) -> str:
    try:
        return version(distribution)
    except PackageNotFoundError:
        return fallback


def _quality(content: str) -> tuple[float, list[str]]:
    warnings: list[str] = []
    score = 1.0
    if len(content.strip()) < 20:
        warnings.append("short_content")
        score -= 0.35
    if not any(line.lstrip().startswith("#") for line in content.splitlines()):
        warnings.append("structure_not_detected")
        score -= 0.1
    return max(0.0, round(score, 2)), warnings


def _artifact(
    content: str,
    *,
    parser_name: str,
    parser_version: str,
    ext: str,
    mime_type: str | None,
    metadata: Mapping[str, Any],
    started: float,
    warnings: list[str] | None = None,
) -> ParsedDocument:
    quality_score, quality_warnings = _quality(content)
    merged_warnings = list(dict.fromkeys([*(warnings or []), *quality_warnings]))
    return ParsedDocument(
        markdown=content,
        parser_name=parser_name,
        parser_version=parser_version,
        source_extension=ext,
        mime_type=mime_type,
        metadata={
            "character_count": len(content),
            "line_count": len(content.splitlines()),
            "adapter_version": PARSER_ADAPTER_VERSION,
            **metadata,
        },
        warnings=merged_warnings,
        quality_score=quality_score,
        duration_ms=max(0, int((time.perf_counter() - started) * 1000)),
    )


def _convert_with_markitdown(path: Path, ext: str) -> str:
    with _MARKITDOWN_ENV_LOCK:
        disabled_before = os.environ.get("PYTHON_DOTENV_DISABLED")
        os.environ["PYTHON_DOTENV_DISABLED"] = "1"
        try:
            from markitdown import MarkItDown

            converter = MarkItDown(enable_builtins=True, enable_plugins=False)
            result = converter.convert_local(path, file_extension=ext)
        finally:
            if disabled_before is None:
                os.environ.pop("PYTHON_DOTENV_DISABLED", None)
            else:
                os.environ["PYTHON_DOTENV_DISABLED"] = disabled_before
    content = getattr(result, "markdown", None) or getattr(result, "text_content", None)
    return (content or "").strip()


def _convert_decoded_text_with_markitdown(content: str) -> str:
    with tempfile.TemporaryDirectory(prefix="mdos-parser-text-") as directory:
        path = Path(directory) / "normalized.txt"
        path.write_text(content, encoding="utf-8")
        return _convert_with_markitdown(path, ".txt")


def _convert_doc_with_libreoffice(path: Path) -> str:
    if os.name == "nt":
        raise DocumentProcessingError(
            "Windows .doc isolation in Stage A is unsupported; deferred to Stage B"
        )
    executable = shutil.which("soffice") or shutil.which("libreoffice")
    if not executable:
        raise DocumentProcessingError("LibreOffice is required to parse legacy .doc files")

    with tempfile.TemporaryDirectory(prefix="mdos-parser-doc-") as directory:
        output_dir = Path(directory)
        profile_dir = output_dir / "profile"
        command = [
            executable,
            f"-env:UserInstallation={profile_dir.resolve().as_uri()}",
            "--headless",
            "--convert-to",
            "docx",
            "--outdir",
            str(output_dir),
            str(path),
        ]
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            try:
                _stdout, stderr = process.communicate(timeout=LIBREOFFICE_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired as exc:
                raise DocumentProcessingError("LibreOffice conversion timeout") from exc
            if process.returncode != 0:
                detail = (stderr or "").strip()[:200]
                suffix = f": {detail}" if detail else ""
                raise DocumentProcessingError(f"LibreOffice conversion failed{suffix}")
            converted = output_dir / f"{path.stem}.docx"
            if not converted.is_file():
                raise DocumentProcessingError("LibreOffice did not produce a DOCX file")
            return _convert_with_markitdown(converted, ".docx")
        finally:
            if process.poll() is None:
                _stop_subprocess(process)


def _stop_subprocess(process: subprocess.Popen[str]) -> None:
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (AttributeError, ProcessLookupError, PermissionError):
        process.terminate()
    try:
        process.communicate(timeout=1)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (AttributeError, ProcessLookupError, PermissionError):
        process.kill()
    process.communicate()


def _validate_pdf(path: Path) -> int:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise DocumentProcessingError("encrypted PDF files are not supported")
        page_count = len(reader.pages)
        has_text = any((page.extract_text() or "").strip() for page in reader.pages)
    except DocumentProcessingError:
        raise
    except Exception as exc:
        raise DocumentProcessingError("invalid or unreadable PDF") from exc
    if not has_text:
        raise DocumentProcessingError("PDF has no extractable text")
    return page_count


def _validate_openxml(path: Path, ext: str) -> None:
    required_members = {
        ".docx": "word/document.xml",
        ".xlsx": "xl/workbook.xml",
        ".pptx": "ppt/presentation.xml",
    }
    try:
        if not zipfile.is_zipfile(path):
            raise DocumentProcessingError(f"invalid {ext} Open XML container")
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
    except DocumentProcessingError:
        raise
    except (OSError, zipfile.BadZipFile) as exc:
        raise DocumentProcessingError(f"invalid {ext} Open XML container") from exc
    if "[Content_Types].xml" not in names or required_members[ext] not in names:
        raise DocumentProcessingError(f"invalid {ext} Open XML package")


def _read_text_with_encoding(path: Path) -> tuple[str, str]:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8-sig"), "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return raw.decode("gb18030"), "gb18030"
    except UnicodeDecodeError as exc:
        raise DocumentProcessingError("text encoding is neither UTF-8 nor GB18030") from exc


def _legacy_convert(path: Path, ext: str) -> str:
    readers = {
        ".md": _read_text,
        ".markdown": _read_text,
        ".txt": _read_text,
        ".pdf": _read_pdf,
        ".docx": _read_docx,
        ".xlsx": _read_xlsx,
        ".pptx": _read_pptx,
    }
    return readers[ext](path)


def _read_text(path: Path) -> str:
    return _read_text_with_encoding(path)[0]


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    text_parts = []
    for page_number, page in enumerate(reader.pages, 1):
        text = page.extract_text()
        if text:
            text_parts.append(f"## 第 {page_number} 页\n\n{text.strip()}")
    return "\n\n".join(text_parts)


def _read_docx(path: Path) -> str:
    from docx import Document

    doc = Document(path)
    parts = []
    for paragraph in doc.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower() if paragraph.style else ""
        if style.startswith("heading"):
            level = next((int(part) for part in style.split() if part.isdigit()), 2)
            parts.append(f"{'#' * max(1, min(level, 6))} {text}")
        elif "list" in style:
            parts.append(f"- {text}")
        else:
            parts.append(text)
    for table in doc.tables:
        rows = [[cell.text.strip().replace("\n", " ") for cell in row.cells] for row in table.rows]
        if not rows:
            continue
        parts.append("| " + " | ".join(rows[0]) + " |")
        parts.append("| " + " | ".join("---" for _ in rows[0]) + " |")
        parts.extend("| " + " | ".join(row) + " |" for row in rows[1:])
    return "\n\n".join(parts)


def _read_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True)
    text_parts = []
    for sheet in workbook.sheetnames:
        worksheet = workbook[sheet]
        rows = []
        for row in worksheet.iter_rows(values_only=True):
            row_text = " | ".join(str(cell) if cell is not None else "" for cell in row)
            if row_text.strip(" |"):
                rows.append(row_text)
        if rows:
            text_parts.append(f"Sheet: {sheet}\n" + "\n".join(rows))
    return "\n\n".join(text_parts)


def _read_pptx(path: Path) -> str:
    from pptx import Presentation

    presentation = Presentation(path)
    text_parts = []
    for slide_number, slide in enumerate(presentation.slides, 1):
        slide_texts = [
            shape.text
            for shape in slide.shapes
            if hasattr(shape, "text") and shape.text.strip()
        ]
        if slide_texts:
            text_parts.append(f"Slide {slide_number}:\n" + "\n".join(slide_texts))
    return "\n\n".join(text_parts)
