from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlencode

import httpx

from dataclasses import replace

from quip_bulk_exporter.config import Settings
from quip_bulk_exporter.rate_limit import RateLimitGate, format_resume_at, retry_after_seconds

logger = logging.getLogger(__name__)

AUTOMATION_THREAD_BATCH_SIZE = 100
ADMIN_THREAD_BATCH_SIZE = 1000


class QuipAPIError(Exception):
    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class QuipClient:
    def __init__(
        self,
        settings: Settings,
        *,
        timeout: float = 60.0,
        min_request_interval_sec: float = 1.25,
    ):
        self.settings = settings
        self._rate_limit = RateLimitGate(min_interval_sec=min_request_interval_sec)
        self._client = httpx.Client(
            base_url=settings.base_url,
            timeout=timeout,
            headers={
                "Authorization": f"Bearer {settings.token}",
                "Accept": "application/json",
            },
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> QuipClient:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def get_json(self, path: str, *, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", path, params=params)

    def get_bytes(self, path: str, *, params: dict[str, Any] | None = None) -> bytes:
        content = self._request("GET", path, params=params, parse_json=False)
        return content or b""

    def post_json(self, path: str, *, json: dict[str, Any] | None = None) -> Any:
        return self._request("POST", path, json=json)

    def post_form(self, path: str, *, data: dict[str, Any]) -> Any:
        return self._request("POST", path, data=data)

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        max_retries: int = 5,
        parse_json: bool = True,
    ) -> Any:
        for attempt in range(max_retries + 1):
            self._rate_limit.wait_turn()
            headers: dict[str, str] = {}
            if json is not None:
                headers["Content-Type"] = "application/json"
            if data is not None:
                headers["Content-Type"] = "application/x-www-form-urlencoded"

            response = self._client.request(
                method,
                path,
                params=params,
                json=json,
                content=urlencode(data).encode() if data is not None else None,
                headers=headers or None,
            )

            self._rate_limit.mark_request_finished()

            if response.status_code in (429, 503) and attempt < max_retries:
                retry_after = retry_after_seconds(response, attempt=attempt)
                logger.warning(
                    "Rate limited (%s); retrying in %.1fs (~%s) (%s)",
                    response.status_code,
                    retry_after,
                    format_resume_at(retry_after),
                    _format_rate_limit_headers(response),
                )
                self._rate_limit.defer(retry_after)
                continue

            if response.status_code >= 400:
                body: Any
                try:
                    body = response.json()
                except ValueError:
                    body = response.text
                raise QuipAPIError(
                    f"Quip API {method} {path} failed with {response.status_code}",
                    status_code=response.status_code,
                    body=body,
                )

            self._rate_limit.observe_success(response)

            if not response.content:
                return None if parse_json else b""
            if parse_json:
                return response.json()
            return response.content

        raise QuipAPIError(f"Quip API {method} {path} failed after retries")

    def apply_session(self, *, company_id: str | None, user_id: str | None = None) -> None:
        self.settings = replace(
            self.settings,
            company_id=company_id,
            user_id=user_id or self.settings.user_id,
        )

    def get_current_user(self) -> dict[str, Any]:
        return self.get_json("/1/users/current")

    def get_current_user_threads(
        self,
        *,
        cursor: str | None = None,
        limit: int = 100,
        threads_meta: bool = True,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "limit": limit,
            "threads_meta": str(threads_meta).lower(),
            "include_deleted": str(include_deleted).lower(),
        }
        if cursor:
            params["cursor"] = cursor
        return self.get_json("/1/users/current/threads", params=params)

    def resolve_token_user(self) -> dict[str, Any]:
        if not self.settings.company_id:
            raise QuipAPIError("Admin token/get-info requires company_id")
        return self._request(
            "GET",
            "/1/admin/token/get-info",
            json={"token": self.settings.token, "company_id": self.settings.company_id},
        )

    def get_user(self, user_id: str) -> dict[str, Any]:
        return self.get_json(
            f"/2/admin/users/{user_id}",
            params={"company_id": self.settings.company_id},
        )

    def list_company_threads(
        self,
        *,
        page: int = 0,
        include_deleted: bool = False,
        since_timestamp: int | None = None,
        until_timestamp: int | None = None,
    ) -> dict[str, Any]:
        data: dict[str, Any] = {
            "company_id": self.settings.company_id,
            "page": page,
            "include_deleted": str(include_deleted).lower(),
            "sorted_by": "ASC",
        }
        if since_timestamp is not None:
            data["since_timestamp"] = since_timestamp
        if until_timestamp is not None:
            data["until_timestamp"] = until_timestamp
        return self.post_form("/1/admin/threads/list", data=data)

    def get_user_threads(
        self,
        user_id: str,
        *,
        cursor: str | None = None,
        limit: int = 1000,
        threads_meta: bool = True,
        include_deleted: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "company_id": self.settings.company_id,
            "limit": limit,
            "threads_meta": str(threads_meta).lower(),
            "include_deleted": str(include_deleted).lower(),
        }
        if cursor:
            params["cursor"] = cursor
        return self.get_json(f"/2/admin/users/{user_id}/threads", params=params)

    def get_threads_v2(self, thread_ids: list[str], *, use_admin: bool = False) -> dict[str, Any]:
        if use_admin and self.settings.company_id:
            return self.get_json(
                "/2/admin/threads/",
                params={
                    "company_id": self.settings.company_id,
                    "ids": ",".join(thread_ids),
                },
            )
        return self.get_json(
            "/2/threads/",
            params={"ids": ",".join(thread_ids)},
        )

    def get_folders(
        self,
        folder_ids: list[str],
        *,
        include_chats: bool = True,
        use_admin: bool = False,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "ids": ",".join(folder_ids),
            "include_chats": str(include_chats).lower(),
        }
        if use_admin and self.settings.company_id:
            params["company_id"] = self.settings.company_id
            return self.get_json("/1/admin/folders/", params=params)
        return self.get_json("/1/folders/", params=params)

    def get_thread_html_v2(
        self,
        thread_id: str,
        *,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {}
        if cursor:
            params["cursor"] = cursor
        if limit is not None:
            params["limit"] = limit
        return self.get_json(f"/2/threads/{thread_id}/html", params=params or None)

    def get_thread_html(self, thread_id: str) -> tuple[str, int]:
        parts: list[str] = []
        cursor: str | None = None
        pages = 0
        while True:
            response = self.get_thread_html_v2(thread_id, cursor=cursor)
            parts.append(response.get("html") or "")
            pages += 1
            cursor = (response.get("response_metadata") or {}).get("next_cursor")
            if not cursor:
                break
        return "".join(parts), pages

    def export_spreadsheet_xlsx(self, thread_id: str) -> bytes:
        return self.get_bytes(f"/1/threads/{thread_id}/export/xlsx")

    def get_messages(
        self,
        thread_id: str,
        *,
        count: int = 100,
        max_created_usec: int | None = None,
        message_type: str = "message",
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "count": count,
            "message_type": message_type,
        }
        if max_created_usec is not None:
            params["max_created_usec"] = max_created_usec
        result = self.get_json(f"/1/messages/{thread_id}", params=params)
        if not result:
            return []
        if isinstance(result, list):
            return result
        return []

    def list_users(self, *, count: int = 5000, offset: int = 0) -> dict[str, Any]:
        return self.post_form(
            "/1/admin/users/list",
            data={
                "company_id": self.settings.company_id,
                "count": count,
                "offset": offset,
            },
        )


def _format_rate_limit_headers(response: httpx.Response) -> str:
    names = (
        "Retry-After",
        "X-Company-Retry-After",
        "X-Documentbulkexport-Retry-After",
        "X-Ratelimit-Remaining",
        "X-Ratelimit-Reset",
        "X-Company-RateLimit-Remaining",
        "X-Company-RateLimit-Reset",
    )
    parts = [f"{name}={response.headers[name]}" for name in names if name in response.headers]
    return ", ".join(parts) if parts else "no rate-limit headers"
