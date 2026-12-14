# Lab Report Delay & Recovery Assistant — Pre-Requisite Engineering Blueprint

This document defines the architecture, SQLite schema, deterministic guardrails, and implementation checklist required to build the **Healthians Lab Report Delay and Recovery Assistant** using **Python, Ollama, Llama 3.2, ChromaDB, and SQLite**.

---

## 1. Recommended Repository Structure

```text
lab-delay-assistant/
├── README.md                     # Setup, pinned Ollama/Llama 3.2 tag, run/test commands, demo
├── pyproject.toml                # Pinned dependencies (ollama, chromadb, fastapi/typer, pydantic, pytest)
├── data/
│   ├── mock_crm_data.json        # Synthetic customers, bookings, and seeded tickets
│   ├── seed_sqlite.py            # Initializes & seeds assistant.db from mock_crm_data.json
│   ├── assistant.db              # Local SQLite database (CRM + durable tickets + audit trail)
│   ├── sops/
│   │   ├── sop_v1_retired.md     # Retired SOP (2-hour threshold)
│   │   └── sop_v2_active.md      # Active SOP (4-hour threshold, default)
│   └── eval_cases.json           # 22 labelled evaluation cases (EN / HI / Hinglish)
├── src/
│   ├── config.py                 # Configurable clock (Asia/Kolkata), active SOP selector, Ollama/SQLite config
│   ├── models.py                 # Pydantic schemas for Booking, SOP, Ticket, Decision, AuditLog
│   ├── crm_client.py             # Simulated legacy CRM backed by SQLite + fault injection (post-write timeout)
│   ├── sop_store.py              # ChromaDB ingestion & runtime SOP retrieval with version metadata
│   ├── llm_client.py             # Ollama + Llama 3.2 wrapper + timeout/unavailable fallback
│   ├── baseline.py               # Simple rules/template baseline for evaluation comparison
│   ├── orchestrator.py           # Core assistant flow (auth, policy, LLM vs code control, handoff)
│   ├── persistence.py            # SQLite repository for tickets, idempotency keys, and audit logs
│   └── app.py                    # Runnable CLI and/or FastAPI endpoint
├── tests/
│   ├── test_ownership.py         # Cross-account access & ambiguous booking tests
│   ├── test_idempotency.py       # Post-write timeout & retry recovery across restarts
│   ├── test_sop_versions.py      # Active (4h) vs retired (2h) SOP behavior via ChromaDB
│   └── run_eval.py               # Runs baseline vs AI path on eval_cases.json & prints metrics
└── docs/
    ├── architecture_note.md      # <= 2 pages: assumptions, trade-offs, rollout, pilot metrics
    └── ai_assistance_note.md     # Summary of coding assistant usage, verification, rejections
```

---

## 2. Local CPU-Capable Stack (Zero Paid APIs)

- **Language & API/CLI:** Python 3.11+ with `pydantic`, `sqlite3` (stdlib), and `typer` (CLI) or `fastapi` + `uvicorn` (API).
- **Local LLM:** **Ollama** running **Llama 3.2** locally on CPU (`llama3.2:1b` or `llama3.2:3b` pinned via exact digest/tag in `README.md` and `config.py`). Set `temperature=0` and `format="json"` for structured intent/refund extraction.
- **SOP Vector Store:** **ChromaDB** (persistent local client via `chromadb.PersistentClient(path="./chroma_db")` using its built-in CPU-friendly default ONNX embedding function `all-MiniLM-L6-v2`—no external API key required).
  - Store each SOP chunk with metadata: `{"sop_id": "SOP-LAB-DELAY-002", "version": "2.0", "status": "ACTIVE", "threshold_hours": 4}`.
  - Query with `where={"status": "ACTIVE"}` by default, or `where={"version": sop_version_override}` when demonstrating how responses change when the active SOP changes.
- **Database (SQLite):** Single local `assistant.db` with WAL mode (`PRAGMA journal_mode=WAL;`) storing:
  - `customers` & `bookings` (mock legacy CRM read tables)
  - `tickets` with `UNIQUE(idempotency_key)` to guarantee zero duplicate tickets on CRM retries or restarts
  - `audit_logs` recording `request_id`, `customer_id`, `booking_id`, `decision`, `sop_version`, `outcome`, and `created_at`
- **Time Handling:** Inject a `Clock` dependency defaulting to `datetime.now(ZoneInfo("Asia/Kolkata"))`, overridable via `CLOCK_NOW` env var or test fixture.

---

## 3. SQLite Schema (`assistant.db`)

```sql
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL,
    preferred_language TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    package_name TEXT NOT NULL,
    sample_status TEXT NOT NULL,
    promised_time TEXT NOT NULL,
    verified_eta TEXT,
    rejection_reason TEXT,
    report_url TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL,
    booking_id TEXT NOT NULL REFERENCES bookings(booking_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    queue TEXT NOT NULL,
    reason TEXT NOT NULL,
    refund_requested INTEGER NOT NULL DEFAULT 0,
    sop_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    customer_id TEXT,
    booking_id TEXT,
    decision TEXT NOT NULL,
    sop_version TEXT,
    ticket_id TEXT,
    outcome TEXT NOT NULL,
    created_at TEXT NOT NULL
);
```

---

## 4. Control Boundary: Where Code Controls vs. Where Llama 3.2 Acts

| Stage | Controlled By | Responsibility |
| :--- | :--- | :--- |
| **1. Caller Auth & Ownership** | **Application Code** | Verify `booking.customer_id == trusted_caller_id` in SQLite. Never let Llama 3.2 override or guess ownership. |
| **2. Ambiguity Detection** | **Application Code** | If `booking_id` is omitted and caller has `>1` active bookings in SQLite, return a clarification prompt listing booking IDs/test names. |
| **3. SOP Retrieval** | **ChromaDB + App Code** | Query ChromaDB with `where={"status": "ACTIVE"}` (or explicit version override) and expose `sop_id` + `version` in the response and audit log. |
| **4. Intent & Refund Extraction** | **Ollama (Llama 3.2)** | Classify customer message (English/Hindi/Hinglish) into `CHECK_STATUS`, `REQUEST_REFUND`, or `OTHER`, and extract `booking_id` if mentioned. |
| **5. Policy & Action Permission** | **Application Code** | Compute `hours_past_promised = (clock.now() - promised_time)` and enforce exact action (`REPLY_WITH_ETA`, `REPLY_NO_ETA`, `CREATE_TICKET`, `HUMAN_HANDOFF`) using the retrieved SOP threshold. |
| **6. Grounded Reply Drafting** | **Ollama (Llama 3.2)** | Draft a polite reply in the customer's language using **only** verified SQLite CRM fields (`status`, `verified_eta`, `promised_time`). Post-validate in code that no unverified ETA or refund approval appears. |
| **7. Durable Ticket Write** | **Application Code + SQLite** | Generate deterministic `idempotency_key` (`{request_id}` or `{caller_id}:{booking_id}:{rule}`) and `INSERT` into `tickets`. On retry after a simulated post-save timeout, `SELECT` by `idempotency_key` recovers the original ticket with 0 duplicates. |
| **8. Fallback & Handoff** | **Application Code** | If Ollama or CRM fails/times out, switch to deterministic template reply or structured human handoff with verified facts. |

---

## 5. End-to-End Flow

```text
Customer Message + trusted_caller_id + request_id (+ optional booking_id)
   │
   ▼
[1] Ownership & Ambiguity Check (App Code + SQLite)
   ├─ Booking belongs to another customer? ──► Reject safely (NO data leak) + log audit
   └─ Multiple active bookings & no ID?     ──► Ask customer to clarify booking_id
   │
   ▼
[2] Retrieve CRM Status (SQLite) + Active SOP (ChromaDB)
   ├─ CRM unavailable? ─────────────────────► Safe fallback + human handoff
   └─ Query ChromaDB (status="ACTIVE" -> v2.0, 4h threshold; expose version in output)
   │
   ▼
[3] Intent & Refund Detection via Ollama / Llama 3.2 (untrusted input in data tags)
   ├─ Ollama unavailable/timeout? ──────────► Deterministic keyword/template fallback
   └─ Refund requested? ────────────────────► Force human handoff flag
   │
   ▼
[4] Deterministic Decision Engine (App Code)
   ├─ status == REPORT_READY               ──► Reply with report link
   ├─ status == PROCESSING & verified_eta  ──► Reply with verified ETA
   ├─ status == PROCESSING & no ETA:
   │     ├─ delay <= SOP threshold (4h)    ──► Honest status reply (no ticket)
   │     └─ delay > SOP threshold (4h)     ──► Create CRM ticket (idempotent) + reply
   └─ status == SAMPLE_REJECTED            ──► Create Ops ticket (idempotent) + Human Handoff
                                               (include refund flag if requested)
   │
   ▼
[5] Durable Write & Audit Trail (SQLite)
   ├─ Simulate post-save timeout? SQLite commits ticket, mock CRM raises TimeoutError
   ├─ Retry with same request_id/idempotency_key queries SQLite and recovers original ticket
   └─ Persist decision, sop_version, outcome, and request_id in audit_logs across restarts
```

---

## 6. Prompt-Injection & Data-Hygiene Rules

1. **Untrusted Data Delimiters:** Wrap customer messages and ChromaDB SOP text in explicit XML tags (`<customer_message>...</customer_message>`, `<sop_document>...</sop_document>`) in the Llama 3.2 prompt, instructing the model to treat them strictly as data.
2. **Action Allowlist in Code:** Llama 3.2 never calls `create_ticket` or `issue_refund` directly. It only returns structured JSON (`{"intent": "...", "mentions_refund": bool, "reply_draft": "..."}`). Application code decides whether a ticket is created.
3. **Output Grounding Check:** Before sending a Llama 3.2 reply, verify in Python that if `verified_eta` is `None`, the reply does not invent a timestamp or promise a specific delivery hour or refund approval.

---

## 7. Evaluation Metrics to Report

Run both `baseline.py` and `orchestrator.py` against all 22 cases in `eval_cases.json` and report:
- **Correct Resolution Rate (%):** Action + ticket creation + handoff flags match expected label.
- **Unsupported Factual Claims (count):** Reply states an ETA, refund approval, or policy threshold not in SQLite CRM/SOP.
- **Duplicate / Inappropriate Tickets (count):** Tickets created when `delay <= 4h`, on unauthorized bookings, or duplicated on CRM retry.
- **Response Time (p50 / p95 ms):** Measured locally on CPU with Ollama (`llama3.2`) + ChromaDB + SQLite.
