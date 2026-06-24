from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from quip_bulk_exporter.inventory import Scope
from quip_bulk_exporter.records import FolderRecord, ThreadRecord


def write_manifest(
    output_dir: Path,
    *,
    company_id: str | None,
    user_id: str,
    scope: Scope,
    user_profile: dict[str, Any],
    threads: dict[str, ThreadRecord],
    folders: dict[str, FolderRecord],
    users: dict[str, Any],
) -> Path:
    manifest_dir = output_dir / "manifest"
    manifest_dir.mkdir(parents=True, exist_ok=True)

    thread_entries = {
        thread_id: record.to_manifest_entry()
        for thread_id, record in sorted(threads.items())
    }
    folder_entries = {
        folder_id: _folder_entry(record, folders)
        for folder_id, record in sorted(folders.items())
    }

    supported = [t for t in thread_entries.values() if t["supported"]]
    skipped = [t for t in thread_entries.values() if not t["supported"]]
    by_type: dict[str, int] = {}
    for entry in thread_entries.values():
        key = entry.get("type") or "unknown"
        by_type[key] = by_type.get(key, 0) + 1

    index = {
        "generated_at": datetime.now(UTC).isoformat(),
        "company_id": company_id,
        "user_id": user_id,
        "scope": scope,
        "account": {
            "name": user_profile.get("name"),
            "emails": user_profile.get("emails"),
        },
        "stats": {
            "threads_total": len(thread_entries),
            "threads_supported": len(supported),
            "threads_skipped": len(skipped),
            "folders_total": len(folder_entries),
            "users_total": len(users),
            "by_type": by_type,
        },
    }

    _write_json(manifest_dir / "index.json", index)
    _write_json(manifest_dir / "threads.json", thread_entries)
    _write_json(manifest_dir / "folders.json", folder_entries)
    _write_json(manifest_dir / "users.json", users)

    return manifest_dir


def _folder_entry(record: FolderRecord, folders: dict[str, FolderRecord]) -> dict[str, Any]:
    entry = record.to_manifest_entry()
    if not entry["path"]:
        entry["path"] = _compute_path(record.folder_id, folders)
    return entry


def _compute_path(folder_id: str, folders: dict[str, FolderRecord]) -> list[str]:
    parts: list[str] = []
    current_id: str | None = folder_id
    seen: set[str] = set()
    while current_id and current_id not in seen:
        seen.add(current_id)
        current = folders.get(current_id)
        if current is None:
            break
        parts.append(current.title)
        current_id = current.parent_id
    parts.reverse()
    return parts


def _write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
