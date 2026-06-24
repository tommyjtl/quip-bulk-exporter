from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from quip_bulk_exporter.client import QuipClient
from quip_bulk_exporter.config import Settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QuipSession:
    user_id: str
    user: dict[str, Any]
    company_id: str | None = None

    @property
    def is_personal(self) -> bool:
        return self.company_id is None


def resolve_session(client: QuipClient, settings: Settings) -> QuipSession:
    user = client.get_current_user()
    logger.debug("Current user response keys: %s", sorted(user.keys()))

    user_id = settings.user_id or user.get("id")
    if not user_id:
        raise ValueError("Could not determine user_id from the current-user API response.")

    company_id = _normalize_id(settings.company_id or user.get("company_id"))
    if not company_id:
        company_id = _discover_company_id_from_threads(client)

    return QuipSession(company_id=company_id, user_id=user_id, user=user)


def _normalize_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _discover_company_id_from_threads(client: QuipClient) -> str | None:
    response = client.get_current_user_threads(limit=1, threads_meta=True)
    thread_ids = list((response.get("threads") or {}).keys())
    if not thread_ids:
        logger.info("No owned threads found; company_id could not be inferred")
        return None

    payload = client.get_threads_v2(thread_ids[:1], use_admin=False)
    for entry in payload.values():
        if not isinstance(entry, dict):
            continue
        thread = entry.get("thread", entry)
        if isinstance(thread, dict):
            company_id = _normalize_id(thread.get("owning_company_id"))
            if company_id:
                logger.info("Discovered company_id from thread metadata")
                return company_id
    return None
