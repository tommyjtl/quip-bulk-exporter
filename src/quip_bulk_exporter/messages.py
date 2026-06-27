from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from quip_bulk_exporter.client import QuipAPIError, QuipClient
from quip_bulk_exporter.manifest_io import (
    is_chat_thread,
    load_threads_manifest,
    raw_thread_dir,
    save_threads_manifest,
    write_json,
)
from quip_bulk_exporter.messages_checkpoint import (
    MessagesCheckpoint,
    format_messages_progress,
    load_messages_checkpoint,
    messages_checkpoint_path,
    save_messages_checkpoint,
)

logger = logging.getLogger(__name__)

MESSAGES_PAGE_SIZE = 100


@dataclass
class MessagesExportStats:
    total: int = 0
    exported: int = 0
    failed: int = 0


def export_messages(
    client: QuipClient,
    *,
    output_dir: Path,
    resume: bool = False,
    fresh: bool = False,
    limit: int | None = None,
    thread_ids: list[str] | None = None,
    include_all_threads: bool = False,
) -> MessagesExportStats:
    threads = load_threads_manifest(output_dir)
    candidates = _select_message_targets(
        threads,
        thread_ids=thread_ids,
        include_all_threads=include_all_threads,
    )
    candidate_set = set(candidates)
    cp_file = messages_checkpoint_path(output_dir)

    checkpoint: MessagesCheckpoint | None = None
    if fresh:
        checkpoint = MessagesCheckpoint()
    elif resume:
        checkpoint = load_messages_checkpoint(cp_file)
        if checkpoint:
            logger.info(
                "Resuming messages export: %s",
                format_messages_progress(
                    checkpoint,
                    total=len(candidates),
                    candidate_ids=candidate_set,
                ),
            )

    if checkpoint is None:
        checkpoint = MessagesCheckpoint()

    completed = set(checkpoint.completed_thread_ids)
    stats = MessagesExportStats(total=len(candidates))

    pending = _pending_message_threads(candidates, checkpoint, threads)
    if limit is not None:
        pending = pending[:limit]

    for index, thread_id in enumerate(pending, start=1):
        entry = threads[thread_id]
        dest_dir = raw_thread_dir(output_dir, entry)
        if dest_dir is None:
            raise ValueError(f"Thread {thread_id} has no output directory")
        messages_path = dest_dir / "messages.json"

        checkpoint.failed_threads.pop(thread_id, None)

        if resume and messages_path.is_file():
            entry["messages_status"] = "exported"
            _mark_completed(checkpoint, thread_id)
            stats.exported += 1
            save_messages_checkpoint(cp_file, checkpoint)
            save_threads_manifest(output_dir, threads)
            continue

        try:
            messages = fetch_all_messages(client, thread_id)
            dest_dir.mkdir(parents=True, exist_ok=True)
            payload = {
                "thread_id": thread_id,
                "title": entry.get("title"),
                "exported_at": datetime.now(UTC).isoformat(),
                "message_count": len(messages),
                "messages": messages,
            }
            write_json(messages_path, payload)
            entry["messages_status"] = "exported"
            _mark_completed(checkpoint, thread_id)
            checkpoint.failed_threads.pop(thread_id, None)
            stats.exported += 1
            logger.info(
                "[%d/%d] Exported %d messages for %s",
                index,
                len(pending),
                len(messages),
                thread_id,
            )
        except QuipAPIError as exc:
            if exc.status_code in {429, 503}:
                save_messages_checkpoint(cp_file, checkpoint)
                save_threads_manifest(output_dir, threads)
                raise
            checkpoint.failed_threads[thread_id] = str(exc)
            entry["messages_status"] = "failed"
            stats.failed += 1
            logger.warning("Failed to export messages for %s: %s", thread_id, exc)

        save_messages_checkpoint(cp_file, checkpoint)
        save_threads_manifest(output_dir, threads)

    return stats


def fetch_all_messages(client: QuipClient, thread_id: str) -> list[dict[str, Any]]:
    collected: list[dict[str, Any]] = []
    max_created_usec: int | None = None

    while True:
        batch = client.get_messages(
            thread_id,
            count=MESSAGES_PAGE_SIZE,
            max_created_usec=max_created_usec,
        )
        if not batch:
            break
        collected.extend(batch)
        oldest_created = min(message["created_usec"] for message in batch)
        if max_created_usec is not None and oldest_created >= max_created_usec:
            break
        max_created_usec = oldest_created - 1

    collected.sort(key=lambda message: message.get("created_usec") or 0)
    return collected


def _select_message_targets(
    threads: dict[str, dict[str, Any]],
    *,
    thread_ids: list[str] | None,
    include_all_threads: bool,
) -> list[str]:
    if thread_ids:
        missing = [thread_id for thread_id in thread_ids if thread_id not in threads]
        if missing:
            raise ValueError(f"Unknown thread IDs in manifest: {', '.join(missing)}")
        return thread_ids

    result: list[str] = []
    for thread_id, entry in sorted(threads.items()):
        if not entry.get("supported"):
            continue
        if include_all_threads or is_chat_thread(entry):
            status = entry.get("messages_status")
            if status in {None, "pending", "failed"}:
                result.append(thread_id)
    return result


def _pending_message_threads(
    candidates: list[str],
    checkpoint: MessagesCheckpoint,
    threads: dict[str, dict[str, Any]],
) -> list[str]:
    completed = set(checkpoint.completed_thread_ids)
    pending: list[str] = []
    for thread_id in candidates:
        if thread_id in completed:
            continue
        if thread_id in checkpoint.failed_threads and threads[thread_id].get("messages_status") != "failed":
            continue
        pending.append(thread_id)
    return pending


def _mark_completed(checkpoint: MessagesCheckpoint, thread_id: str) -> None:
    if thread_id not in checkpoint.completed_thread_ids:
        checkpoint.completed_thread_ids.append(thread_id)
