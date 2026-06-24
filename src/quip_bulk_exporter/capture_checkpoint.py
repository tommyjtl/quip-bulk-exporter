from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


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
    data = json.loads(path.read_text(encoding="utf-8"))
    return CaptureCheckpoint(**data)


def save_capture_checkpoint(path: Path, checkpoint: CaptureCheckpoint) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    checkpoint.touch()
    path.write_text(json.dumps(asdict(checkpoint), indent=2, sort_keys=True) + "\n", encoding="utf-8")


def format_capture_progress(checkpoint: CaptureCheckpoint, *, total: int) -> str:
    completed = len(checkpoint.completed_thread_ids)
    failed = len(checkpoint.failed_threads)
    return f"captured={completed}/{total} failed={failed} pending={total - completed - failed}"
