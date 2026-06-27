from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from quip_bulk_exporter.capture_checkpoint import (
    CaptureCheckpoint,
    capture_checkpoint_path,
    format_capture_progress,
    load_capture_checkpoint,
    save_capture_checkpoint,
)
from quip_bulk_exporter.client import QuipAPIError, QuipClient
from quip_bulk_exporter.manifest_io import (
    load_threads_manifest,
    raw_thread_dir,
    save_threads_manifest,
    write_json,
)

logger = logging.getLogger(__name__)

CAPTURE_DELAY_SEC = 0.0


@dataclass
class CaptureStats:
    total: int = 0
    captured: int = 0
    failed: int = 0
    skipped: int = 0


def capture_threads(
    client: QuipClient,
    *,
    output_dir: Path,
    resume: bool = False,
    fresh: bool = False,
    limit: int | None = None,
    thread_ids: list[str] | None = None,
) -> CaptureStats:
    manifest_path = output_dir / "manifest" / "threads.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(
            f"Manifest not found at {manifest_path}. Run `quip-export inventory` first."
        )

    threads = load_threads_manifest(output_dir)
    candidates = _select_capture_targets(threads, thread_ids=thread_ids)
    candidate_set = set(candidates)
    cp_file = capture_checkpoint_path(output_dir)

    checkpoint: CaptureCheckpoint | None = None
    if fresh:
        checkpoint = CaptureCheckpoint()
    elif resume:
        checkpoint = load_capture_checkpoint(cp_file)
        if checkpoint:
            logger.info(
                "Resuming capture: %s",
                format_capture_progress(checkpoint, total=len(candidates), candidate_ids=candidate_set),
            )

    if checkpoint is None:
        checkpoint = CaptureCheckpoint()

    completed = set(checkpoint.completed_thread_ids)
    stats = CaptureStats(total=len(candidates))

    pending = _pending_capture_threads(candidates, checkpoint, threads)
    if limit is not None:
        pending = pending[:limit]

    for index, thread_id in enumerate(pending, start=1):
        entry = threads[thread_id]
        thread_type = (entry.get("type") or "unknown").lower()
        dest_dir = raw_thread_dir(output_dir, entry)
        if dest_dir is None:
            raise ValueError(f"Thread {thread_id} has no output directory")

        checkpoint.failed_threads.pop(thread_id, None)
        if resume and _is_captured(dest_dir, thread_type):
            logger.debug("Skipping already captured thread %s", thread_id)
            entry["export_status"] = "captured"
            _mark_completed(checkpoint, thread_id)
            stats.captured += 1
            save_capture_checkpoint(cp_file, checkpoint)
            save_threads_manifest(output_dir, threads)
            continue

        try:
            files, html_pages = _capture_one(client, thread_id, dest_dir, thread_type)
            _write_meta(dest_dir, entry, files, html_pages=html_pages)
            entry["export_status"] = "captured"
            _mark_completed(checkpoint, thread_id)
            checkpoint.failed_threads.pop(thread_id, None)
            stats.captured += 1
            logger.info(
                "[%d/%d] Captured %s (%s): %s",
                index,
                len(pending),
                thread_id,
                thread_type,
                ", ".join(files),
            )
        except QuipAPIError as exc:
            if exc.status_code in {429, 503}:
                save_capture_checkpoint(cp_file, checkpoint)
                save_threads_manifest(output_dir, threads)
                raise
            error = str(exc)
            checkpoint.failed_threads[thread_id] = error
            entry["export_status"] = "failed"
            stats.failed += 1
            logger.warning("Failed to capture %s: %s", thread_id, error)
        except OSError as exc:
            error = str(exc)
            checkpoint.failed_threads[thread_id] = error
            entry["export_status"] = "failed"
            stats.failed += 1
            logger.warning("Failed to write %s: %s", thread_id, error)

        save_capture_checkpoint(cp_file, checkpoint)
        save_threads_manifest(output_dir, threads)
        time.sleep(CAPTURE_DELAY_SEC)

    stats.skipped = stats.total - stats.captured - stats.failed - len(
        [tid for tid in candidates if tid in completed and tid not in pending]
    )
    return stats


def _select_capture_targets(
    threads: dict[str, dict[str, Any]],
    *,
    thread_ids: list[str] | None,
) -> list[str]:
    if thread_ids:
        missing = [thread_id for thread_id in thread_ids if thread_id not in threads]
        if missing:
            raise ValueError(f"Unknown thread IDs in manifest: {', '.join(missing)}")
        return thread_ids

    return [
        thread_id
        for thread_id, entry in sorted(threads.items())
        if entry.get("supported") and entry.get("export_status") in {None, "pending", "failed"}
    ]


def _pending_capture_threads(
    candidates: list[str],
    checkpoint: CaptureCheckpoint,
    threads: dict[str, dict[str, Any]],
) -> list[str]:
    completed = set(checkpoint.completed_thread_ids)
    pending: list[str] = []
    for thread_id in candidates:
        if thread_id in completed:
            continue
        if thread_id in checkpoint.failed_threads and threads[thread_id].get("export_status") != "failed":
            continue
        pending.append(thread_id)
    return pending


def _is_captured(dest_dir: Path, thread_type: str) -> bool:
    if thread_type == "spreadsheet":
        return (dest_dir / "content.xlsx").is_file() and (dest_dir / "meta.json").is_file()
    return (dest_dir / "content.html").is_file() and (dest_dir / "meta.json").is_file()


def _capture_one(
    client: QuipClient,
    thread_id: str,
    dest_dir: Path,
    thread_type: str,
) -> tuple[list[str], int]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    files: list[str] = []

    if thread_type == "spreadsheet":
        xlsx = client.export_spreadsheet_xlsx(thread_id)
        (dest_dir / "content.xlsx").write_bytes(xlsx)
        files.append("content.xlsx")

    html, pages = client.get_thread_html(thread_id)
    (dest_dir / "content.html").write_text(html, encoding="utf-8")
    files.append("content.html")

    return files, pages


def _write_meta(
    dest_dir: Path,
    entry: dict[str, Any],
    files: list[str],
    *,
    html_pages: int,
) -> None:
    meta = dict(entry)
    meta["capture"] = {
        "captured_at": datetime.now(UTC).isoformat(),
        "files": files,
        "html_pages": html_pages,
    }
    write_json(dest_dir / "meta.json", meta)


def _mark_completed(checkpoint: CaptureCheckpoint, thread_id: str) -> None:
    if thread_id not in checkpoint.completed_thread_ids:
        checkpoint.completed_thread_ids.append(thread_id)
