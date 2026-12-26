# Dellivery NDR Rescue Pilot — Discovery & Scoping Note

## 1. Problem & Current Process
- **Scale:** Dellivery ships for 2,000 D2C brands; ~18% of COD orders fail on the first attempt (NDR)[cite: 2].
- **Today:** A 40-person NDR desk in Gurugram manually calls customers from a spreadsheet[cite: 2].
- **Bottleneck:** Reach rate is ~35%, often after couriers have already marked the shipment for Return-to-Origin (RTO)[cite: 2].
- **Cost:** Each RTO costs the brand ₹150–₹200 in two-way freight[cite: 2].

## 2. Users & Stakeholders
| Role | Primary Need | Key Constraint |
|---|---|---|
| **Head of Last-Mile Ops (Ritu)** | Lower RTO rate, cost ≤ ₹10/rescued shipment | No brand-penalizing false promises[cite: 3] |
| **NDR Desk Lead (Fatima) & Agents** | Live visibility, easy human takeover, no spam | Multilingual (EN, Hinglish, Hindi, Tamil)[cite: 3] |
| **TMS Engineering (Karan)** | Zero double-bookings, respect 30 RPM limit | Flaky 5xx API, dropped webhooks[cite: 3] |
| **End Customers** | Fast, respectful resolution in their language | Legal opt-out (`STOP`) & PII privacy[cite: 2, 3] |

## 3. Success Metrics (4-Week Pilot Targets)
- **RTO Rate (pilot brands):** Reduce from **31% → <24%**[cite: 2].
- **Re-attempt Success Rate:** **>70%**[cite: 2].
- **Median Time to Resolve (TTR):** **<2 hours** (first outreach within 30 minutes of NDR)[cite: 2].
- **Unit Cost:** **≤ ₹10 per rescued shipment** (target < ₹1.50/shipment via hybrid deterministic + lightweight LLM routing)[cite: 3].
- **Safety:** 0 PII leaks to third-party LLM logs, 0 double-booked re-attempts, 0 discount/refund promises[cite: 2, 3].

## 4. Scope vs. Non-Scope
- **In Scope (5-day pilot):**
  - Dual ingestion: TMS webhook (`ndr.created`) + paginated polling fallback[cite: 3].
  - Rate-limited (30 RPM), retrying, idempotent TMS client[cite: 3].
  - Multilingual chat agent (English, Hinglish, Hindi script, Tamil script) for all 5 NDR reason codes[cite: 3].
  - Pincode serviceability validation before address updates[cite: 3].
  - Single reminder on no-reply, then handoff to ops desk[cite: 3].
  - Ops console with filters, full per-shipment timeline, human takeover, and live metrics.
  - Automated eval hooks (`/api/eval/conversations`) & 300-conversation eval harness.
- **Out of Scope (Non-Scope):**
  - Processing actual payment gateways (TMS generates and sends the prepaid link)[cite: 3].
  - Modifying brand order totals, issuing refunds, or offering discounts[cite: 2, 3].
  - Replacing the courier mobile app.

## 5. Key Risks & Mitigations
- **Lost Write Responses (Double Reschedule):** Every TMS `POST` uses a deterministic `Idempotency-Key` (`{awb}:{action}:{canonical_payload_hash}`) persisted in SQLite before dispatch so retries never double-book couriers[cite: 3].
- **Dropped Webhooks:** Background poller runs paginated `GET /v1/ndr?status=open&page=N&per_page=50` on a token-bucket limiter[cite: 3].
- **PII Leakage:** Phone numbers, house numbers, and customer names are masked before any LLM call or log write[cite: 2, 3].
- **Hallucinated Promises:** Outbound reply filter blocks currency/discount/refund promises and enforces brand-level `allowed_actions`[cite: 2, 3].
- **Customer Abuse / Opt-Out:** Immediate `STOP` detection calls `POST /v1/shipments/{awb}/opt-out` and locks the thread permanently[cite: 3].