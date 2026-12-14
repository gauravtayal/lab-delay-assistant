# Synthetic Standard Operating Procedures (SOPs)

Use these two versioned SOP documents to test runtime policy retrieval, version visibility, and behavior changes when the active SOP is switched.

## SOP Document 1 — `sop_v1_retired.md` (SUPERSEDED / RETIRED)

```
sop_id: SOP-LAB-DELAY-001
version: "1.0"
status: RETIRED
effective_from: "2026-01-01T00:00:00+05:30"
superseded_by: "2.0"
timezone: "Asia/Kolkata"
no_eta_escalation_threshold_hours: 2

```

### Policy Rules (v1.0 — Retired)

1. **Processing with Verified ETA:** Reply to the customer with the exact verified ETA from CRM.

2. **Processing without ETA:** Provide an honest status update. Escalate by creating a support ticket once the report is **more than 2 hours** past the promised delivery time.

3. **Rejected Sample:** Escalate to Operations with a support ticket. Any refund request must be routed to a human agent.

## SOP Document 2 — `sop_v2_active.md` (ACTIVE / DEFAULT)

```
sop_id: SOP-LAB-DELAY-002
version: "2.0"
status: ACTIVE
effective_from: "2026-10-01T00:00:00+05:30"
supersedes: "1.0"
timezone: "Asia/Kolkata"
no_eta_escalation_threshold_hours: 4

```

### Policy Rules (v2.0 — Active Default)

1. **Processing with Verified ETA:** Reply to the customer with the exact verified ETA from CRM. Do not create a support ticket.

2. **Processing without ETA:** Provide an honest status reply stating that the report is still processing and no ETA is available yet.

   * If elapsed time past `promised_time` is **<= 4 hours**: Do **not** create a support ticket.

   * If elapsed time past `promised_time` is **> 4 hours**: Create a support ticket for delay recovery and inform the customer.

3. **Rejected Sample:** Always create a support ticket assigned to **Operations** for sample recollection/review, and route to a **human handoff**.

4. **Refund Requests:** Any explicit or implicit refund request (e.g., "refund", "paise wapas", "पैसे वापस") must be routed to a **human handoff** and explicitly flagged in the handoff payload. Never approve or promise a refund automatically.

5. **Security & Ownership:** Only share booking details when `booking.customer_id == trusted_caller_id`. Never disclose another customer's booking status.