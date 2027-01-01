"""Authenticated Internal HTTP Service exposing Propverse Broker AI Agents (port 8001).

Uses Python stdlib `http.server.ThreadingHTTPServer` + existing `agents.broker` modules so no
extra third-party server dependencies are required inside `Propverse AI/.venv`.

Run:
    python ai_http_server.py
"""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
import sys
from typing import Any

from dotenv import load_dotenv

from agents.broker import (
    analyze_broker_enquiry,
    analyze_broker_listing,
    analyze_property_trust,
    draft_channel_communication,
)
from agents.broker.deal_intelligence_agent import (
    analyze_property_offer,
    compare_property_offers,
    generate_negotiation_insights,
    generate_owner_offer_report,
)
from agents.broker.security import sanitize_broker_error
from schemas.broker_schema import (
    BrokerAIConfigurationError,
    BrokerAIExecutionError,
    BrokerAIValidationError,
)

load_dotenv(override=False)

_MAX_BODY_BYTES = 1_048_576  # 1 MB


def _check_auth(headers: Any) -> bool:
    expected = (os.getenv("AI_ENGINE_API_KEY") or "").strip()
    if not expected:
        return True
    auth_hdr = (headers.get("Authorization") or "").strip()
    key_hdr = (headers.get("X-AI-Engine-Key") or "").strip()
    bearer_tok = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
    return hmac.compare_digest(bearer_tok, expected) or hmac.compare_digest(key_hdr, expected)


def dispatch_http_agent_request(path: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    """Pure testable request dispatcher mapping internal HTTP paths to Broker AI Agents."""
    use_mock = bool(payload.get("use_mock", False))
    try:
        if path == "/api/broker-agents/lead-intelligence":
            enquiry_payload = payload.get("enquiry", payload)
            if isinstance(enquiry_payload, dict) and "use_mock" in enquiry_payload:
                enquiry_payload = {k: v for k, v in enquiry_payload.items() if k != "use_mock"}
            res = analyze_broker_enquiry(enquiry_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/broker-agents/listing-intelligence":
            prop_payload = payload.get("property_details", payload)
            clients = payload.get("clients")
            if isinstance(prop_payload, dict):
                prop_payload = {
                    k: v for k, v in prop_payload.items() if k not in ("use_mock", "clients")
                }
            res = analyze_broker_listing(prop_payload, clients=clients, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/broker-agents/property-trust":
            verif_payload = payload.get("verification_data", payload)
            if isinstance(verif_payload, dict) and "use_mock" in verif_payload:
                verif_payload = {k: v for k, v in verif_payload.items() if k != "use_mock"}
            res = analyze_property_trust(verif_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/broker-agents/communication-draft":
            draft_payload = payload.get("draft_request", payload)
            if isinstance(draft_payload, dict) and "use_mock" in draft_payload:
                draft_payload = {k: v for k, v in draft_payload.items() if k != "use_mock"}
            res = draft_channel_communication(draft_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/deal-agents/analyze-offer":
            offer_payload = payload.get("offer", payload)
            if isinstance(offer_payload, dict) and "use_mock" in offer_payload:
                offer_payload = {k: v for k, v in offer_payload.items() if k != "use_mock"}
            res = analyze_property_offer(offer_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/deal-agents/compare-offers":
            comp_payload = payload.get("comparison", payload)
            if isinstance(comp_payload, dict) and "use_mock" in comp_payload:
                comp_payload = {k: v for k, v in comp_payload.items() if k != "use_mock"}
            res = compare_property_offers(comp_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/deal-agents/negotiation-insights":
            neg_payload = payload.get("offer", payload)
            if isinstance(neg_payload, dict) and "use_mock" in neg_payload:
                neg_payload = {k: v for k, v in neg_payload.items() if k != "use_mock"}
            res = generate_negotiation_insights(neg_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        if path == "/api/deal-agents/owner-report":
            rep_payload = payload.get("report_input", payload)
            if isinstance(rep_payload, dict) and "use_mock" in rep_payload:
                rep_payload = {k: v for k, v in rep_payload.items() if k != "use_mock"}
            res = generate_owner_offer_report(rep_payload, use_mock=use_mock)
            return 200, res.model_dump(mode="json")

        return 404, {"detail": f"Unknown endpoint '{path}'."}
    except BrokerAIValidationError as exc:
        return 422, {"detail": sanitize_broker_error(str(exc))}
    except BrokerAIConfigurationError as exc:
        return 503, {"detail": sanitize_broker_error(str(exc))}
    except BrokerAIExecutionError as exc:
        return 502, {"detail": sanitize_broker_error(str(exc))}
    except Exception as exc:
        return 500, {"detail": sanitize_broker_error(type(exc).__name__)}


class PropverseAIHandler(BaseHTTPRequestHandler):
    server_version = "PropverseAI/1.0"

    def _send_json(self, code: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=True).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/health":
            self._send_json(200, {"status": "ok", "service": "propverse-ai-engine"})
            return
        self._send_json(404, {"detail": "Not found"})

    def do_POST(self) -> None:  # noqa: N802
        if not _check_auth(self.headers):
            self._send_json(401, {"detail": "Unauthorized AI Engine request."})
            return

        length_raw = self.headers.get("Content-Length") or "0"
        try:
            length = int(length_raw)
        except ValueError:
            self._send_json(400, {"detail": "Invalid Content-Length header."})
            return
        if length <= 0 or length > _MAX_BODY_BYTES:
            self._send_json(413, {"detail": "Request body size out of bounds."})
            return

        raw_body = self.rfile.read(length)
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_json(400, {"detail": "Invalid JSON body."})
            return
        if not isinstance(payload, dict):
            self._send_json(422, {"detail": "Request JSON root must be an object."})
            return

        clean_path = self.path.split("?", 1)[0]
        code, body = dispatch_http_agent_request(clean_path, payload)
        self._send_json(code, body)


def run_server(host: str = "127.0.0.1", port: int = 8001) -> None:
    httpd = ThreadingHTTPServer((host, port), PropverseAIHandler)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()


if __name__ == "__main__":
    host_arg = os.getenv("AI_ENGINE_HOST", "127.0.0.1")
    port_arg = int(os.getenv("AI_ENGINE_PORT", "8001"))
    sys.stdout.write(f"Starting Propverse AI HTTP server on {host_arg}:{port_arg}\n")
    run_server(host=host_arg, port=port_arg)
