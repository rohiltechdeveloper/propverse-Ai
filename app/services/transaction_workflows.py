"""Durable LangGraph Sale & Rental Transaction Workflows (SQLAlchemyCheckpointSaver).

No `InMemorySaver` is used: all workflow checkpoints persist across restarts in
`lg_checkpoints`, `lg_checkpoint_blobs`, and `lg_checkpoint_writes`.
AI never approves human gates (agreement approval, payment confirmation, ownership transfer,
rental occupancy, PM handover, closure).
"""

from __future__ import annotations

from typing import Any, Literal, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy.orm import Session

from app.services.langgraph_checkpointer import SQLAlchemyCheckpointSaver

SALE_STAGES: tuple[str, ...] = (
    "buyer_owner_confirmation",
    "agreement_preparation",
    "document_review",
    "agreement_approval",
    "upi_payment_instructions",
    "manual_payment_confirmation",
    "registration_milestone",
    "registration_confirmation",
    "ownership_transfer_confirmation",
    "transaction_closure",
)

RENTAL_STAGES: tuple[str, ...] = (
    "buyer_owner_confirmation",
    "rental_agreement_preparation",
    "document_review",
    "agreement_approval",
    "upi_payment_instructions",
    "manual_deposit_rent_confirmation",
    "tenant_onboarding",
    "occupancy_confirmation",
    "property_manager_handover",
    "transaction_closure",
)


class TransactionWorkflowGraphState(TypedDict, total=False):
    transaction_id: int
    transaction_ref: str
    property_id: int
    transaction_type: Literal["SALE", "RENT"]
    handler_role: str
    current_stage: str
    buyer_confirmed: bool
    owner_confirmed: bool
    agreement_prepared: bool
    documents_reviewed: bool
    agreement_approved: bool
    upi_instructions_issued: bool
    payment_confirmed: bool
    # Sale-specific gates
    registration_completed: bool
    ownership_transfer_confirmed: bool
    # Rental-specific gates
    tenant_onboarded: bool
    occupancy_confirmed: bool
    manager_handover_completed: bool
    # Closure
    closed: bool
    last_actor_role: str
    audit_trail: list[str]


def _append_audit(state: TransactionWorkflowGraphState, note: str) -> list[str]:
    trail = list(state.get("audit_trail") or [])
    trail.append(note)
    return trail[-50:]


def _node_confirmation_gate(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if state.get("buyer_confirmed") and state.get("owner_confirmed"):
        next_stage = "agreement_preparation" if state["transaction_type"] == "SALE" else "rental_agreement_preparation"
        return {
            "current_stage": next_stage,
            "audit_trail": _append_audit(state, "buyer_owner_confirmation:completed"),
        }
    return {
        "current_stage": "buyer_owner_confirmation",
        "audit_trail": _append_audit(state, "buyer_owner_confirmation:awaiting_human"),
    }


def _node_agreement_and_docs(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if not state.get("agreement_prepared"):
        stage = "agreement_preparation" if state["transaction_type"] == "SALE" else "rental_agreement_preparation"
        return {"current_stage": stage, "audit_trail": _append_audit(state, f"{stage}:pending")}
    if not state.get("documents_reviewed"):
        return {"current_stage": "document_review", "audit_trail": _append_audit(state, "document_review:pending")}
    if not state.get("agreement_approved"):
        return {"current_stage": "agreement_approval", "audit_trail": _append_audit(state, "agreement_approval:awaiting_human")}
    return {
        "current_stage": "upi_payment_instructions",
        "audit_trail": _append_audit(state, "agreement_approval:completed"),
    }


def _node_payment_gate(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if not state.get("upi_instructions_issued"):
        return {"current_stage": "upi_payment_instructions", "audit_trail": _append_audit(state, "upi_payment_instructions:pending")}
    pay_stage = "manual_payment_confirmation" if state["transaction_type"] == "SALE" else "manual_deposit_rent_confirmation"
    if not state.get("payment_confirmed"):
        return {"current_stage": pay_stage, "audit_trail": _append_audit(state, f"{pay_stage}:awaiting_human")}
    next_stage = "registration_milestone" if state["transaction_type"] == "SALE" else "tenant_onboarding"
    return {"current_stage": next_stage, "audit_trail": _append_audit(state, f"{pay_stage}:confirmed")}


def _node_sale_post_payment(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if not state.get("registration_completed"):
        return {"current_stage": "registration_milestone", "audit_trail": _append_audit(state, "registration_milestone:pending")}
    if not state.get("ownership_transfer_confirmed"):
        return {
            "current_stage": "ownership_transfer_confirmation",
            "audit_trail": _append_audit(state, "ownership_transfer_confirmation:awaiting_human"),
        }
    return {"current_stage": "transaction_closure", "audit_trail": _append_audit(state, "ownership_transfer:confirmed")}


def _node_rental_post_payment(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if not state.get("tenant_onboarded"):
        return {"current_stage": "tenant_onboarding", "audit_trail": _append_audit(state, "tenant_onboarding:pending")}
    if not state.get("occupancy_confirmed"):
        return {"current_stage": "occupancy_confirmation", "audit_trail": _append_audit(state, "occupancy_confirmation:awaiting_human")}
    if not state.get("manager_handover_completed"):
        return {"current_stage": "property_manager_handover", "audit_trail": _append_audit(state, "property_manager_handover:awaiting_human")}
    return {"current_stage": "transaction_closure", "audit_trail": _append_audit(state, "pm_handover:completed")}


def _node_closure_gate(state: TransactionWorkflowGraphState) -> dict[str, Any]:
    if state.get("closed"):
        return {"current_stage": "closed", "audit_trail": _append_audit(state, "transaction_closure:closed")}
    return {"current_stage": "transaction_closure", "audit_trail": _append_audit(state, "transaction_closure:awaiting_owner")}


def _route_post_payment(state: TransactionWorkflowGraphState) -> str:
    return "sale_post_payment" if state["transaction_type"] == "SALE" else "rental_post_payment"


def build_transaction_workflow_graph(db: Session) -> Any:
    """Compile durable Sale + Rental workflow graph backed by SQLAlchemyCheckpointSaver."""
    engine = db.get_bind()
    checkpointer = SQLAlchemyCheckpointSaver(engine)
    graph = StateGraph(TransactionWorkflowGraphState)

    graph.add_node("confirmation_gate", _node_confirmation_gate)
    graph.add_node("agreement_and_docs", _node_agreement_and_docs)
    graph.add_node("payment_gate", _node_payment_gate)
    graph.add_node("sale_post_payment", _node_sale_post_payment)
    graph.add_node("rental_post_payment", _node_rental_post_payment)
    graph.add_node("closure_gate", _node_closure_gate)

    graph.add_edge(START, "confirmation_gate")
    graph.add_conditional_edges(
        "confirmation_gate",
        lambda s: "agreement_and_docs" if (s.get("buyer_confirmed") and s.get("owner_confirmed")) else END,
        {"agreement_and_docs": "agreement_and_docs", END: END},
    )
    graph.add_conditional_edges(
        "agreement_and_docs",
        lambda s: "payment_gate" if (s.get("agreement_prepared") and s.get("documents_reviewed") and s.get("agreement_approved")) else END,
        {"payment_gate": "payment_gate", END: END},
    )
    graph.add_conditional_edges(
        "payment_gate",
        lambda s: _route_post_payment(s) if (s.get("upi_instructions_issued") and s.get("payment_confirmed")) else END,
        {"sale_post_payment": "sale_post_payment", "rental_post_payment": "rental_post_payment", END: END},
    )
    graph.add_conditional_edges(
        "sale_post_payment",
        lambda s: "closure_gate" if (s.get("registration_completed") and s.get("ownership_transfer_confirmed")) else END,
        {"closure_gate": "closure_gate", END: END},
    )
    graph.add_conditional_edges(
        "rental_post_payment",
        lambda s: "closure_gate" if (s.get("tenant_onboarded") and s.get("occupancy_confirmed") and s.get("manager_handover_completed")) else END,
        {"closure_gate": "closure_gate", END: END},
    )
    graph.add_edge("closure_gate", END)

    return graph.compile(checkpointer=checkpointer)


def sync_transaction_checkpoint(
    db: Session,
    *,
    thread_id: str,
    state_payload: TransactionWorkflowGraphState,
) -> dict[str, Any]:
    """Execute & durably checkpoint transaction stage progression for `thread_id`."""
    compiled = build_transaction_workflow_graph(db)
    cfg = {"configurable": {"thread_id": thread_id}}
    result = compiled.invoke(state_payload, config=cfg)
    return dict(result)


def get_transaction_checkpoint_state(db: Session, *, thread_id: str) -> Optional[dict[str, Any]]:
    """Read durable LangGraph checkpoint snapshot cleanly from SQLite/MySQL."""
    compiled = build_transaction_workflow_graph(db)
    cfg = {"configurable": {"thread_id": thread_id}}
    snap = compiled.get_state(cfg)
    if snap is None or not getattr(snap, "values", None):
        return None
    return dict(snap.values)
