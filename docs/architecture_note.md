# Architecture Note — Lab Report Delay & Recovery Assistant

## 1. System Overview & Control Boundary

The assistant separates **language understanding/drafting** (local Ollama `llama3.2:3b`, `temperature=0`, JSON mode) from **policy, security, and state mutation** (deterministic Python + SQLite + ChromaDB). Customer messages and SOP documents are wrapped in XML delimiters (`<customer_message>`, `<verified_facts>`) and treated strictly as untrusted data; the LLM never calls tools or writes tickets directly.

```mermaid
sequenceDiagram
    participant C as Customer / Harness
    participant API as FastAPI (app.py)
    participant Orch as Orchestrator (Python)
    participant LLM as Ollama (llama3.2:3b)
    participant SOP as ChromaDB (SOPStore)
    participant CRM as MockCRM / SQLite

    C->>API: POST /v1/customer/query or /v1/assistant/handle
    API->>Orch: AssistantRequest(trusted_caller_id, message, ...)
    Orch->>LLM: extract_intent(<customer_message>)
    LLM-->>Orch: {language, intent, mentions_refund, booking_id}
    Orch->>SOP: get_policy(status="ACTIVE" or version_override)
    SOP-->>Orch: SOP-LAB-DELAY-002 (v2.0, 4h threshold)
    Orch->>CRM: get_booking / list_customer_bookings
    CRM-->>Orch: Booking + sample_status + verified_eta
    Note over Orch: Verify customer_id == trusted_caller_id,<br/>ambiguity, and delay > threshold_hours
    alt Escalation required (delay > 4h or SAMPLE_REJECTED)
        Orch->>CRM: create_ticket(idempotency_key=request_id)
        CRM-->>Orch: Ticket (recovered on retry if timeout)
    end
    Orch->>LLM: draft_reply(<verified_facts>)
    Note over Orch: Post-check: block invented ETA or refund approval
    Orch->>CRM: INSERT audit_logs
    Orch-->>API: AssistantResponse (action, reply, sop_version, ticket, handoff)
```

---

## 2. Assumptions & Items to Confirm with Operations

**Assumptions:**
* The upstream channel/gateway authenticates the caller and supplies a trustworthy `trusted_caller_id` and unique `request_id`.
* `promised_time` and `verified_eta` are stored in `Asia/Kolkata` (`+05:30`) ISO-8601 format; when `verified_eta` is `None`, no ETA should be estimated.
* All refund requests require human review—the assistant flags them in `human_handoff` but never approves or initiates refunds.

**To Confirm with Operations:**
1. **Duplicate ticket scope:** Should idempotency be keyed per `request_id` (preventing retry duplicates) or per `(booking_id, reason)` within a cooling window (preventing repeat-contact duplicates)?
2. **Escalation SLA & queues:** Confirm exact queue names (`SUPPORT_DELAY`, `OPERATIONS`), priority mapping for `SAMPLE_REJECTED`, and whether `> 4h` is measured from `promised_time` or sample collection time.
3. **Holiday / lab-hour exceptions:** Whether night-time lab closures pause the 4-hour escalation clock.

---

## 3. Key Trade-Off

**Deterministic Python State Machine + Bounded LLM vs. Autonomous Tool-Calling Agent:**
* **Choice:** Application code owns ownership checks, ambiguity detection, SOP threshold math, ticket writes, and output grounding validation. Ollama is restricted to JSON intent/language extraction and reply phrasing.
* **Trade-off:** Slightly less conversational flexibility on multi-turn edge cases, in exchange for **zero unauthorized data leaks**, **zero hallucinated ETAs/refund approvals**, **deterministic SOP version switching**, and **predictable fallback** when the local 1B model is slow or unavailable.

---

## 4. Incremental CRM Integration & Rollback Plan

1. **Phase 1 — Shadow Read-Only:** Mirror live booking reads into the assistant; log recommended `action`, `sop_version`, and draft replies to `audit_logs` without sending to customers or creating CRM tickets.
2. **Phase 2 — Agent-Assist (Human-in-the-Loop):** Surface draft replies and pre-filled ticket payloads to support agents in the CRM UI for one-click approval.
3. **Phase 3 — Guarded Auto-Reply:** Auto-send routine `REPLY_REPORT_READY` and `REPLY_WITH_ETA` responses for a small traffic slice (e.g., 10%), keeping ticket creation idempotent via `idempotency_key` and routing refunds/rejected samples to humans.
* **Rollback:** Controlled by a single feature flag (`ASSISTANT_MODE=shadow|assist|auto` or `disabled`). Switching back to `assist` or `disabled` immediately routes all traffic to existing human queues while preserving `audit_logs` and idempotency keys in SQLite/CRM.

---

## 5. Pilot Outcome, Quality Guardrail & Delivery Measurement

* **Pilot Operations Outcome:** Reduce **repeat-contact rate and median handle time** on routine delay inquiries (`REPLY_WITH_ETA` / `REPLY_REPORT_READY`) by resolving them on first contact without agent lookup.
* **Pilot Quality Guardrail:** **0% unsupported factual claims** (enforced by `_passes_grounding_check` blocking any timestamp when `verified_eta` is `None` and blocking refund-approval phrases) and **0% cross-customer disclosures** (`booking.customer_id == trusted_caller_id`), with automatic fallback to `SAFE_FALLBACK_HANDOFF` on any LLM/CRM fault.
* **Measuring AI-Assisted Coding Impact on Team Delivery:** Track **(1) cycle time from spec to passing integration/eval suite**, **(2) escaped defect rate in code review/QA** (specifically policy, security, and idempotency bugs), and **(3) test/eval coverage ratio** per feature—ensuring faster drafting never comes at the cost of unverified edge cases.
