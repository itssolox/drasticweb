"""Binance Pay auto-verification service.

Connects to Binance Open API (/sapi/v1/pay/transactions) to verify incoming
USDT transfers via Binance UID / Pay ID.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
from deployment import setting
import time
from datetime import datetime, timezone
from typing import Any

import aiohttp

BINANCE_API_URL = "https://api.binance.com"


class BinancePayError(Exception):
    pass


class BinancePayService:
    def __init__(
        self,
        api_key: str | None = None,
        api_secret: str | None = None,
        binance_uid: str | None = None,
        min_deposit: float = 0.10,
        max_deposit: float = 100.00,
    ):
        self.api_key = api_key or setting("BINANCE_API_KEY", "").strip()
        self.api_secret = api_secret or setting("BINANCE_API_SECRET", "").strip()
        self.binance_uid = binance_uid or setting("BINANCE_UID", "").strip()
        self.min_deposit = float(setting("BINANCE_MIN_DEPOSIT", min_deposit))
        self.max_deposit = float(setting("BINANCE_MAX_DEPOSIT", max_deposit))
        self._cache_time = 0.0
        self._cached_txs: list[dict] = []
        self._lock = asyncio.Lock()

    def is_configured(self) -> bool:
        """True if UID and API credentials are set."""
        return bool(self.binance_uid and self.api_key and self.api_secret)

    def is_uid_ready(self) -> bool:
        """True if at least the Binance UID is configured."""
        return bool(self.binance_uid)

    def sign(self, query_string: str) -> str:
        """Generate HMAC SHA256 signature for Binance API."""
        return hmac.new(
            self.api_secret.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()

    async def fetch_pay_transactions(self, limit: int = 100) -> list[dict]:
        """Fetch recent Binance Pay transaction history with short caching."""
        if not self.api_key or not self.api_secret:
            raise BinancePayError(
                "Binance API Key and Secret are not configured. Please set them in settings."
            )

        now = time.monotonic()
        async with self._lock:
            # Use cached results if under 5 seconds old to respect rate limits
            if now - self._cache_time < 5.0 and self._cached_txs:
                return self._cached_txs

            ts = int(time.time() * 1000)
            # Query last 3 days
            start_ts = int((time.time() - (86400 * 3)) * 1000)
            query_params = [
                f"limit={limit}",
                f"startTimestamp={start_ts}",
                "recvWindow=60000",
                f"timestamp={ts}",
            ]
            query_str = "&".join(query_params)
            signature = self.sign(query_str)
            full_url = f"{BINANCE_API_URL}/sapi/v1/pay/transactions?{query_str}&signature={signature}"

            headers = {
                "X-MBX-APIKEY": self.api_key,
                "Content-Type": "application/json",
            }

            timeout = aiohttp.ClientTimeout(total=15, connect=7)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(full_url, headers=headers) as resp:
                        if resp.status == 401:
                            raise BinancePayError("Invalid Binance API key or secret.")
                        if resp.status == 429:
                            raise BinancePayError("Binance API rate limit reached; please retry in a moment.")
                        if resp.status >= 500:
                            raise BinancePayError("Binance server is currently unreachable. Please retry.")

                        data = await resp.json()
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                raise BinancePayError("Could not connect to Binance API. Please try again.") from exc

            code = str(data.get("code", ""))
            if code != "000000" and code != "200":
                msg = data.get("message") or "Unknown error"
                raise BinancePayError(f"Binance API error: {msg} (code: {code})")

            txs = data.get("data")
            if not isinstance(txs, list):
                txs = []

            self._cached_txs = txs
            self._cache_time = time.monotonic()
            return txs

    async def verify_payment(
        self,
        order_id: str,
        expected_amount: float | None = None,
        min_allowed: float | None = None,
        max_allowed: float | None = None,
        intent_created_at: float | None = None,
    ) -> dict[str, Any]:
        """Verify that order_id exists, was sent as USDT, is incoming (>0),

        and meets min/max requirements.
        """
        cleaned_order_id = str(order_id).strip()
        if not cleaned_order_id:
            raise BinancePayError("Please enter a valid Binance Order ID.")

        min_amt = self.min_deposit if min_allowed is None else min_allowed
        max_amt = self.max_deposit if max_allowed is None else max_allowed

        txs = await self.fetch_pay_transactions()

        # Find matching transaction
        target_tx = None
        for tx in txs:
            tid = str(tx.get("transactionId", "")).strip()
            oid = str(tx.get("orderId", "")).strip()
            if cleaned_order_id.lower() in (tid.lower(), oid.lower()):
                target_tx = tx
                break

        if not target_tx:
            raise BinancePayError(
                f"Order ID `{cleaned_order_id}` was not found in your Binance Pay history.\n\n"
                "1. Confirm that you sent USDT to the Binance UID shown above.\n"
                "2. Copy the exact Order ID from Binance Pay history.\n"
                "3. If you just sent it, please wait 15–30 seconds and paste it again."
            )

        currency = str(target_tx.get("currency", "")).upper()
        if currency != "USDT":
            raise BinancePayError(
                f"Payment was made in {currency}. Only USDT is accepted. Other coins will be rejected."
            )

        try:
            amount = float(target_tx.get("amount", 0.0))
        except (ValueError, TypeError):
            raise BinancePayError("Invalid transaction amount received from Binance.")

        if amount <= 0:
            raise BinancePayError(
                "This transaction is not an incoming payment into your account."
            )

        # Check transaction timestamp if intent_created_at is provided
        tx_time_ms = target_tx.get("transactionTime")
        if tx_time_ms and intent_created_at:
            tx_time_sec = tx_time_ms / 1000.0
            # Allow 5 minutes clock skew before intent creation
            if tx_time_sec < (intent_created_at - 300):
                raise BinancePayError(
                    "This Binance transaction was completed before this deposit was started. "
                    "Old transactions cannot be reused."
                )

        if amount < (min_amt - 1e-6):
            raise BinancePayError(
                f"Amount ${amount:.4f} USDT is below the minimum allowed deposit of ${min_amt:.2f} USDT."
            )

        if max_amt and amount > (max_amt + 1e-6):
            raise BinancePayError(
                f"Amount ${amount:.4f} USDT exceeds the maximum allowed deposit of ${max_amt:.2f} USDT."
            )

        return {
            "success": True,
            "order_id": cleaned_order_id,
            "transaction_id": str(target_tx.get("transactionId", cleaned_order_id)),
            "amount": amount,
            "currency": currency,
            "timestamp": tx_time_ms,
            "order_type": target_tx.get("orderType"),
            "payer_info": target_tx.get("payerInfo") or {},
        }
