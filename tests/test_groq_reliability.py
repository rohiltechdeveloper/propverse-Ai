"""Comprehensive offline Groq API reliability tests for PROPVERSE AI.

Uses `httpx2.MockTransport` with real `ChatOpenAI` / `openai` SDK retry,
timeout, backoff, jitter, and `Retry-After` logic so zero real network or
Groq API calls are ever performed.
"""

from __future__ import annotations

import json
from typing import Any, Callable

import httpx2
import openai
import pytest
from langchain_openai import ChatOpenAI

from agents.complaint_agent import ComplaintAnalysisError, analyze_complaint
from agents.emergency_agent import EmergencyAssessmentError, assess_emergency
from agents.llm_config import GROQ_BASE_URL, create_groq_llm
from agents.predictive_agent import analyze_predictive_maintenance
from agents.technician_agent import match_technicians
from schemas.complaint_schema import ComplaintAnalysis
from tests.conftest import make_mock_complaint_llm, make_mock_emergency_llm
from workflows.complaint_workflow import run_complaint_workflow
from workflows.property_maintenance_workflow import run_property_maintenance_workflow
from workflows.property_memory_workflow import add_maintenance_record, create_property_passport

_FAKE_API_KEY = "gsk_test_offline_reliability_key"
_TEST_MODEL = "openai/gpt-oss-20b"


def _chat_completion_response(
    payload: dict[str, Any], *, model: str = _TEST_MODEL
) -> httpx2.Response:
    return httpx2.Response(
        200,
        json={
            "id": "cmpl-offline-001",
            "object": "chat.completion",
            "created": 1700000000,
            "model": model,
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "stop",
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(payload),
                    },
                }
            ],
            "usage": {
                "prompt_tokens": 12,
                "completion_tokens": 18,
                "total_tokens": 30,
            },
        },
    )


def _error_response(
    status_code: int,
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> httpx2.Response:
    return httpx2.Response(
        status_code,
        headers=headers,
        json={
            "error": {
                "message": message,
                "type": "api_error",
                "code": str(status_code),
            }
        },
    )


def _valid_complaint_payload() -> dict[str, Any]:
    return {
        "issue_type": "plumbing",
        "severity": "urgent",
        "required_skill": "plumber",
        "safety_risk": False,
        "confidence": 0.91,
        "recommended_action": "Dispatch a licensed plumber to inspect the leak.",
    }


def _make_transport_chat_openai_cls(
    handler: Callable[[httpx2.Request], httpx2.Response],
    *,
    request_timeout: float | None = None,
    max_retries: int | None = None,
) -> type[Any]:
    """Build a ChatOpenAI subclass injecting an offline httpx2.MockTransport."""
    transport = httpx2.MockTransport(handler)

    class _OfflineTransportChatOpenAI(ChatOpenAI):
        def __init__(self, **kwargs: Any) -> None:
            if request_timeout is not None:
                kwargs["request_timeout"] = request_timeout
            if max_retries is not None:
                kwargs["max_retries"] = max_retries
            kwargs["http_client"] = httpx2.Client(transport=transport)
            super().__init__(**kwargs)

    return _OfflineTransportChatOpenAI


def _patch_env_and_sleep(
    monkeypatch: pytest.MonkeyPatch,
    *,
    random_value: float = 0.0,
) -> list[float]:
    """Configure offline Groq env vars, capture retry sleeps, and pin jitter RNG."""
    monkeypatch.setenv("GROQ_API_KEY", _FAKE_API_KEY)
    monkeypatch.setenv("GROQ_MODEL", _TEST_MODEL)
    monkeypatch.setattr("agents.llm_config.load_dotenv", lambda **_: False)
    monkeypatch.setattr("agents.complaint_agent.load_dotenv", lambda **_: False)
    monkeypatch.setattr("agents.emergency_agent.load_dotenv", lambda **_: False)
    monkeypatch.setattr("agents.technician_agent.load_dotenv", lambda **_: False)
    monkeypatch.setattr("agents.predictive_agent.load_dotenv", lambda **_: False)

    sleeps: list[float] = []
    monkeypatch.setattr("openai._base_client.time.sleep", sleeps.append)
    monkeypatch.setattr("openai._base_client.random", lambda: random_value)
    return sleeps


class TestGroqTimeoutAndMaxRetryBounds:
    """Tests for request timeout propagation, timeout retries, and max retry bounds."""

    def test_configured_request_timeout_propagates_to_http_request_and_client(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch)
        seen_timeouts: list[Any] = []

        # Default create_groq_llm leaves request_timeout unset (None) and inherits SDK max_retries=2.
        default_llm = create_groq_llm(error_cls=RuntimeError)
        assert default_llm.request_timeout is None
        assert default_llm.root_client.max_retries == 2

        def handler(request: httpx2.Request) -> httpx2.Response:
            seen_timeouts.append(request.extensions.get("timeout"))
            return _chat_completion_response(_valid_complaint_payload())

        cls = _make_transport_chat_openai_cls(handler, request_timeout=12.5)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        llm = create_groq_llm(error_cls=RuntimeError, chat_openai_cls=cls)
        assert llm.request_timeout == 12.5
        assert llm.root_client.timeout == 12.5

        result = analyze_complaint("Water is leaking under the kitchen sink.")
        assert isinstance(result, ComplaintAnalysis)
        assert len(seen_timeouts) == 1
        assert seen_timeouts[0] == {
            "connect": 12.5,
            "read": 12.5,
            "write": 12.5,
            "pool": 12.5,
        }
        assert sleeps == []

    def test_timeout_retries_then_recovers_within_default_max_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise httpx2.ReadTimeout("Simulated read timeout", request=request)
            if attempts == 2:
                raise httpx2.ConnectTimeout("Simulated connect timeout", request=request)
            return _chat_completion_response(_valid_complaint_payload())

        cls = _make_transport_chat_openai_cls(handler, request_timeout=5.0)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        result = analyze_complaint("Bathroom sink drain is blocked.")
        assert result.issue_type == "plumbing"
        assert attempts == 3
        assert sleeps == [0.5, 1.0]

    @pytest.mark.parametrize("configured_max_retries", [1, 2])
    def test_persistent_timeout_stops_at_max_retries_and_propagates_timeout_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        configured_max_retries: int,
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            raise httpx2.ReadTimeout("Persistent Groq timeout", request=request)

        cls = _make_transport_chat_openai_cls(
            handler,
            request_timeout=3.0,
            max_retries=configured_max_retries,
        )
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        with pytest.raises(ComplaintAnalysisError, match="timed out") as exc_info:
            analyze_complaint("Water heater stopped working.")

        assert isinstance(exc_info.value.__cause__, openai.APITimeoutError)
        assert attempts == 1 + configured_max_retries
        assert len(sleeps) == configured_max_retries


class TestGroqExponentialBackoffAndJitter:
    """Tests for deterministic exponential backoff cap and bounded retry jitter."""

    def test_exponential_backoff_progression_and_max_delay_cap(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            return _error_response(503, "Service temporarily unavailable")

        cls = _make_transport_chat_openai_cls(handler, max_retries=5)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        with pytest.raises(ComplaintAnalysisError):
            analyze_complaint("AC is not cooling.")

        assert attempts == 6
        # With random() == 0.0 -> jitter = 1.0; SDK delays: 0.5 * 2^n capped at 8.0s.
        assert sleeps == [0.5, 1.0, 2.0, 4.0, 8.0]

    def test_retry_jitter_reduces_delay_within_sdk_25_percent_band(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _run_with_random(random_val: float) -> float:
            sleeps = _patch_env_and_sleep(monkeypatch, random_value=random_val)

            def handler(request: httpx2.Request) -> httpx2.Response:
                return _error_response(503, "Transient overload")

            cls = _make_transport_chat_openai_cls(handler, max_retries=1)
            monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

            with pytest.raises(ComplaintAnalysisError):
                analyze_complaint("Bedroom outlet is loose.")

            assert len(sleeps) == 1
            return sleeps[0]

        delay_upper = _run_with_random(0.0)
        delay_lower = _run_with_random(1.0)

        assert delay_upper == pytest.approx(0.5)
        assert delay_lower == pytest.approx(0.375)
        assert delay_lower < delay_upper


class TestGroqRateLimitsAndTransientFailures:
    """Tests for HTTP 429 Retry-After handling and 500/502/503/504 recovery."""

    def test_http_429_honors_retry_after_header_and_recovers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return _error_response(
                    429,
                    "Rate limit reached",
                    headers={"Retry-After": "4"},
                )
            return _chat_completion_response(_valid_complaint_payload())

        cls = _make_transport_chat_openai_cls(handler)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        result = analyze_complaint("Bathroom pipe has a slow leak.")
        assert result.issue_type == "plumbing"
        assert attempts == 2
        assert sleeps == [4.0]

    def test_http_429_excessive_retry_after_aborts_without_sleeping(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            return _error_response(
                429,
                "Rate limit exceeded for several minutes",
                headers={"Retry-After": "300"},
            )

        cls = _make_transport_chat_openai_cls(handler, max_retries=3)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        with pytest.raises(ComplaintAnalysisError) as exc_info:
            analyze_complaint("Bathroom pipe has a slow leak.")

        assert isinstance(exc_info.value.__cause__, openai.RateLimitError)
        assert attempts == 1
        assert sleeps == []

    @pytest.mark.parametrize("status_code", [500, 502, 503, 504])
    def test_temporary_http_5xx_failures_retry_and_succeed(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status_code: int,
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            if attempts <= 2:
                return _error_response(status_code, f"Temporary HTTP {status_code}")
            return _chat_completion_response(_valid_complaint_payload())

        cls = _make_transport_chat_openai_cls(handler)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        result = analyze_complaint("Water is dripping under the bathroom sink.")
        assert result.issue_type == "plumbing"
        assert attempts == 3
        assert sleeps == [0.5, 1.0]

    @pytest.mark.parametrize("max_retries", [0, 1, 2])
    def test_retries_stop_at_configured_maximum_and_propagate_final_error(
        self,
        monkeypatch: pytest.MonkeyPatch,
        max_retries: int,
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            return _error_response(503, f"Upstream unavailable attempt {attempts}")

        cls = _make_transport_chat_openai_cls(handler, max_retries=max_retries)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        with pytest.raises(
            ComplaintAnalysisError,
            match=f"Upstream unavailable attempt {1 + max_retries}",
        ) as exc_info:
            analyze_complaint("Bathroom ceiling is leaking.")

        assert isinstance(exc_info.value.__cause__, openai.InternalServerError)
        assert attempts == 1 + max_retries
        assert len(sleeps) == max_retries


class TestGroqAuthErrorsAndAgentCompatibility:
    """Tests that auth errors fail fast and all agents remain compatible."""

    @pytest.mark.parametrize(
        ("status_code", "expected_cause"),
        [
            (401, openai.AuthenticationError),
            (403, openai.PermissionDeniedError),
        ],
    )
    def test_authentication_and_permission_errors_are_not_retried(
        self,
        monkeypatch: pytest.MonkeyPatch,
        status_code: int,
        expected_cause: type[Exception],
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal attempts
            attempts += 1
            return _error_response(status_code, f"Auth failure HTTP {status_code}")

        cls = _make_transport_chat_openai_cls(handler, max_retries=3)
        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", cls)

        with pytest.raises(
            ComplaintAnalysisError,
            match=f"Auth failure HTTP {status_code}",
        ) as exc_info:
            analyze_complaint("Water leak in hallway.")

        assert isinstance(exc_info.value.__cause__, expected_cause)
        assert attempts == 1
        assert sleeps == []

    def test_all_existing_agents_compatible_with_create_groq_llm_and_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        seen_urls: list[str] = []
        call_counts = {"complaint": 0, "emergency": 0, "tech": 0, "predictive": 0}

        def _url_recording_handler(
            key: str,
            payload_fn: Callable[[], dict[str, Any]],
            *,
            fail_first: bool = False,
        ) -> Callable[[httpx2.Request], httpx2.Response]:
            def _handle(request: httpx2.Request) -> httpx2.Response:
                seen_urls.append(str(request.url))
                call_counts[key] += 1
                if fail_first and call_counts[key] == 1:
                    return _error_response(503, f"Transient {key} outage")
                return _chat_completion_response(payload_fn())

            return _handle

        c_cls = _make_transport_chat_openai_cls(
            _url_recording_handler("complaint", _valid_complaint_payload, fail_first=True)
        )
        e_cls = _make_transport_chat_openai_cls(
            _url_recording_handler(
                "emergency",
                lambda: {
                    "is_emergency": False,
                    "emergency_type": None,
                    "severity": "routine",
                    "immediate_safety_guidance": "Wait for normal hours.",
                    "escalation_required": False,
                    "confidence": 0.5,
                },
                fail_first=True,
            )
        )
        t_cls = _make_transport_chat_openai_cls(
            _url_recording_handler("tech", lambda: {"ranked_technician_ids": ["T2", "T1"]})
        )
        p_cls = _make_transport_chat_openai_cls(
            _url_recording_handler(
                "predictive",
                lambda: {
                    "property_id": "PROP-REL-1",
                    "analyzed_record_count": 1,
                    "recommendations": [],
                },
            )
        )

        monkeypatch.setattr("agents.complaint_agent.ChatOpenAI", c_cls)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)
        monkeypatch.setattr("agents.technician_agent.ChatOpenAI", t_cls)
        monkeypatch.setattr("agents.predictive_agent.ChatOpenAI", p_cls)

        analysis = analyze_complaint("Water is leaking near bathroom sink.")
        assert analysis.issue_type == "plumbing"

        # Tier 1 deterministic safety floor must still override a downgraded LLM response after retry.
        assessment = assess_emergency(
            "Exposed live electrical wiring is sparking in the hallway."
        )
        assert assessment.is_emergency is True
        assert assessment.severity == "critical"
        assert assessment.escalation_required is True

        ranked = match_technicians(
            analysis,
            [
                {
                    "technician_id": "T1",
                    "name": "Tech One",
                    "skills": ["plumbing"],
                    "availability": "available",
                    "estimated_arrival_minutes": 10,
                    "rating": 4.5,
                },
                {
                    "technician_id": "T2",
                    "name": "Tech Two",
                    "skills": ["plumbing"],
                    "availability": "available",
                    "estimated_arrival_minutes": 15,
                    "rating": 4.9,
                },
            ],
            use_llm_reranking=True,
        )
        assert [t.technician_id for t in ranked] == ["T2", "T1"]

        passport = add_maintenance_record(
            create_property_passport("PROP-REL-1"),
            run_complaint_workflow(
                "AC failed.",
                property_id="PROP-REL-1",
                complaint_llm=make_mock_complaint_llm(),
                emergency_llm=make_mock_emergency_llm(),
            ),
        )
        report = analyze_predictive_maintenance(passport)
        assert report.property_id == "PROP-REL-1"

        assert call_counts == {"complaint": 2, "emergency": 2, "tech": 1, "predictive": 1}
        assert len(sleeps) == 2
        assert all(url.startswith(GROQ_BASE_URL) for url in seen_urls)

    def test_workflow_propagates_groq_failure_without_mock_fallback_or_safety_clearance(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sleeps = _patch_env_and_sleep(monkeypatch, random_value=0.0)
        emergency_attempts = 0

        def handler(request: httpx2.Request) -> httpx2.Response:
            nonlocal emergency_attempts
            emergency_attempts += 1
            return _error_response(502, "Bad gateway from Groq edge")

        e_cls = _make_transport_chat_openai_cls(handler, max_retries=1)
        monkeypatch.setattr("agents.emergency_agent.ChatOpenAI", e_cls)

        result = run_property_maintenance_workflow(
            "Exposed live electrical wire is sparking.",
            complaint_id="CMP-REL-FAIL",
            property_id="PROP-REL-FAIL",
            complaint_llm=make_mock_complaint_llm(),
        )

        assert emergency_attempts == 2
        assert len(sleeps) == 1
        assert result.failed_stage == "emergency_assessment"
        assert result.emergency_assessment is None
        assert result.emergency_cleared is False
        assert any("Emergency assessment failed" in err for err in result.errors)
