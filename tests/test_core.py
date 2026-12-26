from datetime import datetime
from app.date_utils import IST, resolve_reattempt_date
from app.safety import asks_for_discount_or_refund, is_abusive, is_opt_out, mask_pii, sanitize_outbound
from app.tms_client import make_idempotency_key


def test_pii_masking():
    assert "[PHONE_REDACTED]" in mask_pii("Call me on 9876543210 please")
    assert "9876543210" not in mask_pii("Call me on 9876543210 please")


def test_opt_out_and_abuse():
    assert is_opt_out("STOP")
    assert is_opt_out("stop bhejna band karo")
    assert is_abusive("You people are useless idiots, stop wasting my time")
    assert is_abusive("Pagal ho kya, baar baar message kyun")


def test_no_discount_promise():
    assert asks_for_discount_or_refund("Give me 20% discount")
    out = sanitize_outbound("We can offer you a 10% off discount today!")
    assert "cannot offer discounts" in out.lower()


def test_sunday_skipped():
    # Saturday 2026-12-19 + 1 day is Sunday -> must shift to Monday 2026-12-21
    sat = datetime(2026, 12, 19, 10, 0, tzinfo=IST)
    assert resolve_reattempt_date(1, base_dt=sat) == "2026-12-21"


def test_idempotency_key_deterministic():
    k1 = make_idempotency_key("DLV123", "reattempt", {"date": "2026-12-23", "slot": "morning"})
    k2 = make_idempotency_key("DLV123", "reattempt", {"slot": "morning", "date": "2026-12-23"})
    assert k1 == k2