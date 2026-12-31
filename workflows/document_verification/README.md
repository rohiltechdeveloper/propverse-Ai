# PROPVERSE AI — Document Verification LangGraph Workflow (`workflows/document_verification/`)

Complete decision-driven LangGraph orchestration connecting **Agents 1–5**, **Decision Engine**, **Allowlisted Tools**, **Isolated Property Memory**, **Human-in-the-Loop (`interrupt`/`Command(resume=...)`)**, **Checkpointing**, **Monitoring**, and **Final Report Generation**.

## Graph Execution Flow
```text
START
  -> initialize_workflow
  -> validate_inputs
  -> retrieve_property_memory
  -> fan_out_documents (Send -> process_single_document per doc in parallel [OCR -> Classification])
  -> aggregate_results
  -> run_completeness (Agent 3)
  -> run_cross_verification (Agent 4)
  -> run_risk_assessment (Agent 5)
  -> decision_engine
       ├─ [RETRY_OCR] -> retry_ocr_documents -> aggregate_results
       ├─ [STOP_WITH_ERROR] -> final_report
       └─ action_execution (Allowlisted Tools)
            ├─ [Human review / escalation required] -> human_review (LangGraph interrupt/resume) -> final_report
            └─ [Clear] -> final_report
  -> END
```

## Public API
- `compile_document_verification_graph(checkpointer=None)`
- `await run_document_verification_workflow(...)` / `run_document_verification_workflow_sync(...)`
- `await resume_document_verification_workflow(...)` / `resume_document_verification_workflow_sync(...)`
- `get_workflow_state(...)`, `get_workflow_status(...)`, `get_final_verification_report(...)`

## Production Checkpointer & DB Requirements
- Development uses `InMemorySaver` via `create_workflow_checkpointer()`.
- Production deployments must substitute an encrypted SQL/Postgres checkpointer (`PostgresSaver`), durable MySQL/Postgres `PropertyMemoryStorageProtocol`, and real notification/DLD adapters while keeping `TransientDocumentVault` non-persistent.
