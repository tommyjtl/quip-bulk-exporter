from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from quip_bulk_exporter.records import FolderRecord, ThreadRecord

InventoryPhase = Literal[
    "list_threads",
    "walk_folders",
    "enrich_threads",
    "complete",
]

CHECKPOINT_VERSION = 1


@dataclass
class FolderWalkState:
    seen: list[str] = field(default_factory=list)
    pending: list[list[str | None]] = field(default_factory=list)


@dataclass
class InventoryCheckpoint:
    version: int = CHECKPOINT_VERSION
    phase: InventoryPhase = "list_threads"
    updated_at: str = ""
    user_id: str = ""
    scope: str = "account"
    options: dict[str, Any] = field(default_factory=dict)
    threads: dict[str, dict[str, Any]] = field(default_factory=dict)
    folders: dict[str, dict[str, Any]] = field(default_factory=dict)
    folder_walk: FolderWalkState = field(default_factory=FolderWalkState)
    enriched_thread_ids: list[str] = field(default_factory=list)

    def touch(self, phase: InventoryPhase | None = None) -> None:
        self.updated_at = datetime.now(UTC).isoformat()
        if phase is not None:
            self.phase = phase


def checkpoint_path(output_dir: Path) -> Path:
    return output_dir / "manifest" / "checkpoint.json"


def load_checkpoint(path: Path) -> InventoryCheckpoint | None:
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    walk = data.pop("folder_walk", {})
    cp = InventoryCheckpoint(
        folder_walk=FolderWalkState(
            seen=list(walk.get("seen") or []),
            pending=list(walk.get("pending") or []),
        ),
        **data,
    )
    return cp


def save_checkpoint(path: Path, checkpoint: InventoryCheckpoint) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(checkpoint)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def checkpoint_to_threads(checkpoint: InventoryCheckpoint) -> dict[str, ThreadRecord]:
    threads: dict[str, ThreadRecord] = {}
    for thread_id, raw in checkpoint.threads.items():
        threads[thread_id] = ThreadRecord(
            thread_id=thread_id,
            sources=set(raw.get("sources") or []),
            folder_ids=set(raw.get("folder_ids") or []),
            meta=dict(raw.get("meta") or {}),
        )
    return threads


def checkpoint_to_folders(checkpoint: InventoryCheckpoint) -> dict[str, FolderRecord]:
    folders: dict[str, FolderRecord] = {}
    for folder_id, raw in checkpoint.folders.items():
        folders[folder_id] = FolderRecord(
            folder_id=folder_id,
            title=raw.get("title") or folder_id,
            folder_type=raw.get("folder_type"),
            creator_id=raw.get("creator_id"),
            created_usec=raw.get("created_usec"),
            updated_usec=raw.get("updated_usec"),
            parent_id=raw.get("parent_id"),
            root_label=raw.get("root_label"),
            path=list(raw.get("path") or []),
            child_thread_ids=list(raw.get("child_thread_ids") or []),
            child_folder_ids=list(raw.get("child_folder_ids") or []),
            linked_from_folder_ids=list(raw.get("linked_from_folder_ids") or []),
        )
    return folders


def sync_checkpoint_from_state(
    checkpoint: InventoryCheckpoint,
    *,
    threads: dict[str, ThreadRecord],
    folders: dict[str, FolderRecord],
    folder_walk: FolderWalkState | None = None,
    enriched_thread_ids: list[str] | None = None,
) -> None:
    checkpoint.threads = {
        thread_id: {
            "sources": sorted(record.sources),
            "folder_ids": sorted(record.folder_ids),
            "meta": record.meta,
        }
        for thread_id, record in threads.items()
    }
    checkpoint.folders = {
        folder_id: record.to_manifest_entry()
        for folder_id, record in folders.items()
    }
    if folder_walk is not None:
        checkpoint.folder_walk = folder_walk
    if enriched_thread_ids is not None:
        checkpoint.enriched_thread_ids = enriched_thread_ids


def format_progress(checkpoint: InventoryCheckpoint) -> str:
    thread_count = len(checkpoint.threads)
    folder_count = len(checkpoint.folders)
    pending = len(checkpoint.folder_walk.pending)
    enriched = len(checkpoint.enriched_thread_ids)
    return (
        f"phase={checkpoint.phase} threads={thread_count} folders={folder_count} "
        f"folder_queue={pending} enriched={enriched}/{thread_count}"
    )
