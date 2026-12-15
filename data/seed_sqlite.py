"""Initialize and seed the local SQLite database from mock_crm_data.json."""

import json
import sqlite3
from pathlib import Path

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    phone TEXT NOT NULL,
    email TEXT NOT NULL,
    preferred_language TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bookings (
    booking_id TEXT PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    package_name TEXT NOT NULL,
    sample_status TEXT NOT NULL,
    promised_time TEXT NOT NULL,
    verified_eta TEXT,
    rejection_reason TEXT,
    report_url TEXT
);

CREATE TABLE IF NOT EXISTS tickets (
    ticket_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL,
    booking_id TEXT NOT NULL REFERENCES bookings(booking_id),
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    queue TEXT NOT NULL,
    reason TEXT NOT NULL,
    refund_requested INTEGER NOT NULL DEFAULT 0,
    sop_version TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    customer_id TEXT,
    booking_id TEXT,
    decision TEXT NOT NULL,
    sop_version TEXT,
    ticket_id TEXT,
    outcome TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def seed_database(
    json_path: Path = Path("mock_crm_data.json"),
    db_path: Path = Path("assistant.db"),
) -> None:
    data = json.loads(json_path.read_text(encoding="utf-8"))

    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.executescript(SCHEMA_SQL)

            for cust in data.get("customers", []):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO customers
                        (customer_id, name, phone, email, preferred_language)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        cust["customer_id"],
                        cust["name"],
                        cust["phone"],
                        cust["email"],
                        cust["preferred_language"],
                    ),
                )

            for b in data.get("bookings", []):
                conn.execute(
                    """
                    INSERT OR REPLACE INTO bookings
                        (booking_id, customer_id, package_name, sample_status,
                         promised_time, verified_eta, rejection_reason, report_url)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        b["booking_id"],
                        b["customer_id"],
                        b["package_name"],
                        b["sample_status"],
                        b["promised_time"],
                        b.get("verified_eta"),
                        b.get("rejection_reason"),
                        b.get("report_url"),
                    ),
                )

            for t in data.get("seeded_tickets", []):
                conn.execute(
                    """
                    INSERT OR IGNORE INTO tickets
                        (ticket_id, idempotency_key, request_id, booking_id,
                         customer_id, queue, reason, refund_requested,
                         sop_version, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t["ticket_id"],
                        t["idempotency_key"],
                        t.get("request_id", t["idempotency_key"]),
                        t["booking_id"],
                        t["customer_id"],
                        t["queue"],
                        t["reason"],
                        int(bool(t.get("refund_requested", False))),
                        t["sop_version"],
                        t.get("status", "OPEN"),
                        t["created_at"],
                    ),
                )
    finally:
        conn.close()


if __name__ == "__main__":
    seed_database()
    print("SQLite database initialized and seeded at assistant.db")