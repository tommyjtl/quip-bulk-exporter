from __future__ import annotations

import json
import logging
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from quip_bulk_exporter.manifest_io import (
    load_folders_manifest,
    load_threads_manifest,
    raw_thread_dir,
    sanitize_path_segment,
    thread_display_name,
)

logger = logging.getLogger(__name__)

LayoutMode = Literal["symlink", "copy"]


@dataclass
class LayoutStats:
    placed: int = 0
    skipped_missing_raw: int = 0
    skipped_unfiled: int = 0
    duplicate_paths: int = 0
    errors: list[str] = field(default_factory=list)


def build_layout(
    output_dir: Path,
    *,
    mode: LayoutMode = "symlink",
    include_unfiled: bool = True,
) -> LayoutStats:
    threads = load_threads_manifest(output_dir)
    folders = load_folders_manifest(output_dir)
    layout_root = output_dir / "layout"
    stats = LayoutStats()

    thread_to_paths = _map_threads_to_folder_paths(threads, folders)
    used_paths: set[Path] = set()

    for thread_id, folder_paths in sorted(thread_to_paths.items()):
        entry = threads[thread_id]
        raw_dir = raw_thread_dir(output_dir, entry)
        if raw_dir is None or not raw_dir.is_dir():
            stats.skipped_missing_raw += 1
            continue

        if not folder_paths:
            if not include_unfiled:
                stats.skipped_unfiled += 1
                continue
            folder_paths = [["_unfiled"]]

        for path_parts in folder_paths:
            dest_dir = layout_root.joinpath(
                *[sanitize_path_segment(part) for part in path_parts],
                thread_display_name(entry),
            )
            if dest_dir in used_paths:
                stats.duplicate_paths += 1
                continue
            used_paths.add(dest_dir)

            try:
                _place_thread(raw_dir, dest_dir, mode=mode)
                stats.placed += 1
            except OSError as exc:
                stats.errors.append(f"{thread_id} -> {dest_dir}: {exc}")

    _write_layout_index(layout_root, thread_to_paths, threads, stats)
    return stats


def _map_threads_to_folder_paths(
    threads: dict[str, dict[str, Any]],
    folders: dict[str, dict[str, Any]],
) -> dict[str, list[list[str]]]:
    mapping: dict[str, list[list[str]]] = {}

    for folder_id, folder in folders.items():
        path = folder.get("path") or []
        if not path:
            title = sanitize_path_segment(str(folder.get("title") or folder_id))
            path = [title]
        for thread_id in folder.get("child_thread_ids") or []:
            if thread_id not in threads:
                continue
            mapping.setdefault(thread_id, [])
            if path not in mapping[thread_id]:
                mapping[thread_id].append(list(path))

    for thread_id, entry in threads.items():
        if not entry.get("supported"):
            continue
        if thread_id not in mapping:
            mapping[thread_id] = []

    return mapping


def _place_thread(raw_dir: Path, dest_dir: Path, *, mode: LayoutMode) -> None:
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    if dest_dir.exists() or dest_dir.is_symlink():
        if dest_dir.is_dir() and not dest_dir.is_symlink():
            shutil.rmtree(dest_dir)
        else:
            dest_dir.unlink()

    if mode == "symlink":
        dest_dir.symlink_to(raw_dir.resolve(), target_is_directory=True)
        return

    shutil.copytree(raw_dir, dest_dir)


def _write_layout_index(
    layout_root: Path,
    thread_to_paths: dict[str, list[list[str]]],
    threads: dict[str, dict[str, Any]],
    stats: LayoutStats,
) -> None:
    index = {
        "threads": {
            thread_id: {
                "title": threads[thread_id].get("title"),
                "type": threads[thread_id].get("type"),
                "folder_paths": paths,
            }
            for thread_id, paths in sorted(thread_to_paths.items())
            if thread_id in threads
        },
        "stats": {
            "placed": stats.placed,
            "skipped_missing_raw": stats.skipped_missing_raw,
            "skipped_unfiled": stats.skipped_unfiled,
            "duplicate_paths": stats.duplicate_paths,
            "error_count": len(stats.errors),
        },
    }
    layout_root.mkdir(parents=True, exist_ok=True)
    index_path = layout_root / "index.json"
    index_path.write_text(
        json.dumps(index, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
