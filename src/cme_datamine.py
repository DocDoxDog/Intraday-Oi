"""Read-only CME DataMine helpers for entitlement and EOD availability probes.

Credentials are read from environment variables and are never logged. File
metadata is returned only from the user's entitled-files List API response.
"""
from __future__ import annotations

import os
import time
from typing import Any

import requests

TOKEN_URL = "https://auth.cmegroup.com/as/token.oauth2"
LIST_URL = "https://datamine.new.cmegroup.com/api/list_entitlements_files"
DOWNLOAD_URL = "https://datamine.new.cmegroup.com/cme/api/v2/download"


class DataMineError(RuntimeError):
    """Sanitized DataMine API error; deliberately excludes response bodies."""


def _flatten_entitlements(payload: Any) -> list[dict[str, Any]]:
    """Flatten the documented DataMine ``data[].files[]`` response shape."""
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise DataMineError("CME_DATAMINE_UNEXPECTED_LIST_RESPONSE")

    rows: list[dict[str, Any]] = []
    group_fields = (
        "category_code",
        "exchange_code",
        "product_code",
        "dataset_code",
        "dataset_name",
        "foi_indicator",
        "period_date",
    )
    for group in payload["data"]:
        if not isinstance(group, dict):
            continue
        base = {key: group.get(key) for key in group_fields}
        files = group.get("files") or []
        if not isinstance(files, list):
            continue
        for file_row in files:
            if not isinstance(file_row, dict):
                continue
            rows.append({
                **base,
                "file_id": file_row.get("file_id"),
                "file_name": file_row.get("file_name"),
                "size": file_row.get("size"),
            })
    return rows


class CMEDataMineClient:
    """Small OAuth client limited to listing entitlements and checking headers."""

    def __init__(
        self,
        api_id: str | None = None,
        api_password: str | None = None,
        *,
        session: requests.Session | None = None,
        timeout: tuple[int, int] = (8, 30),
    ) -> None:
        self.api_id = api_id if api_id is not None else os.getenv("CME_DATAMINE_API_ID", "")
        self.api_password = (
            api_password if api_password is not None else os.getenv("CME_DATAMINE_API_PASSWORD", "")
        )
        self.session = session or requests.Session()
        self.timeout = timeout
        self._access_token: str | None = None
        self._token_expires_at = 0.0
        self._entitled_file_ids: set[str] = set()

    def _token(self) -> str:
        if not self.api_id or not self.api_password:
            raise DataMineError("CME_DATAMINE_CREDENTIALS_MISSING")
        if self._access_token and time.monotonic() < self._token_expires_at:
            return self._access_token

        try:
            response = self.session.post(
                TOKEN_URL,
                data={"grant_type": "client_credentials"},
                auth=(self.api_id, self.api_password),
                timeout=self.timeout,
            )
            response.raise_for_status()
            body = response.json()
        except requests.RequestException as exc:
            raise DataMineError(f"CME_DATAMINE_TOKEN_HTTP_{getattr(exc.response, 'status_code', 'ERROR')}") from None
        except (ValueError, TypeError):
            raise DataMineError("CME_DATAMINE_INVALID_TOKEN_RESPONSE") from None

        token = body.get("access_token") if isinstance(body, dict) else None
        if not isinstance(token, str) or not token:
            raise DataMineError("CME_DATAMINE_TOKEN_MISSING")
        expires_in = body.get("expires_in", 1800)
        try:
            ttl = max(60, int(expires_in) - 60)
        except (TypeError, ValueError):
            ttl = 1740
        self._access_token = token
        self._token_expires_at = time.monotonic() + ttl
        return token

    def list_entitled_files(
        self,
        *,
        category_code: str = "EOD",
        product_code: str | None = None,
        dataset_code: str | None = None,
        period_date: str | None = None,
        limit: int = 10,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List entitled files; limit is bounded to CME's documented maximum."""
        if not 1 <= int(limit) <= 1000:
            raise ValueError("limit must be between 1 and 1000")
        if int(offset) < 0:
            raise ValueError("offset must be non-negative")
        params: dict[str, Any] = {
            "category_code": category_code,
            "limit": int(limit),
            "offset": int(offset),
        }
        for key, value in (
            ("product_code", product_code),
            ("dataset_code", dataset_code),
            ("period_date", period_date),
        ):
            if value:
                params[key] = value

        try:
            response = self.session.get(
                LIST_URL,
                params=params,
                headers={"Authorization": f"Bearer {self._token()}", "User-Agent": "Intraday-Oi-DataMine-Probe/1.0"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
        except DataMineError:
            raise
        except requests.RequestException as exc:
            raise DataMineError(f"CME_DATAMINE_LIST_HTTP_{getattr(exc.response, 'status_code', 'ERROR')}") from None
        except (ValueError, TypeError):
            raise DataMineError("CME_DATAMINE_INVALID_LIST_RESPONSE") from None

        rows = _flatten_entitlements(payload)
        self._entitled_file_ids.update(
            str(row["file_id"]) for row in rows if row.get("file_id")
        )
        return rows

    def check_download_headers(self, file_id: str) -> dict[str, Any]:
        """Check response metadata only for a file ID returned by this client.

        The DataMine ``headers_only=TRUE`` option is used, so the file body is
        not requested or retained.
        """
        if not file_id or file_id not in self._entitled_file_ids:
            raise ValueError("file_id must be returned by this client's List API call")
        response = None
        try:
            response = self.session.get(
                DOWNLOAD_URL,
                params={"fid": file_id, "headers_only": "TRUE"},
                headers={"Authorization": f"Bearer {self._token()}", "User-Agent": "Intraday-Oi-DataMine-Probe/1.0"},
                timeout=self.timeout,
                stream=True,
            )
            response.raise_for_status()
            headers = response.headers
            return {
                "status_code": response.status_code,
                "content_type": headers.get("content-type"),
                "content_length": headers.get("content-length"),
                "content_disposition": headers.get("content-disposition"),
                "etag": headers.get("x-etag"),
                "request_id": headers.get("x-request-id"),
            }
        except requests.RequestException as exc:
            raise DataMineError(f"CME_DATAMINE_DOWNLOAD_HTTP_{getattr(exc.response, 'status_code', 'ERROR')}") from None
        finally:
            if response is not None:
                response.close()
