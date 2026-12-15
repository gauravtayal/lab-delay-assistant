"""TODO: Implement persistence.py."""
"""SQLite persistence for CRM reads, idempotent tickets, and audit logs."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from src.models import Booking, Ticket


class SQLiteStore:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get_booking(self, booking_id: str) -> Booking | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM bookings WHERE booking_id = ?", (booking_id,)
            ).fetchone()
        return Booking(**dict(row)) if row else None

    def list_customer_bookings(self, customer_id: str) -> list[Booking]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM bookings WHERE customer_id = ? ORDER BY booking_id",
                (customer_id,),
            ).fetchall()
        return [Booking(**dict(r)) for r in rows]

    def get_ticket_by_idempotency_key(self, key: str) -> Ticket | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE idempotency_key = ?", (key,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["refund_requested"] = bool(d["refund_requested"])
        return Ticket(**d)

    def get_ticket_by_id(self, ticket_id: str) -> Ticket | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM tickets WHERE ticket_id = ?", (ticket_id,)
            ).fetchone()
        if not row:
            return None
        d = dict(row)
        d["refund_requested"] = bool(d["refund_requested"])
        return Ticket(**d)

    def save_ticket_idempotent(self, ticket: Ticket) -> Ticket:
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM tickets WHERE idempotency_key = ?",
                (ticket.idempotency_key,),
            ).fetchone()
            if existing:
                d = dict(existing)
                d["refund_requested"] = bool(d["refund_requested"])
                return Ticket(**d)

            conn.execute(
                """
                INSERT INTO tickets
                    (ticket_id, idempotency_key, request_id, booking_id,
                     customer_id, queue, reason, refund_requested,
                     sop_version, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket.ticket_id,
                    ticket.idempotency_key,
                    ticket.request_id,
                    ticket.booking_id,
                    ticket.customer_id,
                    ticket.queue,
                    ticket.reason,
                    int(ticket.refund_requested),
                    ticket.sop_version,
                    ticket.status,
                    ticket.created_at,
                ),
            )
            conn.commit()
        return ticket

    def log_audit(
        self,
        request_id: str,
        customer_id: str | None,
        booking_id: str | None,
        decision: str,
        sop_version: str | None,
        ticket_id: str | None,
        outcome: str,
        created_at: str,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_logs
                    (request_id, customer_id, booking_id, decision,
                     sop_version, ticket_id, outcome, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    customer_id,
                    booking_id,
                    decision,
                    sop_version,
                    ticket_id,
                    outcome,
                    created_at,
                ),
            )
            conn.commit()

    def get_audit_logs(self, request_id: str) -> list[dict]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_logs WHERE request_id = ? ORDER BY id",
                (request_id,),
            ).fetchall()
        return [dict(r) for r in rows]