# Lab Report Delay & Recovery Assistant

Local, CPU-capable prototype using **Python, Ollama (`llama3.2:3b`), ChromaDB, FastAPI, and SQLite**.

## Setup

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Pull pinned local LLM
ollama pull llama3.2:3b

# Initialize & seed SQLite database
cd data && python3 seed_sqlite.py && cd ..
```

### Windows (PowerShell)
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"

ollama pull llama3.2:3b
python -c "from pathlib import Path; from data.seed_sqlite import seed_database; seed_database(Path('data/mock_crm_data.json'), Path('data/assistant.db'))"
```

## Run the API Server

```powershell
.venv\Scripts\python.exe -m uvicorn src.app:app --host 127.0.0.1 --port 8000
```
Open Swagger UI at `http://127.0.0.1:8000/docs`.

## Run Tests & Evaluation

```powershell
# Unit & integration tests (ownership, idempotency, SOP versions, fallbacks)
.venv\Scripts\python.exe -m unittest discover -s tests -v

# 22-case evaluation (live local Ollama)
.venv\Scripts\python.exe tests\run_eval.py

# 22-case evaluation (offline deterministic LLM mock, saves raw JSON to docs/eval_results.json)
.venv\Scripts\python.exe tests\run_eval.py --mock-llm
```

## Reproducible Demo Calls (PowerShell)

1. **Verified ETA (`BK-2026-9001`):**
   ```powershell
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/assistant/handle -ContentType "application/json" -Body '{"request_id":"demo-1","trusted_caller_id":"CUST-1001","booking_id":"BK-2026-9001","message":"Where is my report?","clock_now":"2026-12-14T18:00:00+05:30"}'
   ```
2. **SOP v2.0 (4h) vs Retired v1.0 (2h) on `BK-2026-9009` (2.5h late):**
   ```powershell
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/assistant/handle -ContentType "application/json" -Body '{"request_id":"demo-v2","trusted_caller_id":"CUST-1003","booking_id":"BK-2026-9009","message":"Checking BK-2026-9009","clock_now":"2026-12-14T18:00:00+05:30"}'
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/assistant/handle -ContentType "application/json" -Body '{"request_id":"demo-v1","trusted_caller_id":"CUST-1003","booking_id":"BK-2026-9009","message":"Checking BK-2026-9009","sop_version_override":"1.0","clock_now":"2026-12-14T18:00:00+05:30"}'
   ```
3. **Post-save CRM timeout & idempotent retry (`BK-2026-9003`):**
   ```powershell
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/assistant/handle -ContentType "application/json" -Body '{"request_id":"demo-retry","trusted_caller_id":"CUST-1001","booking_id":"BK-2026-9003","message":"5 hours late","clock_now":"2026-12-14T18:00:00+05:30","simulate_fault":"CRM_TIMEOUT_AFTER_SAVE"}'
   ```
4. **Inspect created ticket & audit trail:**
   ```powershell
   Invoke-RestMethod -Uri http://127.0.0.1:8000/v1/audit-logs/demo-retry
   ```

## Evaluation Summary & Observed Disagreements

* **Offline `--mock-llm` benchmark** (`docs/eval_results.json`):
  * **Baseline:** `7/22 (31.8%)` — fails on SOP version reporting, SOP v1.0 override, ticket creation, refund flagging, and CRM/LLM fault handoffs.
  * **AI Orchestrator:** `22/22 (100.0%)`, `0` unsupported factual claims, `0` duplicate/inappropriate tickets (`p50: 376.49 ms`, `p95: 537.04 ms`).
* **Key fixes from observed failures:**
  1. `synthetic_sops.md` (no YAML frontmatter) was previously indexed as `status="ACTIVE", version="1.0"`, causing v2.0 cases to fail SOP version checks. Fixed by skipping frontmatter-less docs and purging stale ChromaDB IDs.
  2. `--mock-llm` previously ignored `BK-` extraction (`EVAL-16`) and `LLM_UNAVAILABLE` fault simulation (`EVAL-20`). Fixed in `tests/run_eval.py`.

## What We Would Do Next (Post Time-Box)

* Run `tests/run_eval.py` against live Ollama (`llama3.2:1b` vs `llama3.2:3b`) to tune Hindi/Hinglish JSON extraction prompts and measure real CPU p50/p95 latency.
* Add booking-level deduplication window (`(booking_id, reason)`) on top of `request_id` idempotency if Operations wants repeat customer messages to reuse open tickets.
* Move from SQLite mock CRM to read-only shadow mode against the staging CRM API.
