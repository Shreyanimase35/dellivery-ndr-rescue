```markdown
# Architecture — Dellivery NDR Rescue

## System Diagram

```text
  Customer / Eval Harness
            │
            ▼
  ┌───────────────────────────┐
  │   FastAPI (app/main.py)   │◄─── Ops Console (app/static/index.html)
  │  /api/eval/*  /api/ops/*  │     • ROI & Cost Counter
  └─────────────┬─────────────┘     • Audit View (PII Masked + Idem Keys)
                │                   • Override Slot & Voice Fallback
                ▼
  ┌───────────────────────────┐
  │  Agent & Guardrails       │
  │  • app/agent.py           │  (Deterministic-first routing + multilingual replies)
  │  • app/safety.py          │  (PII masking, STOP opt-out, no-discount guardrail)
  │  • app/date_utils.py      │  (IST window: today..+3 days, skips Sunday)
  └───────┬───────────┬───────┘
          │           │
          ▼           ▼
   ┌────────────┐  ┌──────────────────────────┐
   │  SQLite    │  │  TMSClient               │
   │  (db.py)   │  │  (app/tms_client.py)     │
   │            │  │  • 30 RPM rate limiter   │
   │• convs     │  │  • 429 Retry-After       │
   │• messages  │  │  • 5xx backoff retries   │
   │• timeline  │  │  • Idempotency-Key hdr   │
   └────────────┘  │  • Mock fallback (no key)│
                   └────────────┬─────────────┘
                                │
                                ▼
                  Dellivery TMS API (CloudFront)