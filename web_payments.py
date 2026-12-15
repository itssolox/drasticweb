"""Payment methods and verification for the web store. All balances live in D1."""

import io
import json
import math
import re
import secrets
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

import aiohttp
import qrcode

from d1_database import connect, statement as sql, retry_conflicts


class Problem(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def check(condition, message, status=400):
    if not condition:
        raise Problem(message, status)


def amount(value, decimals=2, minimum=0, maximum=10000000):
    try:
        number = Decimal(str(value))
        if (
            number.is_finite()
            and Decimal(str(minimum)) <= number <= Decimal(str(maximum))
            and number == number.quantize(Decimal(1).scaleb(-decimals))
        ):
            return float(number)
    except (InvalidOperation, ValueError, TypeError):
        pass
    raise Problem(f"Enter an amount from {minimum} to {maximum} with up to {decimals} decimal places.")


def integer(value, maximum=2**53 - 1, minimum=1):
    check(type(value) is int and minimum <= value <= maximum, "Invalid number.")
    return value


def field(data, key, limit=200, required=True):
    value = data.get(key, "")
    check(
        isinstance(value, str) and len(value) <= limit and (value.strip() or not required),
        f"Please check {key.replace('_', ' ')}.",
    )
    return value.strip()


def now():
    return datetime.now(timezone.utc).isoformat()


async def rows(query, params=()):
    async with connect() as db:
        return [dict(r) for r in await (await db.execute(query, params)).fetchall()]


def qr_image(value):
    out = io.BytesIO()
    qrcode.make(value, border=3, box_size=6).save(out, format="PNG")
    return out.getvalue()


class Payments:
    def __init__(self, host):
        self.h = host
        self.options = {}

    async def init(self):
        async with connect() as db:
            await db.batch(
                [
                    sql("""CREATE TABLE IF NOT EXISTS web_sales (
                    user_id INTEGER, receipt TEXT, order_id INTEGER, PRIMARY KEY(user_id,receipt))"""),
                    sql("""CREATE TABLE IF NOT EXISTS web_reviews (
                    id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, method TEXT NOT NULL,
                    label TEXT NOT NULL, currency TEXT NOT NULL, amount REAL NOT NULL,
                    reference TEXT NOT NULL, status TEXT DEFAULT 'pending', created_at TEXT,
                    decided_at TEXT, decided_by INTEGER)"""),
                    sql("""CREATE UNIQUE INDEX IF NOT EXISTS web_references
                    ON web_reviews(method, reference COLLATE NOCASE) WHERE status!='rejected'"""),
                ]
            )
        self.options = json.loads(await self.h.get_setting("web_methods") or "{}")
        self.apply()

    def apply(self):
        h = self.h
        for key, config in self.options.items():
            if key in h.DEPOSIT_TOKENS:
                h.DEPOSIT_TOKENS[key]["address"] = config["address"]
            elif key == "upi":
                h.UPI_ID = config["address"]
            elif key == "binance":
                h.BINANCE_PAY.binance_uid = config["address"]

    def methods(self, admin=False):
        h = self.h
        pay = h.BINANCE_PAY
        result = {}
        for key, token in h.DEPOSIT_TOKENS.items():
            address = token.get("address", "")
            result[key] = dict(
                label=token["label"],
                currency="usd",
                symbol=token["symbol"],
                minimum=h.MIN_DEPOSIT_USD,
                address=address or "",
                enabled=bool(address) and key != "solana",
                kind=token["kind"],
            )
        result["binance"] = dict(
            label="Binance Pay",
            currency="usd",
            symbol="USDT",
            address=pay.binance_uid,
            minimum=pay.min_deposit,
            maximum=pay.max_deposit,
            enabled=pay.is_configured(),
        )
        result["upi"] = dict(
            label="UPI / QR",
            currency="inr",
            address=h.UPI_ID,
            minimum=h.MIN_UPI_INR,
            enabled=bool(h.UPI_ID),
            manual=True,
        )
        result["card"] = dict(
            label="Binance gift card", currency="usd", manual=True, enabled=True, cards=h.GIFT_CARD_LINKS
        )
        for key, saved in self.options.items():
            result.setdefault(key, {}).update(saved)
        for key, m in result.items():
            if key == "binance" and not pay.is_configured():
                m["enabled"] = False
            if not admin:
                m.pop("address", None)
        return {k: v for k, v in result.items() if admin or v["enabled"]}

    async def configure(self, data):
        key = field(data, "method", 60)
        methods = self.methods(True)
        check(key == "new" or key in methods, "Unknown payment method.")
        config = dict(enabled=data.get("enabled") is True, label=field(data, "label", 70))
        if key == "new" or key.startswith("manual_"):
            if key == "new":
                check(len(methods) < 60, "Too many payment methods.")
                key = "manual_" + secrets.token_hex(6)
            check(data.get("currency") in ("usd", "inr"), "Choose a currency.")
            config.update(
                currency=data["currency"], manual=True, instructions=field(data, "instructions", 1500)
            )
        elif key != "card":
            address = field(data, "address", 150, required=config["enabled"])
            if address:
                if key == "upi":
                    check(re.fullmatch(r"[\w.+-]+@[\w.-]+", address), "Invalid UPI ID.")
                elif key == "binance":
                    check(re.fullmatch(r"[0-9]{5,25}", address), "Invalid Binance UID.")
                    pay = self.h.BINANCE_PAY
                    check(
                        not config["enabled"] or (pay.api_key and pay.api_secret),
                        "Set the Binance API credentials on the server first.",
                    )
                else:
                    check(
                        self.h.validate_deposit_address(methods[key]["kind"], address),
                        "Invalid address for this network.",
                    )
            if address != methods[key]["address"]:
                live = await rows(
                    "SELECT id FROM deposit_intents WHERE chain=? AND status='pending' AND expires_at>? LIMIT 1",
                    (key, now()),
                )
                check(
                    not live,
                    "A payment is in progress. Disable this method first and wait for active payments to expire.",
                )
            config["address"] = address
        if key != "card":
            config["minimum"] = amount(data.get("minimum"), 6, 0.000001)
        if key == "binance":
            config["maximum"] = amount(data.get("maximum"), 6, config["minimum"])
        updated = {**self.options, key: config}
        await self.h.set_setting("web_methods", json.dumps(updated))
        self.options = updated
        self.apply()
        return key

    async def start(self, uid, data):
        h = self.h
        key = field(data, "method", 60)
        method = self.methods().get(key)
        check(method, "This payment method is unavailable.")
        value = amount(
            data.get("amount"),
            2 if method["currency"] == "inr" else 6,
            method.get("minimum", 1),
            method.get("maximum") or 10000000,
        )
        if key == "card":
            check(value in h.GIFT_CARD_LINKS, "Select a gift card value.")
            return dict(method=key, amount=value, link=h.GIFT_CARD_LINKS[value])
        if key == "upi":
            return dict(
                method=key,
                amount=value,
                address=h.UPI_ID,
                qr="upi://pay?"
                + urlencode(dict(pa=h.UPI_ID, pn="Hidden Marketplace", am=f"{value:.2f}", cu="INR")),
            )
        if method.get("manual"):
            return dict(method=key, amount=value, instructions=method["instructions"])
        native = method.get("kind") in ("ton", "ltc", "btc")
        price = await h.get_coin_price_usd(key) if native else 1
        check(price and price > 0 and math.isfinite(price), "Exchange rate unavailable. Try again shortly.")
        scale = h.intent_unit_scale(key)
        base = math.ceil(value / price * scale - 1e-9) / scale
        if key == "binance":
            check(base <= (method.get("maximum") or 10000000), "Above Binance Pay limit.")
        intent = await h._D1_WALLET.create_deposit_intent(uid, base, key, value, exact=key == "binance")
        check(intent, "That amount is already reserved. Try a slightly different amount.")
        current = await self.current(uid)
        check(
            current and current["id"] == intent["id"],
            "Payment replaced. Check your wallet for the active request.",
            409,
        )
        return current

    async def current(self, uid):
        result = await rows(
            """SELECT * FROM deposit_intents WHERE user_id=? AND status='pending'
                               AND expires_at>? ORDER BY id DESC LIMIT 1""",
            (uid, now()),
        )
        if not result:
            return None
        i = result[0]
        key = i["chain"]
        method = self.methods(True).get(key)
        if not method or not method.get("address"):
            return None
        return dict(
            method=key,
            id=i["id"],
            expires=i["expires_at"],
            address=method["address"],
            symbol=method["symbol"],
            label=method["label"],
            kind=method.get("kind"),
            amount=self.h.format_intent_amount(key, i["amount_milli"]),
        )

    async def verify(self, uid, data):
        h = self.h
        intent = await h.get_live_intent_for_user(uid)
        check(
            intent and intent["id"] == integer(data.get("id")),
            "Payment expired or replaced. Contact support if you paid.",
        )
        key, units = intent["chain"], intent["amount_milli"]
        method = self.methods(True).get(key)
        check(method, "Unknown payment method.")
        created = datetime.fromisoformat(intent["created_at"])
        expected = units / h.intent_unit_scale(key)
        if key == "binance":
            reference = field(data, "reference", 150)
            tx = await h.BINANCE_PAY.verify_payment(
                reference,
                expected_amount=expected,
                min_allowed=expected,
                max_allowed=expected,
                intent_created_at=created.timestamp(),
            )
            check(
                tx["transaction_id"] and tx["timestamp"] and tx["timestamp"] >= created.timestamp() * 1000,
                "The transfer must be made after opening this payment.",
            )
            txid = "binance:" + tx["transaction_id"]
            paid = credit = tx["amount"]
        else:
            token = h.DEPOSIT_TOKENS[key]
            kind = token["kind"]
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=35)) as session:
                if kind in ("ton", "ltc", "btc"):
                    verify = getattr(h, f"verify_{kind}_deposit")
                    tx = await verify(session, token, units, intent["created_at"])
                    txid = tx["tx_hash"]
                    credit = round(tx["amount"] * await h.get_coin_price_usd(kind, session), 6)
                else:
                    txid = h.normalize_tx_ref(field(data, "reference", 150), key)
                    check(txid, "Enter a valid transaction ID for this network.")
                    tx = await h.verify_usdt_deposit(session, txid, key)
                    credit = tx["amount"]
                paid = tx["amount"]
                check(
                    tx.get("block_time") and tx["block_time"].timestamp() >= int(created.timestamp()),
                    "Could not confirm the payment time. Check the transaction and try again.",
                )
        check(
            txid and math.isfinite(credit) and credit > 0 and abs(paid - expected) < 1e-10,
            "The transfer must match the exact amount shown.",
        )
        status, _ = await h.claim_and_credit_deposit(
            intent["id"], uid, units, txid, method["symbol"], paid, credit
        )
        check(status == "ok", "Transaction already used or payment expired. Check your balance.", 409)
        return {"credited": credit}

    async def submit_manual(self, uid, data):
        key = field(data, "method", 60)
        m = self.methods().get(key)
        check(m and m.get("manual"), "Choose an available payment method.")
        payment = await self.start(uid, data)
        value = payment["amount"]
        ref = field(data, "reference", 500)
        check(len(ref) >= 4, "Enter the full payment reference.")
        if key == "upi":
            check(re.fullmatch(r"[0-9]{12}", ref), "Enter your 12-digit UTR.")
        async with connect() as db:
            if key == "upi":
                r = await db.execute(
                    """INSERT INTO upi_requests(user_id,amount_inr,utr,status,created_at)
                    SELECT ?,?,?,'pending',? WHERE NOT EXISTS
                    (SELECT 1 FROM upi_requests WHERE utr=? AND status!='rejected')""",
                    (uid, value, ref, now(), ref),
                )
            elif key == "card":
                r = await db.execute(
                    """INSERT INTO card_requests(user_id,product_id,quantity,card_value,code,status,created_at)
                    SELECT ?,0,1,?,?,'pending',? WHERE NOT EXISTS
                    (SELECT 1 FROM card_requests WHERE code=? COLLATE NOCASE AND status!='rejected')""",
                    (uid, value, ref, now(), ref),
                )
            else:
                r = await db.execute(
                    """INSERT INTO web_reviews(user_id,method,label,currency,amount,reference,created_at)
                    VALUES(?,?,?,?,?,?,?)""",
                    (uid, key, m["label"], m["currency"], value, ref, now()),
                )
        check(r.rowcount == 1, "This reference was already submitted.", 409)
        return {"pending": True}

    async def reviews(self, uid=None):
        # References and gift codes are visible only to the reviewing administrator.
        query = """SELECT * FROM (
            SELECT 'upi' AS kind,id,user_id,'UPI' AS label,'inr' AS currency,amount_inr AS amount,
                utr AS reference,status,created_at FROM upi_requests WHERE status!='awaiting_utr'
            UNION ALL SELECT 'card',id,user_id,'Binance gift card','usd',card_value,code,status,created_at FROM card_requests
            UNION ALL SELECT 'custom',id,user_id,label,currency,amount,reference,status,created_at FROM web_reviews)
            """
        if uid is None:
            return await rows(query + "WHERE status='pending' ORDER BY created_at LIMIT 100")
        items = await rows(query + "WHERE user_id=? ORDER BY created_at DESC LIMIT 30", (uid,))
        for r in items:
            del r["reference"]
        return items

    @retry_conflicts
    async def decide(self, admin, data):
        kind = field(data, "kind")
        rid = integer(data.get("id"))
        decision = field(data, "decision")
        table = {"upi": "upi_requests", "card": "card_requests", "custom": "web_reviews"}.get(kind)
        check(table and decision in ("approved", "rejected"), "Invalid decision.")
        async with connect() as db:
            row = await (
                await db.execute(f"SELECT * FROM {table} WHERE id=? AND status='pending'", (rid,))
            ).fetchone()
            check(row, "This request has already been reviewed.", 409)
            r = dict(row)
            uid = r["user_id"]
            check(uid != admin, "Another administrator must review your own payment.")
            statements = [
                sql(
                    f"UPDATE {table} SET status=?,decided_by=?,decided_at=? WHERE id=? AND status='pending'",
                    (decision, admin, now(), rid),
                    1,
                )
            ]
            if decision == "approved":
                value = r.get("amount_inr") or r.get("card_value") or r.get("amount")
                currency = r.get("currency", "inr" if kind == "upi" else "usd")
                check(currency in ("inr", "usd") and value > 0, "Invalid payment details.")
                col = "balance_" + currency
                places = 2 if currency == "inr" else 6
                statements.append(
                    sql(
                        f"UPDATE users SET {col}=ROUND(COALESCE({col},0)+?,{places}) WHERE user_id=?",
                        (value, uid),
                        1,
                    )
                )
            await db.batch(statements, guarded=True)
        return uid
