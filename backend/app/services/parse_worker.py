from __future__ import annotations

import json
import multiprocessing
import queue
import signal
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable


WORKER_STARTUP_TIMEOUT_SECONDS = 10.0


class ParseWorkerTimeout(TimeoutError):
    pass


class ParseWorkerError(RuntimeError):
    pass


class _WorkerTermination(BaseException):
    pass


def _raise_worker_termination(_signum: int, _frame: Any) -> None:
    raise _WorkerTermination("parser worker terminated")


def _worker_main(
    path: str,
    mime_type: str | None,
    source_extension: str,
    result_queue: Any,
) -> None:
    signal.signal(signal.SIGTERM, _raise_worker_termination)
    try:
        from app.services.document_processor import parse_document

        result_queue.put({"status": "ready"})
        parsed = parse_document(
            Path(path),
            mime_type=mime_type,
            source_extension=source_extension,
        )
        result = json.loads(json.dumps(asdict(parsed), ensure_ascii=False))
        envelope = {"status": "ok", "result": result}
    except BaseException as exc:
        envelope = {
            "status": "error",
            "error": {
                "type": type(exc).__name__,
                "message": str(exc) or "document parsing failed",
            },
        }
    result_queue.put(json.loads(json.dumps(envelope, ensure_ascii=False)))


def run_parse_worker(
    path: Path,
    *,
    timeout_seconds: float,
    mime_type: str | None,
    source_extension: str,
    _on_ready: Callable[[], None] | None = None,
    _worker_target: Callable[..., None] | None = None,
    _startup_timeout_seconds: float = WORKER_STARTUP_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    if timeout_seconds < 0:
        raise ParseWorkerError("parser timeout must be non-negative")
    if timeout_seconds == 0:
        raise ParseWorkerTimeout("document parser worker timed out")

    context = multiprocessing.get_context("spawn")
    result_queue = context.Queue(maxsize=1)
    process = context.Process(
        target=_worker_target or _worker_main,
        args=(str(path), mime_type, source_extension, result_queue),
        name="mdos-parse-worker",
    )
    process.start()
    startup_deadline = time.monotonic() + _startup_timeout_seconds
    deadline: float | None = None
    envelope: dict[str, Any] | None = None
    try:
        while envelope is None:
            active_deadline = deadline if deadline is not None else startup_deadline
            remaining = active_deadline - time.monotonic()
            if remaining <= 0:
                _stop_process(process)
                if deadline is None:
                    raise ParseWorkerError("parser worker failed to start")
                raise ParseWorkerTimeout("document parser worker timed out")
            try:
                candidate = result_queue.get(timeout=min(remaining, 0.05))
            except queue.Empty:
                if process.is_alive():
                    continue
                process.join()
                try:
                    candidate = result_queue.get_nowait()
                except queue.Empty as exc:
                    raise ParseWorkerError(
                        f"parser worker exited without a result (exit code {process.exitcode})"
                    ) from exc
            if not isinstance(candidate, dict):
                raise ParseWorkerError("parser worker returned a non-object envelope")
            if candidate.get("status") == "ready":
                if deadline is not None:
                    raise ParseWorkerError("parser worker returned duplicate ready envelope")
                if _on_ready is not None:
                    _on_ready()
                deadline = time.monotonic() + timeout_seconds
                continue
            if deadline is None:
                raise ParseWorkerError("parser worker returned a result before becoming ready")
            envelope = candidate

        process.join(timeout=1)
        if process.is_alive():
            _stop_process(process)
            raise ParseWorkerError("parser worker did not exit after returning a result")
        return envelope
    finally:
        if process.is_alive():
            _stop_process(process)
        else:
            process.join()
        result_queue.close()
        result_queue.cancel_join_thread()


def _stop_process(process: multiprocessing.Process) -> None:
    if not process.is_alive():
        process.join()
        return
    process.terminate()
    process.join(timeout=2)
    if process.is_alive():
        process.kill()
        process.join()
