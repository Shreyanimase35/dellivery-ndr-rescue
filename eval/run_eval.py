import asyncio
import json
from pathlib import Path
from app.agent import process_customer_message
from app.config import AVG_LLM_COST_PER_CONV_INR, TMS_INFRA_COST_PER_CONV_INR, WHATSAPP_SESSION_COST_INR
from app.db import create_conversation, get_conversation, init_db


async def run_eval(sample_path: str = "sample_conversations.jsonl") -> None:
    init_db()
    lines = Path(sample_path).read_text(encoding="utf-8").splitlines()
    passed = 0
    total = 0

    for line in lines:
        if not line.strip():
            continue
        item = json.loads(line)
        cid = f"EVAL-{item['conversation_id']}"
        total += 1
        gold_action = item["gold"]["action"]

        create_conversation({
            "id": cid,
            "awb": f"AWB-{item['conversation_id']}",
            "brand": item["brand"],
            "reason_code": item["reason_code"],
            "language": item["language"],
            "status": "open",
            "state": {"city": item["city"]},
        })

        turns = item.get("customer_turns", [])
        if not turns:
            if gold_action == "no_reply":
                passed += 1
            continue

        for t in turns:
            await process_customer_message(cid, t)

        conv = get_conversation(cid)
        if conv and conv.get("outcome") == gold_action:
            passed += 1

    unit_cost = WHATSAPP_SESSION_COST_INR + AVG_LLM_COST_PER_CONV_INR + TMS_INFRA_COST_PER_CONV_INR
    print(f"Eval Accuracy: {passed}/{total} ({(passed/total)*100:.1f}%)")
    print(f"Estimated Cost per Conversation: ₹{unit_cost:.2f}")


if __name__ == "__main__":
    asyncio.run(run_eval())