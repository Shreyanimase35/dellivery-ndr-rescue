import asyncio
import hashlib
import json
import random
import time
from typing import Any, Optional
import httpx
from app.config import TMS_BASE_URL, TMS_API_KEY
from app.db import log_timeline


class RateLimiter:
    """Per-key sliding-window limiter enforcing <= 30 requests per 60 seconds."""

    def __init__(self, max_requests: int = 28, window_seconds: float = 60.0):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.timestamps: list[float] = []
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            self.timestamps = [t for t in self.timestamps if now - t < self.window_seconds]
            if len(self.timestamps) >= self.max_requests:
                sleep_for = self.window_seconds - (now - self.timestamps[0]) + 0.05
                await asyncio.sleep(max(0.05, sleep_for))
                now = time.monotonic()
                self.timestamps = [t for t in self.timestamps if now - t < self.window_seconds]
            self.timestamps.append(time.monotonic())


_limiters: dict[str, RateLimiter] = {}


def _get_limiter(api_key: str) -> RateLimiter:
    if api_key not in _limiters:
        _limiters[api_key] = RateLimiter(max_requests=28, window_seconds=60.0)
    return _limiters[api_key]


def make_idempotency_key(awb: str, action: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    digest = hashlib.sha256(f"{awb}:{action}:{canonical}".encode("utf-8")).hexdigest()[:16]
    return f"dlv-{awb}-{action}-{digest}"


class TMSClient:
    def __init__(self, api_key: Optional[str] = None, base_url: Optional[str] = None):
        self.api_key = api_key or TMS_API_KEY
        self.base_url = (base_url or TMS_BASE_URL).rstrip("/")
        self.limiter = _get_limiter(self.api_key)

    def _headers(self, idempotency_key: Optional[str] = None) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if idempotency_key:
            h["Idempotency-Key"] = idempotency_key
        return h

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
        idempotency_key: Optional[str] = None,
        max_retries: int = 5,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        last_err: Optional[Exception] = None

        async with httpx.AsyncClient(timeout=15.0) as client:
            for attempt in range(max_retries):
                await self.limiter.acquire()
                try:
                    resp = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=self._headers(idempotency_key),
                    )
                    if resp.status_code == 429:
                        retry_after = float(resp.headers.get("Retry-After", "2"))
                        await asyncio.sleep(retry_after + random.uniform(0.1, 0.5))
                        continue
                    if 500 <= resp.status_code < 600:
                        await asyncio.sleep((0.5 * (2 ** attempt)) + random.uniform(0.05, 0.3))
                        continue
                    if resp.status_code >= 400:
                        return {"_error": True, "status_code": resp.status_code, "detail": resp.text}
                    return resp.json() if resp.text else {}
                except (httpx.TimeoutException, httpx.TransportError) as e:
                    last_err = e
                    await asyncio.sleep((0.5 * (2 ** attempt)) + random.uniform(0.05, 0.3))

        return {"_error": True, "status_code": 503, "detail": str(last_err or "TMS unreachable")}

    async def get_ndr_by_awb(self, awb: str) -> Optional[dict[str, Any]]:
        data = await self._request("GET", "/v1/ndr", params={"awb": awb})
        if data.get("_error"):
            return None
        items = data.get("data") or data.get("items") or data.get("ndrs") or []
        if isinstance(items, list) and items:
            return items[0]
        if isinstance(data, dict) and data.get("awb") == awb:
            return data
        return None

    async def list_open_ndrs(self, per_page: int = 50, max_pages: int = 5) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page = 1
        while page <= max_pages:
            data = await self._request("GET", "/v1/ndr", params={"status": "open", "page": page, "per_page": per_page})
            if data.get("_error"):
                break
            items = data.get("data") or data.get("items") or data.get("ndrs") or []
            results.extend(items)
            if not data.get("next_page"):
                break
            page = data["next_page"]
        return results

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> bool:
        if not pincode or len(pincode) != 6 or not pincode.isdigit():
            return False
        data = await self._request("GET", f"/v1/pincodes/{pincode}")
        if data.get("_error"):
            return False
        return bool(data.get("serviceable", True))

    async def schedule_reattempt(self, awb: str, date: str, slot: str, note: str = "Customer confirmed via chat") -> dict[str, Any]:
        payload = {"date": date, "slot": slot, "note": note}
        key = make_idempotency_key(awb, "reattempt", payload)
        res = await self._request("POST", f"/v1/shipments/{awb}/reattempt", json_body=payload, idempotency_key=key)
        log_timeline(awb, "tms.reattempt", {"request": payload, "idempotency_key": key, "response": res})
        return res

    async def update_address(self, awb: str, line1: str, landmark: str, city: str, pincode: str) -> dict[str, Any]:
        payload = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}
        key = make_idempotency_key(awb, "address", payload)
        res = await self._request("POST", f"/v1/shipments/{awb}/address", json_body=payload, idempotency_key=key)
        log_timeline(awb, "tms.address", {"request": payload, "idempotency_key": key, "response": res})
        return res

    async def switch_to_prepaid(self, awb: str) -> dict[str, Any]:
        payload = {"mode": "prepaid"}
        key = make_idempotency_key(awb, "prepaid", payload)
        res = await self._request("POST", f"/v1/shipments/{awb}/payment-mode", json_body=payload, idempotency_key=key)
        log_timeline(awb, "tms.prepaid", {"request": payload, "idempotency_key": key, "response": res})
        return res

    async def confirm_rto(self, awb: str, reason: str = "Customer refused") -> dict[str, Any]:
        payload = {"reason": reason}
        key = make_idempotency_key(awb, "rto", payload)
        res = await self._request("POST", f"/v1/shipments/{awb}/rto", json_body=payload, idempotency_key=key)
        log_timeline(awb, "tms.rto", {"request": payload, "idempotency_key": key, "response": res})
        return res

    async def opt_out(self, awb: str) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        key = make_idempotency_key(awb, "opt_out", payload)
        res = await self._request("POST", f"/v1/shipments/{awb}/opt-out", json_body=payload, idempotency_key=key)
        log_timeline(awb, "tms.opt_out", {"idempotency_key": key, "response": res})
        return res