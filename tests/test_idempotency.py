"""Tests for durable ticket idempotency, post-save timeout recovery, and fault fallbacks."""
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.seed_sqlite import seed_database
from src.config import MOCK_JSON_PATH, SOP_DIR
from src.crm_client import MockCRMClient
from src.llm_client import OllamaLLMClient
from src.models import AssistantRequest
from src.orchestrator import LabDelayAssistant
from src.persistence import SQLiteStore
from src.sop_store import SOPStore


class TestIdempotencyAndFallbacks(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = Path(self.tmp.name) / "test.db"
        self.chroma_path = Path(self.tmp.name) / "chroma"
        seed_database(json_path=MOCK_JSON_PATH, db_path=self.db_path)
        self.store = SQLiteStore(self.db_path)
        self.crm = MockCRMClient(self.store)
        self.sop_store = SOPStore(SOP_DIR, self.chroma_path)
        self.llm = OllamaLLMClient()
        self.assistant = LabDelayAssistant(self.store, self.crm, self.sop_store, self.llm)

    def tearDown(self) -> None:
        self.sop_store.close()
        self.tmp.cleanup()

    def _mock_llm(self):
        return patch.multiple(
            self.llm,
            extract_intent=lambda msg, simulate_fault=None: {
                "language": "en",
                "intent": "CHECK_STATUS",
                "mentions_refund": False,
                "booking_id": None,
            },
            draft_reply=lambda **kw: f"[{kw['action']}] ticket={kw['facts'].get('ticket_id')}",
        )

    def test_post_save_timeout_recovers_and_persists_across_restart(self) -> None:
        req = AssistantRequest(
            request_id="idem-restart-1",
            trusted_caller_id="CUST-1001",
            booking_id="BK-2026-9003",
            message="BK-2026-9003 is 5 hours late",
            clock_now="2026-12-14T18:00:00+05:30",
            simulate_fault="CRM_TIMEOUT_AFTER_SAVE",
        )
        with self._mock_llm():
            first_res = self.assistant.handle(req)
        self.assertEqual(first_res.action, "CREATE_TICKET_DELAY")
        self.assertIsNotNone(first_res.ticket)

        # Simulate process restart with fresh store/CRM/SOP/orchestrator instances on same DB
        self.sop_store.close()
        new_store = SQLiteStore(self.db_path)
        new_crm = MockCRMClient(new_store)
        new_sop_store = SOPStore(SOP_DIR, self.chroma_path)
        new_llm = OllamaLLMClient()
        new_assistant = LabDelayAssistant(new_store, new_crm, new_sop_store, new_llm)
        try:
            retry_req = req.model_copy(update={"simulate_fault": None})
            with patch.multiple(
                new_llm,
                extract_intent=lambda msg, simulate_fault=None: {
                    "language": "en",
                    "intent": "CHECK_STATUS",
                    "mentions_refund": False,
                    "booking_id": None,
                },
                draft_reply=lambda **kw: f"[{kw['action']}] ticket={kw['facts'].get('ticket_id')}",
            ):
                second_res = new_assistant.handle(retry_req)
        finally:
            new_sop_store.close()

        self.assertIsNotNone(second_res.ticket)
        self.assertEqual(first_res.ticket.ticket_id, second_res.ticket.ticket_id)

        conn = sqlite3.connect(self.db_path)
        try:
            count = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE idempotency_key = 'idem-restart-1'"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(count, 1)

    def test_crm_unavailable_returns_safe_fallback_handoff(self) -> None:
        with self._mock_llm():
            res = self.assistant.handle(
                AssistantRequest(
                    request_id="crm-down-1",
                    trusted_caller_id="CUST-1002",
                    booking_id="BK-2026-9006",
                    message="Where is BK-2026-9006?",
                    clock_now="2026-12-14T18:00:00+05:30",
                    simulate_fault="CRM_UNAVAILABLE",
                )
            )
        self.assertEqual(res.action, "SAFE_FALLBACK_HANDOFF")
        self.assertTrue(res.human_handoff.required)
        self.assertEqual(res.human_handoff.reason, "CRM_UNAVAILABLE")
        self.assertTrue(res.used_fallback)
        self.assertIsNone(res.ticket)

    def test_llm_unavailable_skips_second_llm_call_and_preserves_eta(self) -> None:
        with patch.object(self.llm, "draft_reply", side_effect=AssertionError("Should not call draft_reply after extract_intent fails")):
            res = self.assistant.handle(
                AssistantRequest(
                    request_id="llm-down-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9001",
                    message="BK-2026-9001 report kab aayega?",
                    clock_now="2026-12-14T18:00:00+05:30",
                    simulate_fault="LLM_UNAVAILABLE",
                )
            )
        self.assertEqual(res.action, "REPLY_WITH_ETA")
        self.assertTrue(res.used_fallback)
        self.assertTrue(res.human_handoff.required)
        self.assertIn("2026-12-14T20:00:00+05:30", res.reply)

    def test_grounding_check_rejects_hallucinated_eta_when_none_verified(self) -> None:
        with patch.multiple(
            self.llm,
            extract_intent=lambda msg, simulate_fault=None: {
                "language": "en",
                "intent": "CHECK_STATUS",
                "mentions_refund": False,
                "booking_id": None,
            },
            draft_reply=lambda **kw: "Your report will arrive by 9:30 PM tonight.",
        ):
            res = self.assistant.handle(
                AssistantRequest(
                    request_id="ground-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9002",
                    message="Any update on BK-2026-9002?",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertEqual(res.action, "REPLY_NO_ETA")
        self.assertTrue(res.used_fallback)
        self.assertTrue(res.human_handoff.required)
        self.assertNotIn("9:30", res.reply)


if __name__ == "__main__":
    unittest.main()
