# AI Assistance Note

## 1. Where Coding Assistants Were Used

* **Scaffolding & boilerplate:** Drafting Pydantic schemas (`src/models.py`), SQLite schema/seeding (`data/seed_sqlite.py`), FastAPI endpoints (`src/app.py`), and baseline rules (`src/baseline.py`).
* **Test & evaluation harness:** Generating unit tests across ownership, idempotency, SOP versioning, and the 22-case evaluation runner (`tests/run_eval.py`).
* **Documentation:** Structuring the architecture note and reproducible setup/demo commands.

---

## 2. Independent Verification Performed

* **Automated unit tests (`unittest`):** Ran all 17 tests across `tests/test_assistant.py`, `tests/test_ownership.py`, `tests/test_idempotency.py`, and `tests/test_sop_versions.py` covering cross-account access denial, ambiguous booking clarification, prompt injection, `CRM_TIMEOUT_AFTER_SAVE` retry recovery across simulated restarts, `CRM_UNAVAILABLE` / `LLM_UNAVAILABLE` fallbacks, and SOP v1.0 (2h) vs v2.0 (4h) switching.
* **Evaluation suite (`tests/run_eval.py`):** Executed all 22 labeled cases in `data/eval_cases.json` (English, Hindi, Hinglish) comparing `BaselineAssistant` against `LabDelayAssistant` and saving raw outcomes to `docs/eval_results.json`.
* **FastAPI end-to-end smoke check:** Verified `/health`, `/v1/assistant/handle`, `/v1/tickets/{ticket_id}`, and `/v1/audit-logs/{request_id}` via `TestClient(app)` against persisted SQLite and ChromaDB.

---

## 3. Suggestions Changed or Rejected

1. **SOPStore indexing non-SOP markdown (`synthetic_sops.md`):**
   * *Initial behavior:* `SOPStore.reload()` globbed all `*.md` files in `data/sops/` and defaulted missing YAML frontmatter to `version="1.0"`, `status="ACTIVE"`. This caused `synthetic_sops.md` to hijack ChromaDB retrieval and return `sop_version="1.0"` instead of `2.0`.
   * *Fix:* Updated `_parse_sop_file()` to skip files without YAML frontmatter/`sop_id` and updated `reload()` to purge stale IDs from existing ChromaDB collections.
2. **Double 15-second timeout on `LLMUnavailableError`:**
   * *Initial behavior:* When `extract_intent()` failed with `LLMUnavailableError`, `orchestrator.py` still called `draft_reply()`, incurring a second 15s timeout (~35s total latency).
   * *Fix:* Skipped `draft_reply()` when `used_fallback` is already `True`, cutting fallback latency to a single failure/template response.
3. **Missing output grounding check:**
   * *Initial behavior:* Relying solely on the LLM prompt not to invent ETAs or approve refunds.
   * *Fix:* Added `_passes_grounding_check()` in `src/orchestrator.py` to reject replies containing clock times/timestamps when `verified_eta is None` or refund-approval phrases, falling back safely to deterministic templates + human handoff.
4. **ChromaDB teardown & `SharedSystemClient` restart bug on Windows:**
   * *Rejected/Changed:* Calling `system.stop()` during `SOPStore.close()` broke subsequent `PersistentClient` initialization in the same process (`RustBindingsAPI` `bindings` error) during restart tests. Changed `close()` to release references and used `ignore_cleanup_errors=True` in test temp directories, while fixing SQLite `with sqlite3.connect(...)` blocks to explicitly `close()` connections.
