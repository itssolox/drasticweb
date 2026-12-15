"""Product monitoring service for connected wholesale selling bot APIs.

Tracks changes across:
• 📝 Description
• ⏳ Validity / Duration
• 💰 Price
• 🛡️ Warranty (with code detection & conflict rules)
• 📦 Product Name

Sends Telegram alerts to administrators on detected changes without duplicate notifications.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable, Coroutine

logger = logging.getLogger("product_monitor")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def parse_warranty(name: str, field_days: int | None, desc: str = "") -> str:
    """Parse product warranty using rules:

    1. Check product name for warranty codes:
       - NW / No warranty -> 'No Warranty'
       - W{X}{unit} -> e.g. W7D -> '7 Days', W1Y -> '1 Year', W25D -> '25 Days'
       - (5 H W) -> '5 Hours'
       - FW / Full warranty -> 'Full Warranty'
       - X Day/Month/Year Warranty -> 'X Days/Months/Years'
    2. Check dedicated warranty field (warranty_days):
       - If field shows 0 but name has valid code, use name.
       - If both sources exist and conflict, flag the discrepancy.
       - If warranty is unavailable, return 'Unknown'.
    """
    name = str(name or "")
    desc = str(desc or "")

    # 1. Check NW in name (ensure NW is NOT confused with W)
    name_w_str = None
    name_days = None

    if re.search(r"(?i)(?:\bNW\b|\bno\s+warranty\b)", name):
        name_w_str = "No Warranty"
        name_days = 0
    else:
        # Check W{X}{unit} e.g. W7D, W1Y, W25D, W5H
        m_w = re.search(r"(?i)\bW(\d+)\s*([DYMH])\b", name)
        if m_w:
            val, unit = int(m_w.group(1)), m_w.group(2).upper()
            unit_map = {
                "D": ("Day", "Days", 1),
                "M": ("Month", "Months", 30),
                "Y": ("Year", "Years", 365),
                "H": ("Hour", "Hours", 1 / 24),
            }
            sgl, plu, mult = unit_map[unit]
            name_w_str = f"{val} {sgl if val == 1 else plu}"
            name_days = val * mult
        else:
            # Check {X} {unit} W e.g. (5 H W)
            m_hw = re.search(r"(?i)\b(\d+)\s*([DYMH])\s*W\b", name)
            if m_hw:
                val, unit = int(m_hw.group(1)), m_hw.group(2).upper()
                unit_map = {
                    "D": ("Day", "Days", 1),
                    "M": ("Month", "Months", 30),
                    "Y": ("Year", "Years", 365),
                    "H": ("Hour", "Hours", 1 / 24),
                }
                sgl, plu, mult = unit_map[unit]
                name_w_str = f"{val} {sgl if val == 1 else plu}"
                name_days = val * mult
            else:
                # Check FW (Full Warranty)
                if re.search(r"(?i)(?:\bFW\b|\bfull\s+warranty\b)", name):
                    name_w_str = "Full Warranty"
                    name_days = None
                else:
                    # Check {X} Day/Month/Year Warranty e.g. "30 D warranty", "1Day Warranty"
                    m_exp = re.search(
                        r"(?i)\b(\d+)\s*(d(?:ay)?s?|m(?:onth)?s?|y(?:ear|rs?)?s?|h(?:our|r)?s?)\s*(?:hold\s*)?warranty\b",
                        name,
                    )
                    if m_exp:
                        val = int(m_exp.group(1))
                        u_str = m_exp.group(2).lower()
                        if u_str.startswith("d"):
                            name_w_str, name_days = (
                                f"{val} {'Day' if val == 1 else 'Days'}",
                                val,
                            )
                        elif u_str.startswith("m"):
                            name_w_str, name_days = (
                                f"{val} {'Month' if val == 1 else 'Months'}",
                                val * 30,
                            )
                        elif u_str.startswith("y"):
                            name_w_str, name_days = (
                                f"{val} {'Year' if val == 1 else 'Years'}",
                                val * 365,
                            )
                        elif u_str.startswith("h"):
                            name_w_str, name_days = (
                                f"{val} {'Hour' if val == 1 else 'Hours'}",
                                val / 24,
                            )

    # 2. Format dedicated field if present
    field_str = None
    if field_days is not None and field_days > 0:
        if field_days % 365 == 0:
            val = field_days // 365
            field_str = f"{val} {'Year' if val == 1 else 'Years'}"
        elif field_days % 360 == 0:
            val = field_days // 360
            field_str = f"{val} {'Year' if val == 1 else 'Years'}"
        elif field_days % 30 == 0:
            val = field_days // 30
            field_str = f"{val} {'Month' if val == 1 else 'Months'}"
        else:
            field_str = f"{field_days} {'Day' if field_days == 1 else 'Days'}"

    # 3. Check for conflicts / discrepancies
    if field_days and field_days > 0 and name_w_str:
        if name_w_str == "Full Warranty":
            return name_w_str
        if name_days is not None:
            diff = abs(name_days - field_days)
            # Allow minor tolerance (e.g. 360 vs 365 days, or 28 vs 30 days)
            if diff > max(2, field_days * 0.15):
                return f"{name_w_str} (Discrepancy: field shows {field_str})"
            return name_w_str
        return name_w_str
    elif name_w_str:
        return name_w_str
    elif field_str:
        return field_str

    # 4. Fallback: check description
    if desc:
        m_desc = re.search(r"(?i)\b(\d+)\s*(?:h|hours?)\s+hold\s+warranty\b", desc)
        if m_desc:
            val = int(m_desc.group(1))
            return f"{val} {'Hour' if val == 1 else 'Hours'}"
        if re.search(r"(?i)(?:\bno\s+warranty\b|\bNW\b)", desc):
            return "No Warranty"

    return "Unknown"


def parse_validity(name: str, desc: str = "") -> str:
    """Extract product validity/duration from name or description."""
    name = str(name or "")
    desc = str(desc or "")

    # Strip tokens, credits, api balances first
    cleaned = re.sub(
        r"(?i)\b\d+(?:\.\d+)?\s*(?:M|B|K|\$)?\s*(?:tokens?|credits?|api|people)\b",
        "",
        name,
    )
    cleaned = re.sub(r"(?i)\$\d+(?:\.\d+)?\b", "", cleaned)

    # Strip warranty patterns so they are not confused with validity
    cleaned = re.sub(
        r"(?i)(?:\bNW\b|\bFW\b|\bW\d+\s*[DYMH]\b|\b\d+\s*[DYMH]\s*W\b|\b\d+\s*(?:d(?:ay)?s?|m(?:onth)?s?|y(?:ear|rs?)?s?|h(?:our|r)?s?)\s*(?:hold\s*)?warranty\b)",
        "",
        cleaned,
    )

    if re.search(r"(?i)\blifetime\b", cleaned):
        return "Lifetime"

    # Check "X-Y Days" or "X Days"
    m = re.search(r"(?i)\b(\d+(?:\s*-\s*\d+)?)\s*(days?)\b", cleaned)
    if m:
        val = m.group(1).replace(" ", "")
        return f"{val} Days" if val != "1" else "1 Day"

    # Check "X Months" or "X Month"
    m = re.search(r"(?i)\b(\d+)\s*(months?)\b", cleaned)
    if m:
        val = int(m.group(1))
        return f"{val} {'Month' if val == 1 else 'Months'}"

    # Check "X Years" or "X Year" or "X yrs"
    m = re.search(r"(?i)\b(\d+)\s*(years?|yrs?)\b", cleaned)
    if m:
        val = int(m.group(1))
        return f"{val} {'Year' if val == 1 else 'Years'}"

    # Check standalone "1M", "12m", "6month"
    m = re.search(r"(?i)\b(\d+)\s*(?:m|month)\b", cleaned)
    if m:
        val = int(m.group(1))
        return f"{val} {'Month' if val == 1 else 'Months'}"

    # Check standalone "1Y", "1yr", "2year"
    m = re.search(r"(?i)\b(\d+)\s*(?:y|yr|year)\b", cleaned)
    if m:
        val = int(m.group(1))
        return f"{val} {'Year' if val == 1 else 'Years'}"

    # Check "X Hours" or "X H"
    m = re.search(r"(?i)\b(\d+)\s*(?:hours?|hrs?)\b", cleaned)
    if m:
        val = int(m.group(1))
        return f"{val} {'Hour' if val == 1 else 'Hours'}"

    # Fallback to description
    if desc:
        if re.search(r"(?i)\blifetime\b", desc):
            return "Lifetime"
        m_desc = re.search(r"(?i)\b(\d+)\s*(months?|years?|days?)\b", desc[:150])
        if m_desc:
            val = int(m_desc.group(1))
            u = m_desc.group(2).lower()
            if "day" in u:
                return f"{val} {'Day' if val == 1 else 'Days'}"
            if "month" in u:
                return f"{val} {'Month' if val == 1 else 'Months'}"
            if "year" in u:
                return f"{val} {'Year' if val == 1 else 'Years'}"

    return "Unknown"


def format_price(price_usd: float, usd_inr_rate: float = 0.0) -> str:
    """Format price showing ₹ if INR rate is configured, or $ USD."""
    if usd_inr_rate and usd_inr_rate > 0:
        price_inr = round(price_usd * usd_inr_rate, 2)
        return f"₹{price_inr:.0f} (${price_usd:.2f})"
    return f"${price_usd:.2f}"


def format_change_notification(
    product_name: str,
    changes: dict[str, tuple[str, str]],
    detected_at: str,
) -> str:
    """Format notification showing only fields that actually changed."""
    lines = [
        "🔔 **PRODUCT UPDATED**",
        f"📦 **{product_name}**",
    ]
    field_order = ["price", "validity", "warranty", "name", "description"]
    field_labels = {
        "price": "💰 Price",
        "validity": "⏳ Validity",
        "warranty": "🛡️ Warranty",
        "name": "📦 Name",
        "description": "📝 Description",
    }
    for key in field_order:
        if key in changes:
            old_val, new_val = changes[key]
            lines.append(f"{field_labels[key]}: {old_val} → {new_val}")

    lines.append(f"🕒 {detected_at}")
    return "\n".join(lines)


class ProductMonitor:
    def __init__(self, supplier_service, notify_admin_func: Callable[[str], Coroutine]):
        self.s = supplier_service
        self.notify = notify_admin_func
        self._running = False
        self._interval = 300  # Default 5 minutes
        self._lock = asyncio.Lock()

    async def init_db(self):
        """Create monitored_products table if it doesn't exist."""
        async with self.s.db() as db:
            await db.execute("""
                CREATE TABLE IF NOT EXISTS monitored_products (
                    supplier_id INTEGER NOT NULL,
                    remote_id INTEGER NOT NULL,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL,
                    price_usd REAL NOT NULL,
                    validity TEXT NOT NULL,
                    warranty TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(supplier_id, remote_id)
                )
            """)

    async def process_products(
        self, sid: int, products: list[dict], usd_inr_rate: float = 0.0
    ) -> int:
        """Process a list of products for a supplier, detect changes against DB snapshots,

        send alerts for changed fields, and update the baseline.
        """
        if not isinstance(products, list):
            return 0

        async with self._lock:
            rows = await self.s.rows(
                "SELECT * FROM monitored_products WHERE supplier_id=?", (sid,)
            )
            existing_map = {row["remote_id"]: row for row in rows}

            updated_count = 0
            detected_time = now_iso()

            for p in products:
                if not isinstance(p, dict) or not p.get("id"):
                    continue

                rid = p["id"]
                name = str(p.get("name", "")).strip()
                desc = str(p.get("description", "")).strip()
                price_usd = float(p.get("price_usd") or 0.0)
                warranty_days = p.get("warranty_days")

                validity = parse_validity(name, desc)
                warranty = parse_warranty(name, warranty_days, desc)

                if rid not in existing_map:
                    # Initial baseline: record without notifying
                    await self.s.write(
                        """INSERT OR REPLACE INTO monitored_products
                           (supplier_id, remote_id, name, description, price_usd, validity, warranty, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            sid,
                            rid,
                            name,
                            desc,
                            price_usd,
                            validity,
                            warranty,
                            detected_time,
                        ),
                    )
                    existing_map[rid] = {
                        "name": name,
                        "description": desc,
                        "price_usd": price_usd,
                        "validity": validity,
                        "warranty": warranty,
                    }
                    continue

                old = existing_map[rid]
                changes = {}

                # 1. Name change
                if old["name"] != name:
                    changes["name"] = (old["name"], name)

                # 2. Description change
                if old["description"] != desc:
                    old_desc_prev = (
                        old["description"][:100] + "…"
                        if len(old["description"]) > 100
                        else old["description"]
                    )
                    new_desc_prev = (
                        desc[:100] + "…" if len(desc) > 100 else desc
                    )
                    changes["description"] = (
                        old_desc_prev or "(Empty)",
                        new_desc_prev or "(Empty)",
                    )

                # 3. Price change
                if abs(float(old["price_usd"]) - price_usd) >= 0.0001:
                    old_p_str = format_price(float(old["price_usd"]), usd_inr_rate)
                    new_p_str = format_price(price_usd, usd_inr_rate)
                    changes["price"] = (old_p_str, new_p_str)

                # 4. Validity change
                if old["validity"] != validity:
                    changes["validity"] = (old["validity"], validity)

                # 5. Warranty change
                if old["warranty"] != warranty:
                    changes["warranty"] = (old["warranty"], warranty)

                if changes:
                    msg = format_change_notification(name, changes, detected_time)
                    try:
                        await self.notify(msg)
                    except Exception as exc:
                        logger.warning("Failed to send product change notification: %s", exc)

                    await self.s.write(
                        """UPDATE monitored_products
                           SET name=?, description=?, price_usd=?, validity=?, warranty=?, updated_at=?
                           WHERE supplier_id=? AND remote_id=?""",
                        (
                            name,
                            desc,
                            price_usd,
                            validity,
                            warranty,
                            detected_time,
                            sid,
                            rid,
                        ),
                    )
                    existing_map[rid] = {
                        "name": name,
                        "description": desc,
                        "price_usd": price_usd,
                        "validity": validity,
                        "warranty": warranty,
                    }
                    updated_count += 1

            return updated_count

    async def scan_supplier(self, sid: int) -> int:
        """Scan products for a single supplier using read-only API call."""
        supplier = await self.s.supplier(sid)
        if not supplier or not supplier.get("enabled"):
            return 0

        usd_inr_rate = float(supplier.get("usd_inr_rate") or 0.0)

        # Strictly read-only API call
        data = await self.s.call(sid, "GET", "/products?lang=en")
        products = data.get("products")
        return await self.process_products(sid, products, usd_inr_rate)

    async def scan_all_suppliers(self):
        """Scan all active wholesale suppliers for product updates."""
        try:
            suppliers = await self.s.rows(
                "SELECT id FROM wholesale_suppliers WHERE enabled=1"
            )
            for s in suppliers:
                try:
                    await self.scan_supplier(s["id"])
                except Exception as exc:
                    logger.warning(
                        "Product monitor error on supplier %s (%s)",
                        s["id"],
                        type(exc).__name__,
                    )
        except Exception as exc:
            logger.warning("Product monitor scan failed: %s", exc)

    async def worker(self, interval: int = 300):
        """Background monitoring worker loop."""
        self._interval = interval
        await self.init_db()
        await asyncio.sleep(15)

        while True:
            try:
                await self.scan_all_suppliers()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.error("Product monitor loop exception: %s", exc)

            await asyncio.sleep(self._interval)
