import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from app.agent import opening_message, process_customer_message
from app.config import (
    AVG_LLM_COST_PER_CONV_INR,
    ENABLE_EVAL_HOOKS,
    TMS_API_KEY,
    TMS_INFRA_COST_PER_CONV_INR,
    WHATSAPP_SESSION_COST_INR,
)
from app.db import (
    add_message,
    create_conversation,
    get_conversation,
    get_messages,
    get_timeline,
    init_db,
    list_conversations,
    log_timeline,
    update_conversation,
)
from app.safety import mask_pii
from app.tms_client import TMSClient


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(title="Dellivery NDR Rescue Agent", version="1.0.0", lifespan=lifespan)

STATIC_DIR = Path(__file__).resolve().parent / "static"


class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: Optional[str] = None


class EvalMessageRequest(BaseModel):
    text: str


class OpsReplyRequest(BaseModel):
    text: str


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok", "eval_hooks": ENABLE_EVAL_HOOKS}


# ------------------------------------------------------------------
# Automated Evaluation Hooks (exact contract)
# ------------------------------------------------------------------
@app.post("/api/eval/conversations")
async def eval_start_conversation(req: EvalStartRequest):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=403, detail="Eval hooks disabled")

    api_key = req.tms_api_key or TMS_API_KEY
    tms = TMSClient(api_key=api_key)
    ndr = await tms.get_ndr_by_awb(req.awb)
    if not ndr:
        ndr = {"awb": req.awb, "brand": "Dellivery", "reason_code": "CUSTOMER_NOT_REACHABLE", "customer": {}}

    lang = (ndr.get("customer") or {}).get("preferred_language") or "en"
    conv_id = str(uuid.uuid4())
    create_conversation(
        {
            "id": conv_id,
            "awb": req.awb,
            "ndr_id": ndr.get("ndr_id"),
            "brand": ndr.get("brand", "Dellivery"),
            "reason_code": ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
            "courier_remark": ndr.get("courier_remark", ""),
            "language": lang,
            "status": "open",
            "state": {"city": (ndr.get("address") or {}).get("city", "")},
            "tms_api_key": api_key,
        }
    )
    log_timeline(req.awb, "ndr.opened", {"reason_code": ndr.get("reason_code"), "brand": ndr.get("brand")}, conv_id)
    greeting = opening_message(ndr, lang)
    add_message(conv_id, "agent", greeting, mask_pii(greeting))
    log_timeline(req.awb, "agent.greeting", {"text": mask_pii(greeting)}, conv_id)

    return {"conversation_id": conv_id, "messages": [{"text": greeting}]}


@app.post("/api/eval/conversations/{conv_id}/messages")
async def eval_send_message(conv_id: str, req: EvalMessageRequest):
    if not ENABLE_EVAL_HOOKS:
        raise HTTPException(status_code=403, detail="Eval hooks disabled")
    if not get_conversation(conv_id):
        raise HTTPException(status_code=404, detail="Conversation not found")

    replies = await process_customer_message(conv_id, req.text)
    return {"messages": [{"text": r} for r in replies]}


# ------------------------------------------------------------------
# TMS Webhook Receiver
# ------------------------------------------------------------------
@app.post("/webhooks/tms")
async def tms_webhook(payload: dict):
    awb = payload.get("awb")
    if not awb:
        return {"ignored": True}
    log_timeline(awb, "webhook.received", payload)
    return {"status": "accepted", "awb": awb}


# ------------------------------------------------------------------
# M5: Ops Console APIs
# ------------------------------------------------------------------
@app.get("/api/ops/conversations")
async def ops_list_conversations(
    status: Optional[str] = Query(None),
    brand: Optional[str] = Query(None),
    reason_code: Optional[str] = Query(None),
):
    return {"conversations": list_conversations(status=status, brand=brand, reason_code=reason_code)}


@app.get("/api/ops/conversations/{conv_id}")
async def ops_get_conversation(conv_id: str):
    conv = get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    return {
        "conversation": conv,
        "messages": get_messages(conv_id),
        "timeline": get_timeline(conv["awb"]),
    }


@app.post("/api/ops/conversations/{conv_id}/takeover")
async def ops_toggle_takeover(conv_id: str, active: bool = True):
    conv = get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    update_conversation(conv_id, human_takeover=active)
    log_timeline(conv["awb"], "ops.takeover", {"active": active}, conv_id)
    return {"ok": True, "human_takeover": active}


@app.post("/api/ops/conversations/{conv_id}/reply")
async def ops_human_reply(conv_id: str, req: OpsReplyRequest):
    conv = get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    add_message(conv_id, "ops", req.text, mask_pii(req.text))
    log_timeline(conv["awb"], "ops.reply", {"text": mask_pii(req.text)}, conv_id)
    return {"ok": True}


@app.get("/api/ops/metrics")
async def ops_metrics():
    convs = list_conversations()
    total = len(convs)
    resolved = sum(1 for c in convs if c["status"] == "resolved")
    rescued = sum(1 for c in convs if c["outcome"] in ("reattempt", "address_update", "prepaid"))
    total_cost = round(total * (WHATSAPP_SESSION_COST_INR + AVG_LLM_COST_PER_CONV_INR + TMS_INFRA_COST_PER_CONV_INR), 2)
    cost_per_rescued = round(total_cost / rescued, 2) if rescued else 0.0
    freight_saved = rescued * 175
    roi = round(((freight_saved - total_cost) / total_cost), 1) if total_cost else 0.0
    return {
        "contacted": total,
        "resolved": resolved,
        "rescued": rescued,
        "rescued_pct": round((rescued / total) * 100, 1) if total else 0.0,
        "estimated_total_cost_inr": total_cost,
        "cost_per_rescued_inr": cost_per_rescued,
        "freight_saved_inr": freight_saved,
        "net_roi_multiple": roi,
        "cost_breakdown": {
            "whatsapp_session_inr": WHATSAPP_SESSION_COST_INR,
            "hybrid_llm_inr": AVG_LLM_COST_PER_CONV_INR,
            "tms_infra_inr": TMS_INFRA_COST_PER_CONV_INR,
        },
    }

class OpsCorrectionRequest(BaseModel):
    date: str
    slot: str
    reason: str = "Ops manual correction"


@app.post("/api/ops/conversations/{conv_id}/correct-reschedule")
async def ops_correct_reschedule(conv_id: str, req: OpsCorrectionRequest):
    conv = get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    awb = conv["awb"]
    tms = TMSClient(api_key=conv.get("tms_api_key") or None)
    res = await tms.schedule_reattempt(awb, req.date, req.slot, note=f"Ops override: {req.reason}")
    log_timeline(awb, "ops.correction", {"new_date": req.date, "new_slot": req.slot, "reason": req.reason}, conv_id)
    update_conversation(conv_id, status="resolved", outcome="reattempt")
    return {"ok": True, "tms_response": res}

@app.post("/api/ops/conversations/{conv_id}/voice-fallback")
async def ops_voice_fallback(conv_id: str):
    conv = get_conversation(conv_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Not found")
    lang = conv.get("language", "en")
    awb = conv["awb"]
    brand = conv.get("brand", "Dellivery")
    scripts = {
        "en": f"Hello, this is Dellivery calling about your {brand} order {awb}. Press 1 to reschedule for tomorrow, or 2 to speak with an agent.",
        "hinglish": f"Namaste, main Dellivery se bol raha hoon aapke {brand} order {awb} ke baare mein. Kal delivery ke liye 1 dabayein, ya agent ke liye 2 dabayein.",
        "hi": f"नमस्ते, मैं Dellivery से आपके {brand} ऑर्डर {awb} के बारे में बोल रहा हूँ। कल डिलीवरी के लिए 1 दबाएं, या एजेंट से बात करने के लिए 2 दबाएं।",
        "ta": f"வணக்கம், உங்கள் {brand} ஆர்டர் {awb} குறித்து Dellivery பேசுகிறது. நாளை டெலிவரிக்கு 1 ஐ அழுத்தவும்.",
    }
    script = scripts.get(lang, scripts["en"])
    add_message(conv_id, "agent", f"[VOICE CALL SCRIPT] {script}", mask_pii(script))
    log_timeline(awb, "voice.fallback_triggered", {"language": lang, "script": mask_pii(script)}, conv_id)
    return {"ok": True, "language": lang, "script": script}