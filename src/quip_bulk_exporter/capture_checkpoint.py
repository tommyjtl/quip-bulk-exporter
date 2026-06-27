from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from quip_bulk_exporter.manifest_io import load_json, write_json


CAPTURE_CHECKPOINT_VERSION = 1


@dataclass
class CaptureCheckpoint:
    version: int = CAPTURE_CHECKPOINT_VERSION
    updated_at: str = ""
    completed_thread_ids: list[str] = field(default_factory=list)
    failed_threads: dict[str, str] = field(default_factory=dict)

    def touch(self) -> None:
        self.updated_at = datetime.now(UTC).isoformat()


def capture_checkpoint_path(output_dir: Path) -> Path:
    return output_dir / "manifest" / "capture-checkpoint.json"


def load_capture_checkpoint(path: Path) -> CaptureCheckpoint | None:
    if not path.is_file():
        return None
    data = load_json(path)
    return CaptureCheckpoint(**data)


def save_capture_checkpoint(path: Path, checkpoint: CaptureCheckpoint) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.touch()
    write_json(path, asdict(checkpoint))


def format_capture_progress(
    checkpoint: CaptureCheckpoint,
    *,
    total: int,
    candidate_ids: set[str] | None = None,
) -> str:
    if candidate_ids is not None:
        completed = sum(1 for tid in checkpoint.completed_thread_ids if tid in candidate_ids)
        failed = sum(1 for tid in checkpoint.failed_threads if tid in candidate_ids)
    else:
        completed = len(checkpoint.completed_thread_ids)
        failed = len(checkpoint.failed_threads)
    pending = max(0, total - completed - failed)
    return f"captured={completed}/{total} failed={failed} pending={pending}"
