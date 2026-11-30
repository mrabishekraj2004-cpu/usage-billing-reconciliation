"""Small synchronous client. It never retries requests implicitly."""
from __future__ import annotations

import json
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen


class BillingAPIError(RuntimeError):
    def __init__(self, status_code: int, payload: Any):
        self.status_code = status_code
        self.payload = payload
        code = payload.get("code", "api_error") if isinstance(payload, dict) else "api_error"
        super().__init__(f"Billing API returned HTTP {status_code} ({code})")


class UsageBillingClient:
    """Explicit bearer-token client for versioned job and reviewer endpoints."""

    def __init__(
        self,
        base_url: str,
        access_token: str,
        *,
        timeout: float = 10.0,
        opener: Callable[..., Any] | None = None,
    ):
        parsed = urlsplit(base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
            raise ValueError("base_url must be an HTTP(S) origin")
        if not isinstance(access_token, str) or not access_token.strip():
            raise ValueError("access_token is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self._token = access_token
        self._timeout = timeout
        self._open = opener or urlopen

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> Any:
        body = None if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        headers = {
            "Accept": "application/json",
            "Authorization": f"Bearer {self._token}",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        if idempotency_key is not None:
            if not idempotency_key.strip() or idempotency_key != idempotency_key.strip() or len(idempotency_key) > 200:
                raise ValueError("idempotency_key must contain 1 to 200 characters")
            headers["Idempotency-Key"] = idempotency_key
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with self._open(request, timeout=self._timeout) as response:
                raw = response.read()
                return json.loads(raw) if raw else None
        except HTTPError as response:
            raw = response.read()
            try:
                detail = json.loads(raw) if raw else {}
            except (ValueError, TypeError):
                detail = {}
            raise BillingAPIError(response.code, detail) from None
        except URLError as exc:
            raise RuntimeError("Billing API transport failed") from exc

    @staticmethod
    def _required_key(value: str) -> str:
        if not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > 200:
            raise ValueError("idempotency_key is required and must contain 1 to 200 characters")
        return value

    def create_import_job(self, *, kind: str, records: list[dict[str, Any]], idempotency_key: str):
        key = self._required_key(idempotency_key)
        return self._request("POST", "/v1/jobs/imports",
                             payload={"kind": kind, "records": records}, idempotency_key=key)

    def create_reconciliation_job(
        self, *, issuer: str, invoice_id: str, idempotency_key: str, as_known_at: str | None = None
    ):
        key = self._required_key(idempotency_key)
        payload: dict[str, Any] = {"issuer": issuer, "invoice_id": invoice_id}
        if as_known_at is not None:
            payload["as_known_at"] = as_known_at
        return self._request("POST", "/v1/jobs/reconciliations", payload=payload, idempotency_key=key)

    def get_job(self, job_id: str):
        return self._request("GET", "/v1/jobs/" + quote(job_id, safe=""))

    def list_jobs(self, *, limit: int = 50, cursor: str | None = None):
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        query = {"limit": limit}
        if cursor is not None:
            query["cursor"] = cursor
        return self._request("GET", "/v1/jobs?" + urlencode(query))

    def decide_proposal(self, *, proposal_id: str, decision: str, request_key: str, expected_proposal_hash: str):
        key = self._required_key(request_key)
        if decision not in {"approve", "reject"}:
            raise ValueError("decision must be approve or reject")
        if not expected_proposal_hash:
            raise ValueError("expected_proposal_hash is required; refresh and reconfirm on HTTP 409")
        return self._request(
            "POST", "/v1/proposals/" + quote(proposal_id, safe="") + "/decisions",
            payload={"decision": decision, "request_key": key, "expected_proposal_hash": expected_proposal_hash},
        )
