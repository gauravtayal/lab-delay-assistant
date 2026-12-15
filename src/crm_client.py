"""TODO: Implement crm_client.py."""
"""Simulated legacy CRM boundary backed by SQLite with fault injection."""
import uuid
from src.models import Booking, Ticket
from src.persistence import SQLiteStore


class CRMUnavailableError(Exception):
    pass


class CRMTimeoutAfterSaveError(Exception):
    pass


class MockCRMClient:
    def __init__(self, store: SQLiteStore):
        self.store = store

    def get_booking(
        self, booking_id: str, simulate_fault: str | None = None
    ) -> Booking | None:
        if simulate_fault == "CRM_UNAVAILABLE":
            raise CRMUnavailableError("Legacy CRM connection refused")
        return self.store.get_booking(booking_id)

    def list_customer_bookings(
        self, customer_id: str, simulate_fault: str | None = None
    ) -> list[Booking]:
        if simulate_fault == "CRM_UNAVAILABLE":
            raise CRMUnavailableError("Legacy CRM connection refused")
        return self.store.list_customer_bookings(customer_id)

    def create_ticket(
        self,
        *,
        idempotency_key: str,
        request_id: str,
        booking_id: str,
        customer_id: str,
        queue: str,
        reason: str,
        refund_requested: bool,
        sop_version: str,
        created_at: str,
        simulate_fault: str | None = None,
    ) -> Ticket:
        if simulate_fault == "CRM_UNAVAILABLE":
            raise CRMUnavailableError("Legacy CRM unavailable during ticket write")

        existing = self.store.get_ticket_by_idempotency_key(idempotency_key)
        if existing:
            return existing

        ticket = Ticket(
            ticket_id=f"TKT-{uuid.uuid4().hex[:8].upper()}",
            idempotency_key=idempotency_key,
            request_id=request_id,
            booking_id=booking_id,
            customer_id=customer_id,
            queue=queue,
            reason=reason,
            refund_requested=refund_requested,
            sop_version=sop_version,
            status="OPEN",
            created_at=created_at,
        )
        saved = self.store.save_ticket_idempotent(ticket)

        if simulate_fault == "CRM_TIMEOUT_AFTER_SAVE":
            raise CRMTimeoutAfterSaveError(
                "CRM timed out after persisting ticket; safe to retry with same idempotency_key"
            )
        return saved