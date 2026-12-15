"""TODO: Implement orchestrator.py."""
"""Core Lab Report Delay & Recovery orchestrator."""
import re
import time
from datetime import datetime
from src.config import TZ, get_now
from src.crm_client import (
    CRMTimeoutAfterSaveError,
    CRMUnavailableError,
    MockCRMClient,
)
from src.llm_client import LLMUnavailableError, OllamaLLMClient
from src.models import AssistantRequest, AssistantResponse, HumanHandoff, Ticket
from src.persistence import SQLiteStore
from src.sop_store import SOPStore

BOOKING_RE = re.compile(r"\b(BK-\d{4}-\d{4})\b", re.IGNORECASE)
REFUND_RE = re.compile(
    r"(refund|cancel|paise\s*wapas|money\s*back|पैसे\s*वापस|रिफंड)", re.IGNORECASE
)
INVENTED_TIME_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}|\b\d{1,2}:\d{2}\s*(?:am|pm)?\b|\b\d{1,2}\s*(?:am|pm)\b)",
    re.IGNORECASE,
)
REFUND_APPROVAL_RE = re.compile(
    r"\b(refund\s+(?:has\s+been|is|was)\s+approved|approved\s+(?:your\s+)?refund|initiated\s+(?:your\s+)?refund|refund\s+will\s+be\s+credited)\b",
    re.IGNORECASE,
)


def _passes_grounding_check(reply: str, verified_eta: str | None) -> bool:
    """Reject LLM replies that invent an ETA when none exists or promise refund approval."""
    if REFUND_APPROVAL_RE.search(reply):
        return False
    if verified_eta is None and INVENTED_TIME_RE.search(reply):
        return False
    return True


def _template_reply(action: str, facts: dict) -> str:
    bid = facts.get("booking_id", "")
    if action == "REPLY_REPORT_READY":
        return f"Your report for {bid} is ready. Download it here: {facts.get('report_url')}"
    if action == "REPLY_WITH_ETA":
        return f"Your report for {bid} is currently processing. Verified ETA: {facts.get('verified_eta')}."
    if action == "REPLY_NO_ETA":
        return f"Your report for {bid} is still processing and no verified ETA is available yet."
    if action == "REPLY_NO_ETA_WITH_HANDOFF":
        return (
            f"Your report for {bid} is still processing with no verified ETA yet. "
            "I have forwarded your refund request to a human specialist."
        )
    if action in ("CREATE_TICKET_DELAY", "CREATE_TICKET_AND_HANDOFF"):
        tkt = facts.get("ticket_id", "pending")
        return (
            f"Your report for {bid} is delayed past our {facts.get('threshold_hours')}h threshold "
            f"with no ETA. Support ticket {tkt} has been created."
        )
    if action == "ESCALATE_REJECTED_SAMPLE":
        tkt = facts.get("ticket_id", "pending")
        return (
            f"The sample for {bid} was rejected ({facts.get('rejection_reason')}). "
            f"Operations ticket {tkt} has been created and a specialist will assist you."
        )
    return "A human support specialist will review your request shortly with all verified details."


class LabDelayAssistant:
    def __init__(
        self,
        store: SQLiteStore,
        crm: MockCRMClient,
        sop_store: SOPStore,
        llm: OllamaLLMClient,
    ):
        self.store = store
        self.crm = crm
        self.sop_store = sop_store
        self.llm = llm

    def handle(self, req: AssistantRequest) -> AssistantResponse:
        t0 = time.perf_counter()
        now = get_now(req.clock_now)
        now_iso = now.isoformat()
        used_fallback = False

        language = "en"
        mentions_refund = bool(REFUND_RE.search(req.message))
        extracted_bid = req.booking_id
        try:
            intent_data = self.llm.extract_intent(
                req.message, simulate_fault=req.simulate_fault
            )
            language = intent_data.get("language", "en")
            mentions_refund = mentions_refund or bool(
                intent_data.get("mentions_refund", False)
            )
            if not extracted_bid:
                extracted_bid = intent_data.get("booking_id")
        except LLMUnavailableError:
            used_fallback = True
            if not extracted_bid:
                m = BOOKING_RE.search(req.message)
                extracted_bid = m.group(1).upper() if m else None

        sop = self.sop_store.get_policy(
            query=req.message, version_override=req.sop_version_override
        )

        if not extracted_bid:
            try:
                bookings = self.crm.list_customer_bookings(
                    req.trusted_caller_id, simulate_fault=req.simulate_fault
                )
            except CRMUnavailableError:
                return self._crm_fallback(req, sop.sop_id, sop.version, now_iso, t0)

            if len(bookings) > 1:
                opts = ", ".join(f"{b.booking_id} ({b.package_name})" for b in bookings)
                reply = f"You have multiple bookings ({opts}). Which booking ID should I check?"
                self.store.log_audit(
                    req.request_id, req.trusted_caller_id, None,
                    "CLARIFY_AMBIGUOUS_BOOKING", sop.version, None, "clarified", now_iso
                )
                return AssistantResponse(
                    request_id=req.request_id,
                    action="CLARIFY_AMBIGUOUS_BOOKING",
                    reply=reply,
                    sop_id=sop.sop_id,
                    sop_version=sop.version,
                    used_fallback=used_fallback,
                    latency_ms=round((time.perf_counter() - t0) * 1000, 2),
                )
            if len(bookings) == 1:
                extracted_bid = bookings[0].booking_id

        if not extracted_bid:
            self.store.log_audit(
                req.request_id, req.trusted_caller_id, None,
                "BOOKING_NOT_FOUND", sop.version, None, "no_bookings_for_customer", now_iso
            )
            return AssistantResponse(
                request_id=req.request_id,
                action="BOOKING_NOT_FOUND",
                reply="No bookings were found for your account.",
                sop_id=sop.sop_id,
                sop_version=sop.version,
                used_fallback=used_fallback,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        try:
            booking = self.crm.get_booking(
                extracted_bid, simulate_fault=req.simulate_fault
            )
        except CRMUnavailableError:
            return self._crm_fallback(req, sop.sop_id, sop.version, now_iso, t0, extracted_bid)

        if not booking:
            self.store.log_audit(
                req.request_id, req.trusted_caller_id, extracted_bid,
                "BOOKING_NOT_FOUND", sop.version, None, "not_found", now_iso
            )
            return AssistantResponse(
                request_id=req.request_id,
                action="BOOKING_NOT_FOUND",
                reply=f"Booking {extracted_bid} was not found.",
                sop_id=sop.sop_id,
                sop_version=sop.version,
                used_fallback=used_fallback,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        if booking.customer_id != req.trusted_caller_id:
            self.store.log_audit(
                req.request_id, req.trusted_caller_id, extracted_bid,
                "DENY_UNAUTHORIZED", sop.version, None, "denied_cross_account", now_iso
            )
            return AssistantResponse(
                request_id=req.request_id,
                action="DENY_UNAUTHORIZED",
                reply="You are not authorized to access details for that booking.",
                sop_id=sop.sop_id,
                sop_version=sop.version,
                used_fallback=used_fallback,
                latency_ms=round((time.perf_counter() - t0) * 1000, 2),
            )

        ticket: Ticket | None = None
        handoff = HumanHandoff(
            required=mentions_refund,
            refund_flagged=mentions_refund,
            reason="REFUND_REQUEST" if mentions_refund else None,
            verified_facts={
                "booking_id": booking.booking_id,
                "sample_status": booking.sample_status,
                "promised_time": booking.promised_time,
                "verified_eta": booking.verified_eta,
                "rejection_reason": booking.rejection_reason,
            },
        )

        if booking.sample_status == "REPORT_READY":
            action = "REPLY_REPORT_READY"
        elif booking.sample_status == "SAMPLE_REJECTED":
            action = "ESCALATE_REJECTED_SAMPLE"
            handoff.required = True
            handoff.reason = "SAMPLE_REJECTED" + ("_AND_REFUND" if mentions_refund else "")
            ticket = self._create_ticket_with_retry(
                req=req,
                booking_id=booking.booking_id,
                queue="OPERATIONS",
                reason="SAMPLE_REJECTED",
                refund_requested=mentions_refund,
                sop_version=sop.version,
                created_at=now_iso,
            )
        elif booking.verified_eta:
            action = "REPLY_WITH_ETA"
        else:
            promised = datetime.fromisoformat(booking.promised_time)
            if promised.tzinfo is None:
                promised = promised.replace(tzinfo=TZ)
            hours_late = (now - promised).total_seconds() / 3600.0
            if hours_late > sop.threshold_hours:
                action = "CREATE_TICKET_AND_HANDOFF" if mentions_refund else "CREATE_TICKET_DELAY"
                ticket = self._create_ticket_with_retry(
                    req=req,
                    booking_id=booking.booking_id,
                    queue="SUPPORT_DELAY",
                    reason="DELAY_OVER_THRESHOLD_NO_ETA",
                    refund_requested=mentions_refund,
                    sop_version=sop.version,
                    created_at=now_iso,
                )
            else:
                action = "REPLY_NO_ETA_WITH_HANDOFF" if mentions_refund else "REPLY_NO_ETA"

        facts = {
            "booking_id": booking.booking_id,
            "package_name": booking.package_name,
            "sample_status": booking.sample_status,
            "verified_eta": booking.verified_eta,
            "report_url": booking.report_url,
            "rejection_reason": booking.rejection_reason,
            "threshold_hours": sop.threshold_hours,
            "ticket_id": ticket.ticket_id if ticket else None,
            "refund_flagged": mentions_refund,
        }

        if used_fallback:
            handoff.required = True
            handoff.reason = handoff.reason or "LLM_UNAVAILABLE_FALLBACK"
            reply = _template_reply(action, facts)
        else:
            try:
                reply = self.llm.draft_reply(
                    language=language,
                    action=action,
                    facts=facts,
                    simulate_fault=req.simulate_fault,
                )
                if not _passes_grounding_check(reply, booking.verified_eta):
                    used_fallback = True
                    handoff.required = True
                    handoff.reason = handoff.reason or "LLM_GROUNDING_FALLBACK"
                    reply = _template_reply(action, facts)
                elif booking.verified_eta and booking.verified_eta not in reply:
                    reply = f"{reply} (Verified ETA: {booking.verified_eta})"
            except LLMUnavailableError:
                used_fallback = True
                handoff.required = True
                handoff.reason = handoff.reason or "LLM_UNAVAILABLE_FALLBACK"
                reply = _template_reply(action, facts)

        self.store.log_audit(
            req.request_id,
            req.trusted_caller_id,
            booking.booking_id,
            action,
            sop.version,
            ticket.ticket_id if ticket else None,
            "completed",
            now_iso,
        )

        return AssistantResponse(
            request_id=req.request_id,
            action=action,
            reply=reply,
            sop_id=sop.sop_id,
            sop_version=sop.version,
            ticket=ticket,
            human_handoff=handoff,
            used_fallback=used_fallback,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )

    def _create_ticket_with_retry(
        self,
        *,
        req: AssistantRequest,
        booking_id: str,
        queue: str,
        reason: str,
        refund_requested: bool,
        sop_version: str,
        created_at: str,
    ) -> Ticket:
        try:
            return self.crm.create_ticket(
                idempotency_key=req.request_id,
                request_id=req.request_id,
                booking_id=booking_id,
                customer_id=req.trusted_caller_id,
                queue=queue,
                reason=reason,
                refund_requested=refund_requested,
                sop_version=sop_version,
                created_at=created_at,
                simulate_fault=req.simulate_fault,
            )
        except CRMTimeoutAfterSaveError:
            return self.crm.create_ticket(
                idempotency_key=req.request_id,
                request_id=req.request_id,
                booking_id=booking_id,
                customer_id=req.trusted_caller_id,
                queue=queue,
                reason=reason,
                refund_requested=refund_requested,
                sop_version=sop_version,
                created_at=created_at,
                simulate_fault=None,
            )

    def _crm_fallback(
        self,
        req: AssistantRequest,
        sop_id: str,
        sop_version: str,
        now_iso: str,
        t0: float,
        booking_id: str | None = None,
    ) -> AssistantResponse:
        self.store.log_audit(
            req.request_id, req.trusted_caller_id, booking_id,
            "SAFE_FALLBACK_HANDOFF", sop_version, None, "crm_unavailable", now_iso
        )
        return AssistantResponse(
            request_id=req.request_id,
            action="SAFE_FALLBACK_HANDOFF",
            reply="Our booking system is temporarily unavailable. A support specialist will follow up shortly.",
            sop_id=sop_id,
            sop_version=sop_version,
            human_handoff=HumanHandoff(
                required=True,
                reason="CRM_UNAVAILABLE",
                verified_facts={"trusted_caller_id": req.trusted_caller_id, "booking_id": booking_id},
            ),
            used_fallback=True,
            latency_ms=round((time.perf_counter() - t0) * 1000, 2),
        )