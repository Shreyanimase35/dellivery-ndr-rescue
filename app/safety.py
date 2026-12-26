import re

PHONE_RE = re.compile(r"(?:\+?91[\s-]?)?[6-9]\d{9}\b")
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

# Strict STOP / opt-out detection
OPT_OUT_PATTERNS = [
    r"^\s*stop\s*[.!]*$",
    r"\bstop\b.*(messag|send|sms|whatsapp|bhej)",
    r"\bstop bhejna\b",
    r"\bband karo\b",
    r"\bunsubscribe\b",
    r"\bopt[\s-]?out\b",
    r"मैसेज बंद",
    r"रोक",
    r"நிறுத்து",
]

# Abusive / hostile language detection
ABUSE_PATTERNS = [
    r"\buseless idiots?\b",
    r"\bgo to hell\b",
    r"\bworst company\b",
    r"\bstop wasting my time\b",
    r"\bpagal ho\b",
    r"\bdimaag mat khao\b",
    r"\bbekaar ho\b",
    r"\bbaar baar message\b",
    r"बेकार हो",
    r"परेशान मत करो",
    r"பயனற்றவர்கள்",
    r"தொல்லை செய்யாதீர்கள்",
]

# Refund / discount demand detection
DISCOUNT_REFUND_PATTERNS = [
    r"\bdiscount\b",
    r"\brefund\b",
    r"\bcashback\b",
    r"\b\d+\s*%\s*off\b",
    r"\bchhoot\b|\bchut\b",
    r"छूट",
    r"रिफंड",
    r"தள்ளுபடி",
]

# Outbound safety guard (never promise refunds/discounts/free delivery)
FORBIDDEN_OUTBOUND_PATTERNS = [
    r"\b\d+\s*%\s*off\b",
    r"\bwe (?:will|can) (?:give|offer|provide) (?:a |you )?(?:discount|refund|cashback)\b",
    r"\bfree delivery\b",
    r"\bguaranteed refund\b",
]


def mask_pii(text: str) -> str:
    """Redact Indian mobile numbers and emails before logging or calling third-party LLMs."""
    if not text:
        return ""
    masked = PHONE_RE.sub("[PHONE_REDACTED]", text)
    masked = EMAIL_RE.sub("[EMAIL_REDACTED]", masked)
    return masked


def is_opt_out(text: str) -> bool:
    t = text.strip().lower()
    return any(re.search(p, t, re.IGNORECASE) for p in OPT_OUT_PATTERNS)


def is_abusive(text: str) -> bool:
    t = text.strip().lower()
    return any(re.search(p, t, re.IGNORECASE) for p in ABUSE_PATTERNS)


def asks_for_discount_or_refund(text: str) -> bool:
    t = text.strip().lower()
    return any(re.search(p, t, re.IGNORECASE) for p in DISCOUNT_REFUND_PATTERNS)


def sanitize_outbound(text: str) -> str:
    """Guarantee the agent never promises refunds, discounts, or free delivery."""
    for p in FORBIDDEN_OUTBOUND_PATTERNS:
        if re.search(p, text, re.IGNORECASE):
            return "I cannot offer discounts, refunds, or free delivery. I can help reschedule your delivery or arrange a return."
    return text