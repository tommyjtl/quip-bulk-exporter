from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ThreadRecord:
    thread_id: str
    sources: set[str] = field(default_factory=set)
    folder_ids: set[str] = field(default_factory=set)
    meta: dict[str, Any] = field(default_factory=dict)

    def to_manifest_entry(self) -> dict[str, Any]:
        thread_type = normalize_thread_type(self.meta)
        thread_class = (self.meta.get("thread_class") or self.meta.get("type") or "").lower()
        supported, skip_reason = classify_export_support(thread_type, thread_class)

        return {
            "thread_id": self.thread_id,
            "title": self.meta.get("title"),
            "type": thread_type,
            "thread_class": thread_class or None,
            "author_id": self.meta.get("author_id"),
            "created_usec": self.meta.get("created_usec"),
            "updated_usec": self.meta.get("updated_usec"),
            "is_deleted": self.meta.get("is_deleted", False),
            "is_template": self.meta.get("is_template", False),
            "secret_path": self.meta.get("secret_path"),
            "link": self.meta.get("link"),
            "folder_ids": sorted(self.folder_ids),
            "sources": sorted(self.sources),
            "supported": supported,
            "skip_reason": skip_reason,
            "export_status": "pending" if supported else "skipped",
        }


@dataclass
class FolderRecord:
    folder_id: str
    title: str
    folder_type: str | None = None
    creator_id: str | None = None
    created_usec: int | None = None
    updated_usec: int | None = None
    parent_id: str | None = None
    root_label: str | None = None
    path: list[str] = field(default_factory=list)
    child_thread_ids: list[str] = field(default_factory=list)
    child_folder_ids: list[str] = field(default_factory=list)
    linked_from_folder_ids: list[str] = field(default_factory=list)

    def to_manifest_entry(self) -> dict[str, Any]:
        return {
            "folder_id": self.folder_id,
            "title": self.title,
            "folder_type": self.folder_type,
            "creator_id": self.creator_id,
            "created_usec": self.created_usec,
            "updated_usec": self.updated_usec,
            "parent_id": self.parent_id,
            "root_label": self.root_label,
            "path": self.path,
            "child_thread_ids": self.child_thread_ids,
            "child_folder_ids": self.child_folder_ids,
            "linked_from_folder_ids": self.linked_from_folder_ids,
        }


def normalize_thread_type(meta: dict[str, Any]) -> str:
    raw = meta.get("type") or meta.get("thread_class") or "unknown"
    return str(raw).lower()


def classify_export_support(thread_type: str, thread_class: str) -> tuple[bool, str | None]:
    combined = f"{thread_type} {thread_class}"
    if "slide" in combined:
        return False, "slides_not_supported"
    if any(token in combined for token in ("document", "spreadsheet", "chat", "channel")):
        return True, None
    if thread_type in {"unknown", ""} and thread_class in {"unknown", ""}:
        return True, None
    return False, f"unsupported_type:{thread_type or thread_class}"
