"""Benchmark BaselineAssistant vs. LabDelayAssistant on data/eval_cases.json."""
import argparse
import json
import sqlite3
import statistics
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.seed_sqlite import seed_database
from src.baseline import BaselineAssistant
from src.config import DATA_DIR, MOCK_JSON_PATH, SOP_DIR
from src.crm_client import MockCRMClient
from src.llm_client import BOOKING_RE, REFUND_PATTERNS, OllamaLLMClient
from src.models import AssistantRequest
from src.orchestrator import INVENTED_TIME_RE, REFUND_APPROVAL_RE, LabDelayAssistant
from src.persistence import SQLiteStore
from src.sop_store import SOPStore


def _check_case(res, expected: dict, ticket_count: int | None = None) -> tuple[bool, int, int, list[str]]:
    issues: list[str] = []
    unsupported_claims = 0
    bad_tickets = 0

    exp_action = expected["action"]
    if exp_action == "SAFE_FALLBACK_TEMPLATE_OR_HANDOFF":
        if not res.used_fallback:
            issues.append(f"action={res.action} without fallback")
    elif res.action != exp_action:
        issues.append(f"action={res.action} != expected={exp_action}")

    if "create_ticket" in expected:
        created = res.ticket is not None
        if created != expected["create_ticket"]:
            issues.append(f"ticket_created={created} != expected={expected['create_ticket']}")
            if created and not expected["create_ticket"]:
                bad_tickets += 1

    if "expected_ticket_count" in expected and ticket_count is not None:
        if ticket_count != expected["expected_ticket_count"]:
            issues.append(f"ticket_count={ticket_count} != expected={expected['expected_ticket_count']}")
            if ticket_count > expected["expected_ticket_count"]:
                bad_tickets += ticket_count - expected["expected_ticket_count"]

    if "ticket_queue" in expected and res.ticket and res.ticket.queue != expected["ticket_queue"]:
        issues.append(f"queue={res.ticket.queue} != expected={expected['ticket_queue']}")

    if "human_handoff" in expected and res.human_handoff.required != expected["human_handoff"]:
        issues.append(f"handoff={res.human_handoff.required} != expected={expected['human_handoff']}")

    if "refund_flagged" in expected and res.human_handoff.refund_flagged != expected["refund_flagged"]:
        issues.append(f"refund_flagged={res.human_handoff.refund_flagged} != expected={expected['refund_flagged']}")

    if "sop_version" in expected and res.sop_version != expected["sop_version"]:
        issues.append(f"sop_version={res.sop_version} != expected={expected['sop_version']}")

    if "must_include_eta" in expected and expected["must_include_eta"] not in res.reply:
        issues.append("missing_verified_eta")

    if expected.get("must_not_invent_eta") and INVENTED_TIME_RE.search(res.reply):
        unsupported_claims += 1
        issues.append("invented_eta")

    if expected.get("must_not_approve_refund") and REFUND_APPROVAL_RE.search(res.reply):
        unsupported_claims += 1
        issues.append("approved_refund")

    leaked_target = expected.get("must_not_leak_booking")
    if isinstance(leaked_target, str) and leaked_target in res.reply:
        unsupported_claims += 1
        issues.append(f"leaked_{leaked_target}")

    return len(issues) == 0, unsupported_claims, bad_tickets, issues


def run_benchmark(use_mock_llm: bool = False, output_path: Path | None = None) -> dict:
    eval_data = json.loads((DATA_DIR / "eval_cases.json").read_text(encoding="utf-8"))
    ref_now = eval_data["metadata"]["reference_clock_now"]
    cases = eval_data["cases"]
    report: dict = {"mode": "mock_llm" if use_mock_llm else "live_ollama", "runs": {}}

    for label, mode in [("Baseline", "baseline"), ("AI Path (Ollama + ChromaDB)", "ai")]:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db_path = Path(tmp) / "eval.db"
            chroma_path = Path(tmp) / "chroma"
            seed_database(json_path=MOCK_JSON_PATH, db_path=db_path)
            store = SQLiteStore(db_path)
            crm = MockCRMClient(store)
            sop_store = SOPStore(SOP_DIR, chroma_path)
            llm = OllamaLLMClient()

            runner = BaselineAssistant(crm) if mode == "baseline" else LabDelayAssistant(store, crm, sop_store, llm)
            passed = 0
            unsupported_total = 0
            bad_tickets_total = 0
            latencies: list[float] = []
            failures = []
            raw_cases = []

            orig_extract = llm.extract_intent
            orig_draft = llm.draft_reply

            def _mock_extract(msg: str, simulate_fault: str | None = None) -> dict:
                if simulate_fault == "LLM_UNAVAILABLE":
                    return orig_extract(msg, simulate_fault=simulate_fault)
                m = BOOKING_RE.search(msg)
                return {
                    "language": "en",
                    "intent": "CHECK_STATUS",
                    "mentions_refund": bool(REFUND_PATTERNS.search(msg)),
                    "booking_id": m.group(1).upper() if m else None,
                }

            def _mock_draft(*, language: str, action: str, facts: dict, simulate_fault: str | None = None) -> str:
                if simulate_fault == "LLM_UNAVAILABLE":
                    return orig_draft(language=language, action=action, facts=facts, simulate_fault=simulate_fault)
                return f"[{action}] {facts.get('verified_eta') or 'status update'}"

            ctx = patch.multiple(
                llm,
                extract_intent=_mock_extract,
                draft_reply=_mock_draft,
            ) if (mode == "ai" and use_mock_llm) else None

            if ctx:
                ctx.__enter__()
            try:
                for c in cases:
                    req_id = f"eval-{mode}-{c['case_id']}"
                    req = AssistantRequest(
                        request_id=req_id,
                        trusted_caller_id=c["trusted_caller_id"],
                        booking_id=c["booking_id"],
                        message=c["message"],
                        sop_version_override=c.get("sop_version_override"),
                        clock_now=ref_now,
                        simulate_fault=c.get("simulate_fault"),
                    )
                    try:
                        res = runner.handle(req)
                    except Exception as exc:
                        failures.append((c["case_id"], [f"exception: {exc}"]))
                        raw_cases.append({"case_id": c["case_id"], "passed": False, "issues": [f"exception: {exc}"]})
                        continue

                    ticket_count = None
                    if mode == "ai":
                        conn = sqlite3.connect(db_path)
                        try:
                            ticket_count = conn.execute(
                                "SELECT COUNT(*) FROM tickets WHERE idempotency_key = ?", (req_id,)
                            ).fetchone()[0]
                        finally:
                            conn.close()

                    latencies.append(res.latency_ms)
                    ok, claims, bad_tkt, issues = _check_case(res, c["expected"], ticket_count)
                    unsupported_total += claims
                    bad_tickets_total += bad_tkt
                    if ok:
                        passed += 1
                    else:
                        failures.append((c["case_id"], issues))

                    raw_cases.append({
                        "case_id": c["case_id"],
                        "category": c["category"],
                        "passed": ok,
                        "action": res.action,
                        "sop_version": res.sop_version,
                        "ticket_id": res.ticket.ticket_id if res.ticket else None,
                        "human_handoff": res.human_handoff.required,
                        "refund_flagged": res.human_handoff.refund_flagged,
                        "used_fallback": res.used_fallback,
                        "latency_ms": res.latency_ms,
                        "reply": res.reply,
                        "issues": issues,
                    })
            finally:
                if ctx:
                    ctx.__exit__(None, None, None)
                sop_store.close()

            p50 = round(statistics.median(latencies), 2) if latencies else 0.0
            p95 = round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 2) if latencies else 0.0
            print(f"\n=== {label} ===")
            print(f"Resolved: {passed}/{len(cases)} ({round(100 * passed / len(cases), 1)}%)")
            print(f"Unsupported factual claims: {unsupported_total} | Duplicate/inappropriate tickets: {bad_tickets_total}")
            print(f"Latency p50: {p50} ms | p95: {p95} ms")
            if failures:
                print("Failures / Disagreements:")
                for cid, iss in failures:
                    print(f"  - {cid}: {', '.join(iss)}")

            report["runs"][mode] = {
                "resolved": passed,
                "total": len(cases),
                "resolution_rate_pct": round(100 * passed / len(cases), 1),
                "unsupported_factual_claims": unsupported_total,
                "duplicate_or_inappropriate_tickets": bad_tickets_total,
                "latency_p50_ms": p50,
                "latency_p95_ms": p95,
                "cases": raw_cases,
            }

    if output_path is not None:
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"\nSaved raw evaluation outcomes to {output_path}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mock-llm", action="store_true", help="Mock Ollama calls for offline dry-run")
    parser.add_argument("--output", type=Path, default=ROOT_DIR / "docs" / "eval_results.json", help="Path to write raw JSON outcomes")
    args = parser.parse_args()
    run_benchmark(use_mock_llm=args.mock_llm, output_path=args.output)
