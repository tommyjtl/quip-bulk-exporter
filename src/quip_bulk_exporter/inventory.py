from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Literal

from quip_bulk_exporter.checkpoint import (
    FolderWalkState,
    InventoryCheckpoint,
    InventoryPhase,
    checkpoint_path,
    checkpoint_to_folders,
    checkpoint_to_threads,
    format_progress,
    load_checkpoint,
    save_checkpoint,
    sync_checkpoint_from_state,
)
from quip_bulk_exporter.client import (
    ADMIN_THREAD_BATCH_SIZE,
    AUTOMATION_THREAD_BATCH_SIZE,
    QuipAPIError,
    QuipClient,
)

from quip_bulk_exporter.records import FolderRecord, ThreadRecord

logger = logging.getLogger(__name__)

Scope = Literal["account", "company"]
FOLDER_BATCH_SIZE = 50
FOLDER_REQUEST_DELAY_SEC = 0.15
USER_PAGE_SIZE = 5000

SYSTEM_ROOTS = {
    "desktop": "desktop_folder_id",
    "private": "private_folder_id",
    "archive": "archive_folder_id",
    "starred": "starred_folder_id",
    "trash": "trash_folder_id",
}


def collect_inventory(
    client: QuipClient,
    *,
    user_id: str,
    user_profile: dict[str, Any],
    scope: Scope,
    output_dir: Path,
    include_trash: bool = False,
    include_deleted_threads: bool = False,
    use_admin_api: bool = False,
    skip_folders: bool = False,
    resume: bool = False,
    fresh: bool = False,
) -> tuple[dict[str, ThreadRecord], dict[str, FolderRecord], dict[str, Any]]:
    cp_file = checkpoint_path(output_dir)
    options = {
        "include_trash": include_trash,
        "include_deleted": include_deleted_threads,
        "skip_folders": skip_folders,
        "scope": scope,
    }

    checkpoint: InventoryCheckpoint | None = None
    if fresh:
        checkpoint = None
    elif resume:
        checkpoint = load_checkpoint(cp_file)
        if checkpoint and checkpoint.user_id != user_id:
            raise ValueError(
                f"Checkpoint belongs to user {checkpoint.user_id}, but token is for {user_id}"
            )
        if checkpoint:
            logger.info("Resuming inventory: %s", format_progress(checkpoint))

    if checkpoint is None:
        checkpoint = InventoryCheckpoint(user_id=user_id, scope=scope, options=options)

    threads = (
        checkpoint_to_threads(checkpoint)
        if checkpoint.phase != "list_threads"
        else {}
    )
    folders = (
        checkpoint_to_folders(checkpoint)
        if checkpoint.phase in {"walk_folders", "enrich_threads", "complete"}
        else {}
    )
    enriched_ids = set(checkpoint.enriched_thread_ids)

    def persist(phase: InventoryPhase | None = None) -> None:
        sync_checkpoint_from_state(
            checkpoint,
            threads=threads,
            folders=folders,
            enriched_thread_ids=sorted(enriched_ids),
        )
        checkpoint.touch(phase)
        save_checkpoint(cp_file, checkpoint)
        logger.info("Checkpoint saved: %s", format_progress(checkpoint))

    if checkpoint.phase == "list_threads":
        if scope == "company":
            _collect_company_threads(client, threads, include_deleted=include_deleted_threads)
        else:
            _collect_user_owned_threads(
                client,
                threads,
                include_deleted=include_deleted_threads,
            )
        chat_thread_id = user_profile.get("chat_thread_id")
        if chat_thread_id:
            record = threads.setdefault(chat_thread_id, ThreadRecord(thread_id=chat_thread_id))
            record.sources.add("user_chat")
        persist("walk_folders" if not skip_folders else "enrich_threads")

    if not skip_folders and checkpoint.phase == "walk_folders":
        root_folder_ids = _user_root_folder_ids(user_profile, include_trash=include_trash)
        walk_state = checkpoint.folder_walk
        if not walk_state.pending and not walk_state.seen:
            walk_state.pending = [[folder_id, None, label] for label, folder_id in root_folder_ids]
            walk_state.seen = []

        _walk_folders(
            client,
            folders,
            threads,
            use_admin_api=use_admin_api,
            seen=set(walk_state.seen),
            pending=_restore_pending(walk_state.pending),
            on_batch=lambda seen_set, pending_list: _save_folder_progress(
                checkpoint,
                threads,
                folders,
                seen_set,
                pending_list,
                cp_file,
            ),
        )
        persist("enrich_threads")

    if checkpoint.phase == "enrich_threads":
        _enrich_threads(
            client,
            threads,
            use_admin_api=use_admin_api,
            skip_thread_ids=enriched_ids,
            on_batch=lambda batch_ids: _save_enrich_progress(
                checkpoint, threads, folders, enriched_ids, batch_ids, cp_file
            ),
        )
        _attach_folder_paths(folders)
        persist("complete")

    return threads, folders, user_profile


def _restore_pending(raw: list[list[str | None]]) -> list[tuple[str, str | None, str | None]]:
    return [(row[0], row[1], row[2] if len(row) > 2 else None) for row in raw]


def _save_folder_progress(
    checkpoint: InventoryCheckpoint,
    threads: dict[str, ThreadRecord],
    folders: dict[str, FolderRecord],
    seen: set[str],
    pending: list[tuple[str, str | None, str | None]],
    cp_file: Path,
) -> None:
    checkpoint.folder_walk = FolderWalkState(
        seen=sorted(seen),
        pending=[[fid, parent, root] for fid, parent, root in pending],
    )
    sync_checkpoint_from_state(checkpoint, threads=threads, folders=folders)
    checkpoint.touch("walk_folders")
    save_checkpoint(cp_file, checkpoint)
    logger.info("Checkpoint saved: %s", format_progress(checkpoint))


def _save_enrich_progress(
    checkpoint: InventoryCheckpoint,
    threads: dict[str, ThreadRecord],
    folders: dict[str, FolderRecord],
    enriched_ids: set[str],
    batch_ids: list[str],
    cp_file: Path,
) -> None:
    enriched_ids.update(batch_ids)
    sync_checkpoint_from_state(
        checkpoint,
        threads=threads,
        folders=folders,
        enriched_thread_ids=sorted(enriched_ids),
    )
    checkpoint.touch("enrich_threads")
    save_checkpoint(cp_file, checkpoint)
    logger.info("Checkpoint saved: %s", format_progress(checkpoint))


def _collect_company_threads(
    client: QuipClient,
    threads: dict[str, ThreadRecord],
    *,
    include_deleted: bool,
) -> None:
    page = 0
    while True:
        response = client.list_company_threads(page=page, include_deleted=include_deleted)
        for thread_id in response.get("thread_ids", []):
            record = threads.setdefault(thread_id, ThreadRecord(thread_id=thread_id))
            record.sources.add("company_list")
        next_page = response.get("next_page")
        if next_page is None or next_page == page:
            break
        page = next_page
    logger.info("Collected %d thread IDs from company list", len(threads))


def _collect_user_owned_threads(
    client: QuipClient,
    threads: dict[str, ThreadRecord],
    *,
    include_deleted: bool,
) -> None:
    cursor: str | None = None
    while True:
        response = client.get_current_user_threads(
            cursor=cursor,
            threads_meta=True,
            include_deleted=include_deleted,
        )
        for thread_id, meta in response.get("threads", {}).items():
            record = threads.setdefault(thread_id, ThreadRecord(thread_id=thread_id))
            record.sources.add("owned")
            if meta:
                record.meta.update(meta)
        cursor = response.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break
    logger.info("Collected %d thread IDs from user ownership", len(threads))


def _user_root_folder_ids(user: dict[str, Any], *, include_trash: bool) -> list[tuple[str, str]]:
    roots: list[tuple[str, str]] = []
    for label, key in SYSTEM_ROOTS.items():
        if label == "trash" and not include_trash:
            continue
        folder_id = user.get(key)
        if folder_id:
            roots.append((label, folder_id))

    for folder_id in user.get("shared_folder_ids") or []:
        roots.append(("shared", folder_id))
    for folder_id in user.get("group_folder_ids") or []:
        roots.append(("group", folder_id))

    return roots


def _walk_folders(
    client: QuipClient,
    folders: dict[str, FolderRecord],
    threads: dict[str, ThreadRecord],
    *,
    use_admin_api: bool,
    seen: set[str],
    pending: list[tuple[str, str | None, str | None]],
    on_batch: Callable[[set[str], list[tuple[str, str | None, str | None]]], None] | None = None,
) -> None:
    while pending:
        batch: list[tuple[str, str | None, str | None]] = []
        while pending and len(batch) < FOLDER_BATCH_SIZE:
            batch.append(pending.pop(0))

        folder_ids: list[str] = []
        for item in batch:
            folder_id = item[0]
            if folder_id not in seen and folder_id not in folder_ids:
                folder_ids.append(folder_id)
        if not folder_ids:
            continue

        response = _fetch_folders(client, folder_ids, use_admin_api=use_admin_api)
        for request_id in folder_ids:
            seen.add(request_id)

        for folder_key, payload in response.items():
            if not isinstance(payload, dict):
                continue
            folder_info = payload.get("folder") or {}
            folder_id = folder_info.get("id") or folder_key
            parent_id = _parent_for_folder(folder_id, batch)
            root_label = _root_label_for_folder(folder_id, batch, folders)

            record = folders.get(folder_id) or FolderRecord(
                folder_id=folder_id,
                title=folder_info.get("title") or folder_id,
            )
            record.title = folder_info.get("title") or record.title
            record.folder_type = folder_info.get("folder_type")
            record.creator_id = folder_info.get("creator_id")
            record.created_usec = folder_info.get("created_usec")
            record.updated_usec = folder_info.get("updated_usec")
            if record.parent_id is None and parent_id:
                record.parent_id = parent_id
            if record.root_label is None and root_label:
                record.root_label = root_label

            child_threads: list[str] = []
            child_folders: list[str] = []
            for child in payload.get("children") or []:
                if not isinstance(child, dict):
                    continue
                if thread_id := child.get("thread_id"):
                    child_threads.append(thread_id)
                    thread_record = threads.setdefault(thread_id, ThreadRecord(thread_id=thread_id))
                    thread_record.sources.add(f"folder:{folder_id}")
                    thread_record.folder_ids.add(folder_id)
                elif subfolder_id := child.get("folder_id"):
                    child_folders.append(subfolder_id)
                    if subfolder_id not in seen:
                        pending.append((subfolder_id, folder_id, root_label or record.root_label))

            record.child_thread_ids = child_threads
            record.child_folder_ids = child_folders
            record.linked_from_folder_ids = list(payload.get("linked_from_folder_ids") or [])
            folders[folder_id] = record

        if on_batch is not None:
            on_batch(seen, pending)

    logger.info("Walked %d folders", len(folders))


def _fetch_folders(
    client: QuipClient,
    folder_ids: list[str],
    *,
    use_admin_api: bool,
) -> dict[str, Any]:
    if not folder_ids:
        return {}
    try:
        return client.get_folders(folder_ids, include_chats=True, use_admin=use_admin_api)
    except QuipAPIError as exc:
        if len(folder_ids) == 1:
            if exc.status_code == 403:
                logger.warning("Skipping inaccessible folder %s", folder_ids[0])
                return {}
            raise
        if exc.status_code not in {400, 403}:
            raise
        logger.warning(
            "Batch folder fetch failed (%s); splitting %d folders into smaller batches",
            exc.status_code,
            len(folder_ids),
        )

    mid = len(folder_ids) // 2
    left = _fetch_folders(client, folder_ids[:mid], use_admin_api=use_admin_api)
    time.sleep(FOLDER_REQUEST_DELAY_SEC)
    right = _fetch_folders(client, folder_ids[mid:], use_admin_api=use_admin_api)
    left.update(right)
    return left


def _parent_for_folder(folder_id: str, batch: list[tuple[str, str | None, str | None]]) -> str | None:
    for fid, parent_id, _ in batch:
        if fid == folder_id:
            return parent_id
    return None


def _root_label_for_folder(
    folder_id: str,
    batch: list[tuple[str, str | None, str | None]],
    folders: dict[str, FolderRecord],
) -> str | None:
    for fid, _, root_label in batch:
        if fid == folder_id:
            return root_label
    return folders.get(folder_id, FolderRecord(folder_id, "")).root_label


def _enrich_threads(
    client: QuipClient,
    threads: dict[str, ThreadRecord],
    *,
    use_admin_api: bool,
    skip_thread_ids: set[str] | None = None,
    on_batch: Callable[[list[str]], None] | None = None,
) -> None:
    skipped = skip_thread_ids or set()
    thread_ids = [thread_id for thread_id in threads if thread_id not in skipped]
    batch_size = (
        ADMIN_THREAD_BATCH_SIZE if use_admin_api else AUTOMATION_THREAD_BATCH_SIZE
    )
    for start in range(0, len(thread_ids), batch_size):
        batch = thread_ids[start : start + batch_size]
        response = client.get_threads_v2(batch, use_admin=use_admin_api)
        for _key, payload in response.items():
            if not isinstance(payload, dict):
                continue
            if error := payload.get("error_description"):
                logger.warning("Thread enrichment error: %s", error)
                continue
            thread_info = payload.get("thread", payload)
            if not isinstance(thread_info, dict):
                continue
            thread_id = thread_info.get("id") or _key
            record = threads.setdefault(thread_id, ThreadRecord(thread_id=thread_id))
            record.meta.update(thread_info)
        if on_batch is not None:
            on_batch(batch)
        time.sleep(FOLDER_REQUEST_DELAY_SEC)
    logger.info("Enriched metadata for %d threads", len(threads))


def _attach_folder_paths(folders: dict[str, FolderRecord]) -> None:
    memo: dict[str, list[str]] = {}

    def path_for(folder_id: str, visiting: set[str]) -> list[str]:
        if folder_id in memo:
            return memo[folder_id]
        if folder_id in visiting:
            return []
        visiting.add(folder_id)
        record = folders.get(folder_id)
        if record is None:
            return []
        title = record.title or folder_id
        if record.parent_id and record.parent_id in folders:
            parent_path = path_for(record.parent_id, visiting)
            result = parent_path + [title]
        elif record.root_label:
            result = [record.root_label, title]
        else:
            result = [title]
        memo[folder_id] = result
        return result

    for folder_id, record in folders.items():
        record.path = path_for(folder_id, set())
        folders[folder_id] = record


def collect_users(client: QuipClient) -> dict[str, Any]:
    if not client.settings.company_id:
        logger.warning("Skipping user directory download: company_id unavailable")
        return {}
    users: dict[str, Any] = {}
    offset = 0
    while True:
        page = client.list_users(count=USER_PAGE_SIZE, offset=offset)
        if not page:
            break
        users.update(page)
        if len(page) < USER_PAGE_SIZE:
            break
        offset += USER_PAGE_SIZE
    logger.info("Collected %d users", len(users))
    return users
