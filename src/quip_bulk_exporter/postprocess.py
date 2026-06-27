from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from quip_bulk_exporter.manifest_io import json_has_ascii_escapes, load_json, write_json

logger = logging.getLogger(__name__)


@dataclass
class PostprocessStats:
    scanned: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def postprocess_export(
    output_dir: Path,
    *,
    include_manifest: bool = False,
    include_all: bool = False,
    dry_run: bool = False,
) -> PostprocessStats:
    stats = PostprocessStats()
    for path in _json_targets(output_dir, include_manifest=include_manifest, include_all=include_all):
        stats.scanned += 1
        try:
            if _rewrite_json_if_needed(path, dry_run=dry_run):
                stats.updated += 1
            else:
                stats.skipped += 1
        except (OSError, ValueError) as exc:
            stats.errors.append(f"{path}: {exc}")
            logger.warning("Failed to postprocess %s: %s", path, exc)
    return stats


def _json_targets(
    output_dir: Path,
    *,
    include_manifest: bool,
    include_all: bool,
) -> list[Path]:
    if include_all:
        return sorted(output_dir.rglob("*.json"))

    paths: list[Path] = []
    paths.extend(output_dir.glob("raw/chats/*/messages.json"))
    if include_manifest:
        manifest_dir = output_dir / "manifest"
        if manifest_dir.is_dir():
            paths.extend(manifest_dir.glob("*.json"))
    return sorted(set(paths))


def _rewrite_json_if_needed(path: Path, *, dry_run: bool) -> bool:
    text = path.read_text(encoding="utf-8")
    if not json_has_ascii_escapes(text):
        return False
    if dry_run:
        return True
    write_json(path, load_json(path))
    return True
