"""Reusable, timeout-bounded, sanitized HTTP Client for the PROPVERSE Python AI Engine."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any, Mapping, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.services.broker_events import sanitize_broker_error_message

logger = logging.getLogger(__name__)

ModelT = TypeVar("ModelT", bound=BaseModel)

_RETRYABLE_STATUS_CODES = frozenset({429, 502, 503, 504})


class AIEngineClientError(RuntimeError):
    """Base controlled error returned by `AIEngineClient` with sanitized details."""

    def __init__(self, message: str, *, status_code: Optional[int] = None) -> None:
        self.status_code = status_code
        super().__init__(sanitize_broker_error_message(message))


class AIEngineTimeoutError(AIEngineClientError):
    """Raised when the AI Engine fails to connect or respond within configured bounds."""


class AIEngineResponseError(AIEngineClientError):
    """Raised when the AI Engine returns non-2xx status or invalid/malformed JSON."""


@dataclass(frozen=True)
class AIEngineClientConfig:
    base_url: str = settings.AI_ENGINE_BASE_URL
    api_key: Optional[str] = settings.AI_ENGINE_API_KEY
    connect_timeout_seconds: float = settings.AI_ENGINE_CONNECT_TIMEOUT_SECONDS
    request_timeout_seconds: float = settings.AI_ENGINE_REQUEST_TIMEOUT_SECONDS
    max_retries: int = settings.AI_ENGINE_MAX_RETRIES


class AIEngineClient:
    """Reusable HTTP integration client for calling the Propverse AI Engine safely."""

    def __init__(
        self,
        *,
        config: Optional[AIEngineClientConfig] = None,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        cfg = config or AIEngineClientConfig()
        clean_base = cfg.base_url.strip().rstrip("/")
        if not clean_base:
            raise ValueError("AI_ENGINE_BASE_URL cannot be empty.")
        self._base_url = clean_base
        self._api_key = (cfg.api_key or "").strip()
        self._max_retries = max(0, int(cfg.max_retries))
        self._timeout = httpx.Timeout(
            timeout=max(0.5, float(cfg.request_timeout_seconds)),
            connect=max(0.2, float(cfg.connect_timeout_seconds)),
        )
        self._transport = transport

    def _build_headers(self, extra_headers: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
            headers["X-AI-Engine-Key"] = self._api_key
        if extra_headers:
            for k, v in extra_headers.items():
                headers[str(k)] = str(v)
        return headers

    def request_json(
        self,
        method: str,
        path: str,
        *,
        json_body: Optional[Mapping[str, Any]] = None,
        params: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        idempotent: bool = False,
        response_model: Optional[Type[ModelT]] = None,
    ) -> dict[str, Any] | ModelT:
        """Send an HTTP request to the AI Engine with strict timeouts and safe retries.

        Retries are permitted ONLY when `idempotent=True`. Non-idempotent requests fail fast on
        the first transient failure so side-effecting calls cannot execute twice accidentally.
        """
        clean_method = method.strip().upper()
        clean_path = "/" + path.lstrip("/")
        attempts_allowed = 1 + (self._max_retries if idempotent else 0)
        req_headers = self._build_headers(headers)

        last_error: Optional[AIEngineClientError] = None
        with httpx.Client(
            base_url=self._base_url,
            timeout=self._timeout,
            transport=self._transport,
        ) as client:
            for attempt in range(1, attempts_allowed + 1):
                try:
                    response = client.request(
                        method=clean_method,
                        url=clean_path,
                        json=dict(json_body) if json_body is not None else None,
                        params=dict(params) if params is not None else None,
                        headers=req_headers,
                    )
                except httpx.TimeoutException as exc:
                    last_error = AIEngineTimeoutError(
                        f"AI Engine request timed out ({type(exc).__name__})."
                    )
                    if attempt < attempts_allowed:
                        continue
                    raise last_error from exc
                except httpx.RequestError as exc:
                    last_error = AIEngineClientError(
                        f"AI Engine network error ({type(exc).__name__})."
                    )
                    if attempt < attempts_allowed:
                        continue
                    raise last_error from exc

                if response.status_code in _RETRYABLE_STATUS_CODES:
                    last_error = AIEngineResponseError(
                        f"AI Engine transient status {response.status_code}.",
                        status_code=response.status_code,
                    )
                    if attempt < attempts_allowed:
                        continue
                    raise last_error

                if response.status_code >= 400:
                    raise AIEngineResponseError(
                        f"AI Engine returned HTTP {response.status_code}.",
                        status_code=response.status_code,
                    )

                try:
                    parsed_json = response.json()
                except ValueError as exc:
                    raise AIEngineResponseError(
                        "AI Engine returned non-JSON response payload.",
                        status_code=response.status_code,
                    ) from exc

                if not isinstance(parsed_json, dict):
                    raise AIEngineResponseError(
                        "AI Engine response JSON root must be an object.",
                        status_code=response.status_code,
                    )

                if response_model is not None:
                    try:
                        return response_model.model_validate(parsed_json)
                    except ValidationError as exc:
                        raise AIEngineResponseError(
                            f"AI Engine response failed schema validation ({exc.error_count()} errors).",
                            status_code=response.status_code,
                        ) from exc

                return parsed_json

        raise last_error or AIEngineClientError("AI Engine request failed.")

    def post_task(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        idempotent: bool = False,
        response_model: Optional[Type[ModelT]] = None,
    ) -> dict[str, Any] | ModelT:
        return self.request_json(
            "POST",
            path,
            json_body=payload,
            idempotent=idempotent,
            response_model=response_model,
        )

    def get_health(self, path: str = "/health") -> dict[str, Any]:
        result = self.request_json("GET", path, idempotent=True)
        assert isinstance(result, dict)
        return result
