import json
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net").rstrip("/")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")
ENABLE_EVAL_HOOKS = os.getenv("ENABLE_EVAL_HOOKS", "true").lower() == "true"
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "120"))
ENABLE_BACKGROUND_POLLER = os.getenv("ENABLE_BACKGROUND_POLLER", "false").lower() == "true"
DB_PATH = os.getenv("DB_PATH", "dellivery_ndr.db")

# Estimated unit costs in INR for G1 cost-per-rescued-shipment tracking
WHATSAPP_SESSION_COST_INR = 0.80
AVG_LLM_COST_PER_CONV_INR = 0.12
TMS_INFRA_COST_PER_CONV_INR = 0.03

BRAND_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "brands.json"


def get_brand_config(brand_name: str) -> dict:
    try:
        data = json.loads(BRAND_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    return data.get(brand_name, data.get("default", {
        "tone": "polite, concise, helpful",
        "allowed_actions": ["reattempt", "address_update", "prepaid", "rto", "opt_out"],
        "languages": ["en", "hinglish", "hi", "ta"],
        "allow_discounts": False,
    }))