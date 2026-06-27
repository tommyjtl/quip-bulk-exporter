from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

INVALID_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WHITESPACE = re.compile(r"\s+")
JSON_ASCII_ESCAPE = re.compile(r"\\u[0-9a-fA-F]{4}")


def dumps_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps_json(data) + "\n", encoding="utf-8")


def json_has_ascii_escapes(text: str) -> bool:
    return bool(JSON_ASCII_ESCAPE.search(text))


def load_threads_manifest(output_dir: Path) -> dict[str, dict[str, Any]]:
    path = output_dir / "manifest" / "threads.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"Manifest not found at {path}. Run `quip-export inventory` first."
        )
    return load_json(path)


def save_threads_manifest(output_dir: Path, threads: dict[str, dict[str, Any]]) -> None:
    write_json(output_dir / "manifest" / "threads.json", threads)


def load_folders_manifest(output_dir: Path) -> dict[str, dict[str, Any]]:
    path = output_dir / "manifest" / "folders.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"Folder manifest not found at {path}. Run `quip-export inventory` first."
        )
    return load_json(path)


def sanitize_path_segment(name: str, *, fallback: str = "untitled") -> str:
    cleaned = INVALID_PATH_CHARS.sub("_", name or "").strip().strip(".")
    cleaned = WHITESPACE.sub(" ", cleaned)
    if not cleaned:
        cleaned = fallback
    return cleaned[:200]


def thread_display_name(entry: dict[str, Any]) -> str:
    title = sanitize_path_segment(str(entry.get("title") or entry.get("thread_id") or "untitled"))
    thread_id = entry.get("thread_id") or "unknown"
    return f"{title} [{thread_id}]"


def is_chat_thread(entry: dict[str, Any]) -> bool:
    combined = f"{entry.get('type') or ''} {entry.get('thread_class') or ''}".lower()
    return any(token in combined for token in ("chat", "channel"))


RAW_TYPE_DIRS: dict[str, str] = {
    "document": "documents",
    "spreadsheet": "spreadsheets",
    "chat": "chats",
}


def raw_thread_dir(output_dir: Path, entry: dict[str, Any]) -> Path | None:
    thread_id = entry.get("thread_id")
    if not thread_id:
        return None
    thread_type = (entry.get("type") or "unknown").lower()
    subdir = RAW_TYPE_DIRS.get(thread_type, "other")
    return output_dir / "raw" / subdir / thread_id
