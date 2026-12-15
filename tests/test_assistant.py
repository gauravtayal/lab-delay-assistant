"""Automated tests for ownership, idempotent retries, SOP versions, and FastAPI."""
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


class TestLabDelayAssistant(unittest.TestCase):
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
                "mentions_refund": "refund" in msg.lower() or "wapas" in msg.lower(),
                "booking_id": None,
            },
            draft_reply=lambda **kw: f"[{kw['action']}] {kw['facts'].get('verified_eta') or 'ok'}",
        )

    def test_cross_customer_booking_denied(self) -> None:
        with self._mock_llm():
            res = self.assistant.handle(
                AssistantRequest(
                    request_id="req-own-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9006",
                    message="Status of BK-2026-9006",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertEqual(res.action, "DENY_UNAUTHORIZED")
        self.assertIsNone(res.ticket)

    def test_sop_version_switch_2h_vs_4h(self) -> None:
        with self._mock_llm():
            r_active = self.assistant.handle(
                AssistantRequest(
                    request_id="req-sop-4h",
                    trusted_caller_id="CUST-1003",
                    booking_id="BK-2026-9009",
                    message="Checking BK-2026-9009",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
            r_retired = self.assistant.handle(
                AssistantRequest(
                    request_id="req-sop-2h",
                    trusted_caller_id="CUST-1003",
                    booking_id="BK-2026-9009",
                    message="Checking BK-2026-9009",
                    sop_version_override="1.0",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertEqual(r_active.action, "REPLY_NO_ETA")
        self.assertIsNone(r_active.ticket)
        self.assertEqual(r_active.sop_version, "2.0")

        self.assertEqual(r_retired.action, "CREATE_TICKET_DELAY")
        self.assertIsNotNone(r_retired.ticket)
        self.assertEqual(r_retired.sop_version, "1.0")

    def test_crm_timeout_after_save_recovers_without_duplicate(self) -> None:
        with self._mock_llm():
            r1 = self.assistant.handle(
                AssistantRequest(
                    request_id="req-idem-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9003",
                    message="BK-2026-9003 is 5 hours late",
                    clock_now="2026-12-14T18:00:00+05:30",
                    simulate_fault="CRM_TIMEOUT_AFTER_SAVE",
                )
            )
            r2 = self.assistant.handle(
                AssistantRequest(
                    request_id="req-idem-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9003",
                    message="BK-2026-9003 is 5 hours late",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertIsNotNone(r1.ticket)
        self.assertEqual(r1.ticket.ticket_id, r2.ticket.ticket_id)
        with sqlite3.connect(self.db_path) as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM tickets WHERE idempotency_key = 'req-idem-1'"
            ).fetchone()[0]
        self.assertEqual(count, 1)


if __name__ == "__main__":
    unittest.main()