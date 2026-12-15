"""TODO: Implement models.py."""
"""Pydantic schemas for bookings, SOPs, tickets, handoffs, and API payloads."""
from typing import Literal
from pydantic import BaseModel, Field


class Booking(BaseModel):
    booking_id: str
    customer_id: str
    package_name: str
    sample_status: Literal["PROCESSING", "SAMPLE_REJECTED", "REPORT_READY"]
    promised_time: str
    verified_eta: str | None = None
    rejection_reason: str | None = None
    report_url: str | None = None


class SOPPolicy(BaseModel):
    sop_id: str
    version: str
    status: Literal["ACTIVE", "RETIRED"]
    threshold_hours: int
    source_file: str
    content: str


class Ticket(BaseModel):
    ticket_id: str
    idempotency_key: str
    request_id: str
    booking_id: str
    customer_id: str
    queue: str
    reason: str
    refund_requested: bool = False
    sop_version: str
    status: str = "OPEN"
    created_at: str


class HumanHandoff(BaseModel):
    required: bool = False
    reason: str | None = None
    refund_flagged: bool = False
    verified_facts: dict = Field(default_factory=dict)


class AssistantRequest(BaseModel):
    request_id: str
    trusted_caller_id: str
    message: str
    booking_id: str | None = None
    sop_version_override: str | None = None
    clock_now: str | None = None
    simulate_fault: Literal[
        "CRM_TIMEOUT_AFTER_SAVE", "CRM_UNAVAILABLE", "LLM_UNAVAILABLE"
    ] | None = None


class AssistantResponse(BaseModel):
    request_id: str
    action: str
    reply: str
    sop_id: str | None = None
    sop_version: str | None = None
    ticket: Ticket | None = None
    human_handoff: HumanHandoff = Field(default_factory=HumanHandoff)
    used_fallback: bool = False
    latency_ms: float = 0.0