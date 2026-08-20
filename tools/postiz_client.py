"""Small, defensive client for the Postiz public API.

The module deliberately does not import ``requests``.  Callers inject the
module after they have decided that a network operation is actually needed;
this keeps ``schedule_post --dry-run`` usable in a fresh, offline checkout.

Only idempotent reads and media uploads are retried.  Creating a post is never
retried automatically because a timeout can happen after Postiz accepted the
post, and a second request could publish duplicate content.
"""

from __future__ import annotations

import json
import mimetypes
import time
from pathlib import Path
from typing import Any, Callable


DEFAULT_BASE_URL = "https://api.postiz.com"
RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


class PostizAPIError(RuntimeError):
    """A Postiz HTTP or transport failure with the response body preserved."""

    def __init__(
        self,
        message: str,
        *,
        method: str,
        url: str,
        status: int | None = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.method = method
        self.url = url
        self.status = status
        self.body = body

    def as_dict(self) -> dict[str, Any]:
        return {
            "method": self.method,
            "url": self.url,
            "status": self.status,
            "body": self.body,
        }


def _response_body(response: Any) -> Any:
    """Return JSON when possible and otherwise retain the raw API text."""

    text = getattr(response, "text", "") or ""
    try:
        return response.json()
    except (ValueError, TypeError, AttributeError):
        return text


class PostizClient:
    """Minimal client for the Postiz endpoints used by the content conveyor."""

    def __init__(
        self,
        requests_module: Any,
        api_key: str,
        base_url: str = DEFAULT_BASE_URL,
        *,
        timeout: float = 30,
        max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key:
            raise ValueError("api_key must not be empty")
        self.requests = requests_module
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max(0, max_retries)
        self.sleep = sleep

    def _url(self, path: str) -> str:
        path = "/" + path.lstrip("/")
        # Accept either POSTIZ_BASE_URL=https://host or
        # POSTIZ_BASE_URL=https://host/public/v1 without duplicating the prefix.
        if self.base_url.endswith("/public/v1") and path.startswith("/public/v1/"):
            path = path[len("/public/v1") :]
        return self.base_url + path

    @staticmethod
    def _rewind_files(files: Any) -> None:
        if not isinstance(files, dict):
            return
        for value in files.values():
            candidate = value[1] if isinstance(value, tuple) and len(value) > 1 else value
            if hasattr(candidate, "seek"):
                candidate.seek(0)

    def request(
        self,
        method: str,
        path: str,
        *,
        retry_safe: bool = False,
        **kwargs: Any,
    ) -> Any:
        method = method.upper()
        url = self._url(path)
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = self.api_key
        if "json" in kwargs:
            headers.setdefault("Content-Type", "application/json")

        attempts = self.max_retries + 1 if retry_safe else 1
        last_error: PostizAPIError | None = None
        for attempt in range(attempts):
            if attempt:
                self._rewind_files(kwargs.get("files"))
            try:
                response = self.requests.request(
                    method,
                    url,
                    headers=headers,
                    timeout=self.timeout,
                    **kwargs,
                )
            except Exception as exc:  # requests is intentionally injected
                last_error = PostizAPIError(
                    f"Postiz request failed: {exc}",
                    method=method,
                    url=url,
                    body={"transport_error": str(exc)},
                )
                if attempt + 1 >= attempts:
                    raise last_error from exc
                self.sleep(min(2**attempt, 4))
                continue

            status = int(getattr(response, "status_code", 200))
            body = _response_body(response)
            if 200 <= status < 300:
                return body

            last_error = PostizAPIError(
                f"Postiz returned HTTP {status}",
                method=method,
                url=url,
                status=status,
                body=body,
            )
            if not retry_safe or status not in RETRYABLE_STATUSES or attempt + 1 >= attempts:
                raise last_error

            retry_after = (getattr(response, "headers", {}) or {}).get("Retry-After")
            try:
                delay = min(float(retry_after), 10) if retry_after is not None else min(2**attempt, 4)
            except (TypeError, ValueError):
                delay = min(2**attempt, 4)
            self.sleep(max(0, delay))

        # The loop always returns or raises.  This guard keeps type checkers and
        # unusual mocked clients honest.
        assert last_error is not None
        raise last_error

    def list_integrations(self) -> Any:
        return self.request("GET", "/public/v1/integrations", retry_safe=True)

    def list_posts(
        self,
        *,
        start_date: str | None = None,
        end_date: str | None = None,
        customer: str | None = None,
    ) -> Any:
        params = {
            key: value
            for key, value in {
                "startDate": start_date,
                "endDate": end_date,
                "customer": customer,
            }.items()
            if value is not None
        }
        return self.request("GET", "/public/v1/posts", retry_safe=True, params=params)

    def upload_file(self, path: str | Path) -> dict[str, Any]:
        source = Path(path)
        mime = mimetypes.guess_type(source.name)[0] or "application/octet-stream"
        with source.open("rb") as handle:
            result = self.request(
                "POST",
                "/public/v1/upload",
                retry_safe=True,
                files={"file": (source.name, handle, mime)},
            )
        if not isinstance(result, dict) or not result.get("id") or not result.get("path"):
            raise PostizAPIError(
                "Postiz upload response did not contain id and path",
                method="POST",
                url=self._url("/public/v1/upload"),
                status=200,
                body=result,
            )
        return {"id": result["id"], "path": result["path"]}

    def create_post(self, payload: dict[str, Any]) -> Any:
        # Do not set retry_safe here.  See the module docstring.
        return self.request("POST", "/public/v1/posts", json=payload)

    def delete_post(self, post_id: str) -> Any:
        # A caller should reconcile before retrying an ambiguous delete. Postiz
        # deletes the whole post group represented by this ID.
        return self.request("DELETE", f"/public/v1/posts/{post_id}")

    def post_analytics(self, post_id: str, days: int) -> Any:
        return self.request(
            "GET",
            f"/public/v1/analytics/post/{post_id}",
            retry_safe=True,
            params={"date": days},
        )

    def platform_analytics(self, integration_id: str, days: int) -> Any:
        return self.request(
            "GET",
            f"/public/v1/analytics/{integration_id}",
            retry_safe=True,
            params={"date": days},
        )


def pretty_api_body(body: Any) -> str:
    """Stable human-readable rendering used in the CLI error envelope."""

    if isinstance(body, str):
        return body
    try:
        return json.dumps(body, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return repr(body)
