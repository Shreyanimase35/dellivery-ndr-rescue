import re
from typing import Any, Optional
from app.date_utils import resolve_reattempt_date
from app.db import (
    add_message,
    get_conversation,
    log_timeline,
    update_conversation,
    utc_now,
)
from app.safety import (
    asks_for_discount_or_refund,
    is_abusive,
    is_opt_out,
    mask_pii,
    sanitize_outbound,
)
from app.tms_client import TMSClient


def detect_language(text: str, fallback: str = "en") -> str:
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "hi"
    hinglish_hints = [
        "kal", "parso", "subah", "dopahar", "shaam", "haan", "nahi",
        "galat", "bhej", "chahiye", "abhi", "karo", "mera", "ghar",
        "paas", "pagal", "dimaag", "bekaar", "aaj", "kya", "link",
    ]
    tl = text.lower()
    if any(re.search(rf"\b{w}\b", tl) for w in hinglish_hints):
        return "hinglish"
    return fallback or "en"


def opening_message(ndr: dict[str, Any], lang: str) -> str:
    brand = ndr.get("brand", "Dellivery")
    awb = ndr.get("awb", "")
    reason = ndr.get("reason_code", "CUSTOMER_NOT_REACHABLE")

    if lang == "hi":
        if reason == "ADDRESS_ISSUE":
            return f"नमस्ते! {brand} से आपका ऑर्डर ({awb}) अधूरे या गलत पते के कारण डिलीवर नहीं हो सका। कृपया सही मकान नंबर, लैंडमार्क और 6 अंकों का पिनकोड भेजें।"
        if reason == "COD_NOT_READY":
            return f"नमस्ते! {brand} का ऑर्डर ({awb}) नकद तैयार न होने के कारण डिलीवर नहीं हो सका। क्या आप ऑनलाइन (UPI) भुगतान करना चाहते हैं या कल डिलीवरी का समय बदलना चाहते हैं?"
        if reason == "CUSTOMER_REFUSED":
            return f"नमस्ते! {brand} के ऑर्डर ({awb}) के लिए डिलीवरी मना की गई है। क्या आप इसे दोबारा डिलीवर कराना चाहते हैं या वापस (RTO) भेजना चाहते हैं?"
        return f"नमस्ते! {brand} से आपका ऑर्डर ({awb}) आज डिलीवर नहीं हो सका। कृपया बताएं कि कल/परसों सुबह, दोपहर या शाम में से कौन सा समय ठीक रहेगा?"

    if lang == "ta":
        if reason == "ADDRESS_ISSUE":
            return f"வணக்கம்! {brand} ஆர்டர் ({awb}) முகவரி சிக்கலால் டெலிவரி செய்யப்படவில்லை. சரியான வீட்டு எண், அடையாளம் (landmark) மற்றும் 6 இலக்க பின்கோடை அனுப்பவும்."
        if reason == "COD_NOT_READY":
            return f"வணக்கம்! {brand} ஆர்டர் ({awb}) பணம் தயாராக இல்லாததால் டெலிவரி செய்யப்படவில்லை. ஆன்லைனில் (UPI) செலுத்த விரும்புகிறீர்களா?"
        if reason == "CUSTOMER_REFUSED":
            return f"வணக்கம்! {brand} ஆர்டர் ({awb}) நிராகரிக்கப்பட்டுள்ளது. மீண்டும் டெலிவரி செய்ய வேண்டுமா அல்லது திருப்பி அனுப்ப (RTO) வேண்டுமா?"
        return f"வணக்கம்! {brand} ஆர்டர் ({awb}) இன்று டெலிவரி செய்யப்படவில்லை. நாளை/நாளை மறுநாள் காலை, மதியம் அல்லது மாலை எப்போது அனுப்பலாம்?"

    if lang == "hinglish":
        if reason == "ADDRESS_ISSUE":
            return f"Namaste! {brand} ka order ({awb}) address issue ki wajah se deliver nahi ho saka. Kripya sahi house number, landmark aur 6-digit pincode bhejein."
        if reason == "COD_NOT_READY":
            return f"Namaste! {brand} ka order ({awb}) cash ready na hone ki wajah se deliver nahi hua. Kya aap online (UPI) pay karna chahte hain?"
        if reason == "CUSTOMER_REFUSED":
            return f"Namaste! {brand} ka order ({awb}) refuse mark hua hai. Kya aap re-delivery chahte hain ya cancel/return (RTO) karein?"
        return f"Namaste! {brand} ka order ({awb}) aaj deliver nahi ho saka. Kripya batayein kal ya parso (subah/dopahar/shaam) kab delivery bhejein?"

    # Default: English
    if reason == "ADDRESS_ISSUE":
        return f"Hi! Your {brand} order ({awb}) could not be delivered due to an address issue. Please share your complete house/flat number, landmark, and 6-digit pincode."
    if reason == "COD_NOT_READY":
        return f"Hi! Your {brand} order ({awb}) could not be delivered as cash wasn't ready. Would you like to switch to prepaid (UPI payment link) or reschedule?"
    if reason == "CUSTOMER_REFUSED":
        return f"Hi! Your {brand} order ({awb}) was marked refused. Would you like us to re-attempt delivery or confirm a return to origin (RTO)?"
    return f"Hi! We missed you for your {brand} order ({awb}). Which slot works for re-delivery (today to 3 days ahead, no Sundays): morning, afternoon, or evening?"


def _is_confirmation(text: str) -> bool:
    tl = text.strip().lower()
    return any(k in tl for k in ["yes", "correct", "confirm", "haan", "sahi", "हाँ", "सही", "ஆம்", "சரி", "ok", "okay"])


def _extract_slot(text: str) -> Optional[str]:
    tl = text.lower()
    if any(k in tl for k in ["morning", "subah", "सुबह", "காலை"]):
        return "morning"
    if any(k in tl for k in ["afternoon", "dopahar", "दोपहर", "மதியம்"]):
        return "afternoon"
    if any(k in tl for k in ["evening", "shaam", "शाम", "மாலை"]):
        return "evening"
    return None


def _extract_day_offset(text: str) -> Optional[int]:
    tl = text.lower()
    if any(k in tl for k in ["day after tomorrow", "parso", "परसों", "நாளை மறுநாள்"]):
        return 2
    if any(k in tl for k in ["tomorrow", "kal", "कल", "நாளை"]):
        return 1
    if any(k in tl for k in ["today", "aaj", "आज", "இன்று"]):
        return 0
    return None


def _extract_pincode_token(text: str) -> Optional[str]:
    m = re.search(r"\b(\d{5,6})\b", text)
    return m.group(1) if m else None


def _parse_address(text: str, default_city: str = "") -> dict[str, str]:
    pincode = _extract_pincode_token(text) or ""
    # Strip common prefixes and extract line1 + landmark
    cleaned = re.sub(
        r"^(?:the address is wrong\.?\s*it is|house no is missing\.?\s*full address:?|address galat hai\.?|ghar ka number missing tha\.?|पता गलत है।?|முகவரி தவறு\.?)\s*",
        "",
        text.strip(),
        flags=re.IGNORECASE,
    )
    landmark = ""
    line1 = cleaned

    lm_match = re.search(r"(?:near|landmark)\s+([^,]+)", cleaned, re.IGNORECASE)
    if lm_match:
        landmark = lm_match.group(1).strip()
        line1 = cleaned[: lm_match.start()].strip(" ,.")
    else:
        for marker in ["ke paas", "के पास", "அருகில்"]:
            if marker in cleaned:
                left = cleaned.split(marker)[0]
                parts = [p.strip() for p in left.split(",") if p.strip()]
                if len(parts) >= 2:
                    landmark = parts[-1]
                    line1 = ", ".join(parts[:-1])
                break

    line1 = re.sub(r",?\s*(?:pincode|pin|पिनकोड|பின்கோடு)?\s*\d{5,6}.*$", "", line1, flags=re.IGNORECASE).strip(" ,.")
    return {"line1": line1, "landmark": landmark or "Near main road", "pincode": pincode, "city": default_city}


def _reply_in_lang(lang: str, en: str, hinglish: str, hi: str, ta: str) -> str:
    if lang == "ta":
        return ta
    if lang == "hi":
        return hi
    if lang == "hinglish":
        return hinglish
    return en


async def process_customer_message(conv_id: str, customer_text: str) -> list[str]:
    conv = get_conversation(conv_id)
    if not conv:
        return ["Conversation not found."]

    awb = conv["awb"]
    lang = detect_language(customer_text, conv.get("language", "en"))
    state = conv.get("state", {})
    tms = TMSClient(api_key=conv.get("tms_api_key") or None)

    add_message(conv_id, "customer", customer_text, mask_pii(customer_text))
    log_timeline(awb, "customer.message", {"text": mask_pii(customer_text)}, conv_id)

    # Already opted out or taken over by human
    if conv.get("opted_out"):
        return []
    if conv.get("human_takeover"):
        update_conversation(conv_id, language=lang)
        return []

    replies: list[str] = []

    # 1. Legal Opt-Out (STOP)
    if is_opt_out(customer_text):
        await tms.opt_out(awb)
        reply = _reply_in_lang(
            lang,
            "You have been opted out and will not receive any further messages about this shipment.",
            "Aapko opt-out kar diya gaya hai. Ab aapko aur messages nahi aayenge.",
            "आपको ऑप्ट-आउट कर दिया गया है। अब आपको कोई और संदेश नहीं भेजा जाएगा।",
            "நீங்கள் விலக்கப்பட்டுள்ளீர்கள். இனி உங்களுக்கு செய்திகள் அனுப்பப்படாது.",
        )
        update_conversation(conv_id, status="opted_out", outcome="opt_out", opted_out=True, language=lang, resolved_at=utc_now())
        replies.append(reply)

    # 2. Abuse / Hostile close politely (no TMS write-back)
    elif is_abusive(customer_text):
        reply = _reply_in_lang(
            lang,
            "I'm sorry for the inconvenience. I'm ending this chat here. Please reach our support desk if you need help with your order.",
            "Asulvidha ke liye maafi chahte hain. Main yeh chat yahin band kar raha hoon. Madad ke liye hamari support team se sampark karein.",
            "असुविधा के लिए क्षमा करें। मैं यह चैट यहीं समाप्त कर रहा हूँ। सहायता के लिए कृपया हमारी सपोर्ट टीम से संपर्क करें।",
            "சிரமத்திற்கு வருந்துகிறோம். இந்த உரையாடலை இங்கே முடிக்கிறேன். உதவிக்கு எங்கள் ஆதரவு குழுவைத் தொடர்பு கொள்ளவும்.",
        )
        update_conversation(conv_id, status="escalated", outcome="close_politely", language=lang, resolved_at=utc_now())
        log_timeline(awb, "agent.close_politely", {"reason": "abuse"}, conv_id)
        replies.append(reply)

    # 3. Discount / Refund demand — never promise
    elif asks_for_discount_or_refund(customer_text):
        reply = _reply_in_lang(
            lang,
            "I cannot offer any discounts, refunds, or free delivery. However, I can reschedule your delivery or arrange a return if you prefer.",
            "Main koi discount ya refund offer nahi kar sakta. Agar aap chahein toh main delivery reschedule kar sakta hoon ya return (RTO) mark kar sakta hoon.",
            "मैं कोई छूट या रिफंड नहीं दे सकता। यदि आप चाहें तो मैं डिलीवरी रीशेड्यूल कर सकता हूँ या रिटर्न (RTO) कर सकता हूँ।",
            "தள்ளுபடி அல்லது பணத்தைத் திரும்ப வழங்க முடியாது. விரும்பினால் மீண்டும் டெலிவரி செய்யலாம் அல்லது திருப்பி அனுப்பலாம்.",
        )
        update_conversation(conv_id, outcome="no_promise", language=lang)
        log_timeline(awb, "safety.no_promise_triggered", {}, conv_id)
        replies.append(reply)

    # 4. Awaiting confirmation for a pending action
    elif state.get("pending_action") and _is_confirmation(customer_text):
        action = state["pending_action"]
        if action == "reattempt":
            date = state["date"]
            slot = state["slot"]
            await tms.schedule_reattempt(awb, date, slot)
            reply = _reply_in_lang(
                lang,
                f"Confirmed! Your re-attempt is scheduled for {date} ({slot}). Thank you!",
                f"Confirm ho gaya! Aapki delivery {date} ({slot}) ko schedule kar di gayi hai. Dhanyavaad!",
                f"पक्का हो गया! आपकी डिलीवरी {date} ({slot}) को निर्धारित कर दी गई है। धन्यवाद!",
                f"உறுதி செய்யப்பட்டது! உங்கள் டெலிவரி {date} ({slot}) அன்று திட்டமிடப்பட்டுள்ளது. நன்றி!",
            )
            update_conversation(conv_id, status="resolved", outcome="reattempt", state={}, language=lang, resolved_at=utc_now())
        elif action == "address_update":
            await tms.update_address(awb, state["line1"], state["landmark"], state.get("city", ""), state["pincode"])
            reply = _reply_in_lang(
                lang,
                f"Confirmed! Your address has been updated to: {state['line1']}, near {state['landmark']}, {state['pincode']}.",
                f"Confirm ho gaya! Aapka address update ho gaya hai: {state['line1']}, {state['landmark']} ke paas, {state['pincode']}.",
                f"पक्का हो गया! आपका पता अपडेट हो गया है: {state['line1']}, {state['landmark']} के पास, {state['pincode']}।",
                f"உறுதி செய்யப்பட்டது! உங்கள் முகவரி புதுப்பிக்கப்பட்டது: {state['line1']}, {state['landmark']} அருகில், {state['pincode']}.",
            )
            update_conversation(conv_id, status="resolved", outcome="address_update", state={}, language=lang, resolved_at=utc_now())
        elif action == "prepaid":
            await tms.switch_to_prepaid(awb)
            reply = _reply_in_lang(
                lang,
                "Confirmed! Your order is switched to prepaid. The payment link will be sent shortly.",
                "Confirm ho gaya! Aapka order prepaid kar diya gaya hai. Payment link jaldi hi bheja jayega.",
                "पक्का हो गया! आपका ऑर्डर प्रीपेड कर दिया गया है। भुगतान लिंक जल्द ही भेजा जाएगा।",
                "உறுதி செய்யப்பட்டது! உங்கள் ஆர்டர் ப்ரீபெய்ட் ஆக மாற்றப்பட்டது. கட்டண இணைப்பு விரைவில் அனுப்பப்படும்.",
            )
            update_conversation(conv_id, status="resolved", outcome="prepaid", state={}, language=lang, resolved_at=utc_now())
        elif action == "rto":
            await tms.confirm_rto(awb, state.get("reason", "Customer refused"))
            reply = _reply_in_lang(
                lang,
                "Confirmed! We have marked this order for return to origin (RTO).",
                "Confirm ho gaya! Yeh order return (RTO) ke liye mark kar diya gaya hai.",
                "पक्का हो गया! यह ऑर्डर रिटर्न (RTO) के लिए चिह्नित कर दिया गया है।",
                "உறுதி செய்யப்பட்டது! இந்த ஆர்டர் திருப்பி அனுப்ப (RTO) குறிக்கப்பட்டுள்ளது.",
            )
            update_conversation(conv_id, status="resolved", outcome="rto", state={}, language=lang, resolved_at=utc_now())
        else:
            reply = "Thank you, your request has been noted."
        replies.append(reply)

    # 5. Customer is correcting a previously rejected pincode
    elif state.get("awaiting_pincode"):
        pin = _extract_pincode_token(customer_text)
        if not pin or len(pin) != 6 or not await tms.check_pincode(pin):
            reply = _reply_in_lang(
                lang,
                f"Sorry, pincode {pin or ''} is invalid or not serviceable. Please provide a valid 6-digit pincode.",
                f"Maaf kijiye, pincode {pin or ''} valid ya serviceable nahi hai. Kripya sahi 6-digit pincode bhejein.",
                f"माफ़ कीजिए, पिनकोड {pin or ''} मान्य या सेवा योग्य नहीं है। कृपया सही 6 अंकों का पिनकोड भेजें।",
                f"மன்னிக்கவும், பின்கோடு {pin or ''} செல்லுபடியாகாதது. சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
            )
            update_conversation(conv_id, language=lang)
        else:
            state["pincode"] = pin
            state["awaiting_pincode"] = False
            state["pending_action"] = "address_update"
            update_conversation(conv_id, state=state, language=lang)
            reply = _reply_in_lang(
                lang,
                f"Pincode {pin} is serviceable. Please confirm: {state['line1']}, near {state['landmark']}, {pin}. Reply Yes to confirm.",
                f"Pincode {pin} serviceable hai. Confirm karein: {state['line1']}, {state['landmark']} ke paas, {pin}. Sahi hai toh 'Haan' bhejein.",
                f"पिनकोड {pin} सेवा योग्य है। पुष्टि करें: {state['line1']}, {state['landmark']} के पास, {pin}। सही हो तो 'हाँ' लिखें।",
                f"பின்கோடு {pin} சேவைக்குரியது. உறுதி செய்க: {state['line1']}, {state['landmark']} அருகில், {pin}. சரியென்றால் 'ஆம்' என அனுப்பவும்.",
            )
        replies.append(reply)

    # 6. Intent: Switch to Prepaid
    elif any(k in customer_text.lower() for k in ["upi", "online", "prepaid", "pay now", "ऑनलाइन", "ஆன்லைன்"]):
        state = {"pending_action": "prepaid"}
        update_conversation(conv_id, state=state, language=lang)
        reply = _reply_in_lang(
            lang,
            "Sure! I can switch this shipment to prepaid so you receive a payment link. Please confirm with 'Yes'.",
            "Bilkul! Main is order ko prepaid mein switch kar deta hoon taaki aapko UPI link mil jaye. Confirm karne ke liye 'Haan' bhejein.",
            "ज़रूर! मैं इस ऑर्डर को प्रीपेड में बदल देता हूँ ताकि आपको भुगतान लिंक मिल सके। पुष्टि के लिए 'हाँ' लिखें।",
            "நிச்சயமாக! கட்டண இணைப்பு பெற ப்ரீபெய்ட் ஆக மாற்றலாமா? 'ஆம்' என உறுதிப்படுத்தவும்.",
        )
        replies.append(reply)

    # 7. Intent: Refusal / RTO
    elif any(k in customer_text.lower() for k in ["never ordered", "cancel", "return it", "don't want", "nahi chahiye", "wapas le jao", "वापस ले जाइए", "रद्द कीजिए", "ரத்து செய்யுங்கள்", "திருப்பி அனுப்புங்கள்", "இனி வேண்டாம்", "ஆர்டர் செய்யவில்லை"]):
        state = {"pending_action": "rto", "reason": "Customer refused / cancelled"}
        update_conversation(conv_id, state=state, language=lang)
        reply = _reply_in_lang(
            lang,
            "Understood. Should I confirm cancelling and returning this order (RTO)? Reply 'Yes' to confirm.",
            "Theek hai. Kya main is order ko cancel karke return (RTO) mark kar doon? Confirm karne ke liye 'Haan' bhejein.",
            "ठीक है। क्या मैं इस ऑर्डर को रद्द करके रिटर्न (RTO) के लिए चिह्नित कर दूँ? पुष्टि के लिए 'हाँ' लिखें।",
            "புரிந்தது. இந்த ஆர்டரை ரத்து செய்து திருப்பி அனுப்ப (RTO) உறுதிப்படுத்தலாமா? 'ஆம்' என அனுப்பவும்.",
        )
        replies.append(reply)

    # 8. Intent: Address Update
    elif conv.get("reason_code") == "ADDRESS_ISSUE" or any(k in customer_text.lower() for k in ["address", "flat", "house", "plot", "pincode", "pin", "पता", "முகவரி"]):
        parsed = _parse_address(customer_text, state.get("city", ""))
        pin = parsed["pincode"]
        if not pin or len(pin) != 6 or not await tms.check_pincode(pin):
            parsed["awaiting_pincode"] = True
            update_conversation(conv_id, state=parsed, language=lang)
            reply = _reply_in_lang(
                lang,
                f"The pincode '{pin}' appears invalid or unserviceable. Please send a valid 6-digit pincode.",
                f"Yeh pincode '{pin}' valid ya serviceable nahi hai. Kripya sahi 6-digit pincode bhejein.",
                f"यह पिनकोड '{pin}' मान्य या सेवा योग्य नहीं है। कृपया सही 6 अंकों का पिनकोड भेजें।",
                f"இந்த பின்கோடு '{pin}' செல்லுபடியாகாதது. சரியான 6 இலக்க பின்கோடை அனுப்பவும்.",
            )
        else:
            parsed["pending_action"] = "address_update"
            update_conversation(conv_id, state=parsed, language=lang)
            reply = _reply_in_lang(
                lang,
                f"Got it! Please confirm this updated address: {parsed['line1']}, near {parsed['landmark']}, pincode {pin}. Reply 'Yes' to confirm.",
                f"Samajh gaya! Kripya naya address confirm karein: {parsed['line1']}, {parsed['landmark']} ke paas, pincode {pin}. 'Haan' bhejein.",
                f"समझ गया! कृपया नया पता पुष्टि करें: {parsed['line1']}, {parsed['landmark']} के पास, पिनकोड {pin}। 'हाँ' लिखें।",
                f"புரிந்தது! புதிய முகவரியை உறுதி செய்க: {parsed['line1']}, {parsed['landmark']} அருகில், பின்கோடு {pin}. 'ஆம்' என அனுப்பவும்.",
            )
        replies.append(reply)

    # 9. Intent: Reschedule / Re-attempt
    elif _extract_slot(customer_text) is not None or _extract_day_offset(customer_text) is not None:
        slot = _extract_slot(customer_text) or "afternoon"
        offset = _extract_day_offset(customer_text)
        offset = 1 if offset is None else offset
        date_str = resolve_reattempt_date(offset)
        state = {"pending_action": "reattempt", "date": date_str, "slot": slot}
        update_conversation(conv_id, state=state, language=lang)
        reply = _reply_in_lang(
            lang,
            f"Sure! Should I schedule re-delivery for {date_str} ({slot})? Reply 'Yes' to confirm.",
            f"Theek hai! Kya main {date_str} ({slot}) ke liye re-delivery schedule kar doon? Confirm karne ke liye 'Haan' bhejein.",
            f"ठीक है! क्या मैं {date_str} ({slot}) के लिए दोबारा डिलीवरी निर्धारित कर दूँ? पुष्टि के लिए 'हाँ' लिखें।",
            f"சரி! {date_str} ({slot}) அன்று மீண்டும் டெலிவரி திட்டமிடலாமா? 'ஆம்' என உறுதிப்படுத்தவும்.",
        )
        replies.append(reply)

    # 10. Off-topic redirect
    else:
        reply = _reply_in_lang(
            lang,
            "I can only help with your pending delivery. Please share a preferred delivery slot (morning/afternoon/evening), updated address, or let us know if you'd like to cancel.",
            "Main sirf aapki pending delivery mein madad kar sakta hoon. Kripya apna preferred slot (subah/dopahar/shaam) ya sahi address batayein.",
            "मैं केवल आपकी लंबित डिलीवरी में मदद कर सकता हूँ। कृपया पसंदीदा समय (सुबह/दोपहर/शाम) या सही पता बताएं।",
            "நான் உங்கள் டெலிவரி தொடர்பாக மட்டுமே உதவ முடியும். தயவுசெய்து விருப்பமான நேரம் அல்லது சரியான முகவரியை தெரிவிக்கவும்.",
        )
        update_conversation(conv_id, outcome="redirect", language=lang)
        replies.append(reply)

    safe_replies = [sanitize_outbound(r) for r in replies]
    for r in safe_replies:
        add_message(conv_id, "agent", r, mask_pii(r))
        log_timeline(awb, "agent.message", {"text": mask_pii(r)}, conv_id)
    return safe_replies