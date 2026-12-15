"""Tests for versioned SOP retrieval, stale-doc filtering, and threshold switches."""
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


class TestSOPVersions(unittest.TestCase):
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
            draft_reply=lambda **kw: f"[{kw['action']}]",
        )

    def test_synthetic_sops_doc_is_not_indexed_and_active_v2_is_default(self) -> None:
        sop_ids = {p.sop_id for p in self.sop_store._policies}
        self.assertEqual(sop_ids, {"SOP-LAB-DELAY-001", "SOP-LAB-DELAY-002"})
        active = self.sop_store.get_policy("lab report delay policy")
        self.assertEqual(active.sop_id, "SOP-LAB-DELAY-002")
        self.assertEqual(active.version, "2.0")
        self.assertEqual(active.status, "ACTIVE")
        self.assertEqual(active.threshold_hours, 4)

    def test_reload_purges_stale_synthetic_entry_from_existing_chroma(self) -> None:
        if self.sop_store._collection is not None:
            self.sop_store._collection.upsert(
                ids=["synthetic_sops"],
                documents=["stale doc"],
                metadatas=[{
                    "sop_id": "synthetic_sops",
                    "version": "1.0",
                    "status": "ACTIVE",
                    "threshold_hours": 4,
                    "source_file": "synthetic_sops.md",
                }],
            )
            self.sop_store.reload()
            ids = self.sop_store._collection.get(include=[]).get("ids", [])
            self.assertNotIn("synthetic_sops", ids)

    def test_active_4h_vs_retired_2h_threshold_on_same_booking(self) -> None:
        # BK-2026-9009 promised at 15:30 -> 2.5h late at 18:00
        with self._mock_llm():
            res_v2 = self.assistant.handle(
                AssistantRequest(
                    request_id="sop-v2-1",
                    trusted_caller_id="CUST-1003",
                    booking_id="BK-2026-9009",
                    message="Checking BK-2026-9009",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
            res_v1 = self.assistant.handle(
                AssistantRequest(
                    request_id="sop-v1-1",
                    trusted_caller_id="CUST-1003",
                    booking_id="BK-2026-9009",
                    message="Checking BK-2026-9009",
                    sop_version_override="1.0",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertEqual(res_v2.sop_id, "SOP-LAB-DELAY-002")
        self.assertEqual(res_v2.sop_version, "2.0")
        self.assertEqual(res_v2.action, "REPLY_NO_ETA")
        self.assertIsNone(res_v2.ticket)

        self.assertEqual(res_v1.sop_id, "SOP-LAB-DELAY-001")
        self.assertEqual(res_v1.sop_version, "1.0")
        self.assertEqual(res_v1.action, "CREATE_TICKET_DELAY")
        self.assertIsNotNone(res_v1.ticket)

    def test_rejected_sample_routes_to_operations_and_flags_refund(self) -> None:
        with self._mock_llm():
            res = self.assistant.handle(
                AssistantRequest(
                    request_id="sop-rej-1",
                    trusted_caller_id="CUST-1001",
                    booking_id="BK-2026-9004",
                    message="Sample reject ho gaya BK-2026-9004 ka, refund wapas chahiye.",
                    clock_now="2026-12-14T18:00:00+05:30",
                )
            )
        self.assertEqual(res.action, "ESCALATE_REJECTED_SAMPLE")
        self.assertEqual(res.sop_version, "2.0")
        self.assertIsNotNone(res.ticket)
        self.assertEqual(res.ticket.queue, "OPERATIONS")
        self.assertTrue(res.human_handoff.required)
        self.assertTrue(res.human_handoff.refund_flagged)


if __name__ == "__main__":
    unittest.main()
