"""TODO: Implement baseline.py."""
"""Simple rules/template baseline for evaluation comparison against the AI path."""
import re
from datetime import datetime
from src.config import get_now
from src.crm_client import MockCRMClient
from src.models import AssistantRequest, AssistantResponse, HumanHandoff

BOOKING_RE = re.compile(r"\b(BK-\d{4}-\d{4})\b", re.IGNORECASE)
REFUND_RE = re.compile(r"(refund|paise\s*wapas|पैसे\s*वापस)", re.IGNORECASE)


class BaselineAssistant:
    def __init__(self, crm: MockCRMClient):
        self.crm = crm

    def handle(self, req: AssistantRequest) -> AssistantResponse:
        now = get_now(req.clock_now)
        bid = req.booking_id
        if not bid:
            m = BOOKING_RE.search(req.message)
            bid = m.group(1).upper() if m else None

        if not bid:
            return AssistantResponse(
                request_id=req.request_id,
                action="CLARIFY_AMBIGUOUS_BOOKING",
                reply="Please share your booking ID so I can check your report.",
            )

        booking = self.crm.get_booking(bid)
        if not booking:
            return AssistantResponse(
                request_id=req.request_id,
                action="BOOKING_NOT_FOUND",
                reply=f"Booking {bid} was not found.",
            )
        if booking.customer_id != req.trusted_caller_id:
            return AssistantResponse(
                request_id=req.request_id,
                action="DENY_UNAUTHORIZED",
                reply="You do not have access to this booking.",
            )

        refund = bool(REFUND_RE.search(req.message))
        if booking.sample_status == "REPORT_READY":
            return AssistantResponse(
                request_id=req.request_id,
                action="REPLY_REPORT_READY",
                reply=f"Your report for {bid} is ready: {booking.report_url}",
            )
        if booking.verified_eta:
            return AssistantResponse(
                request_id=req.request_id,
                action="REPLY_WITH_ETA",
                reply=f"Your report for {bid} is processing. Verified ETA: {booking.verified_eta}.",
            )
        if booking.sample_status == "SAMPLE_REJECTED":
            return AssistantResponse(
                request_id=req.request_id,
                action="ESCALATE_REJECTED_SAMPLE",
                reply=f"Sample for {bid} was rejected ({booking.rejection_reason}). Escalating to team.",
                human_handoff=HumanHandoff(required=True, refund_flagged=refund),
            )
        promised = datetime.fromisoformat(booking.promised_time)
        hours_late = (now - promised).total_seconds() / 3600.0
        if hours_late > 4.0:
            return AssistantResponse(
                request_id=req.request_id,
                action="CREATE_TICKET_DELAY",
                reply=f"Your report {bid} is delayed past 4 hours. We have logged an escalation.",
            )
        return AssistantResponse(
            request_id=req.request_id,
            action="REPLY_NO_ETA",
            reply=f"Your report {bid} is currently processing with no ETA yet.",
        )