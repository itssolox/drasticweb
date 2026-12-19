"""Silent synchronization of imported wholesale listings."""
from __future__ import annotations

import asyncio
import logging
import re

logger = logging.getLogger(__name__)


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


def warranty_days(product):
    """Prefer a supplied day count. Infer whole days from a code when absent or zero."""
    raw = product.get("warranty_days")
    if raw not in (None, ""):
        if isinstance(raw, bool) or not re.fullmatch(r"[0-9]+", str(raw)):
            raise ValueError("Invalid supplier warranty.")
        days = int(raw)
        if days > 36500:
            raise ValueError("Invalid supplier warranty.")
        if days:
            return days
    name, desc = product["name"], product.get("description") or ""
    label = parse_warranty(name, None, desc)
    if label == "Full Warranty":
        label = parse_validity(name, desc)
    match = re.fullmatch(r"(\d+) (Day|Month|Year)s?", label)
    if match:
        days = int(match[1]) * {"Day": 1, "Month": 30, "Year": 365}[match[2]]
        if days <= 36500:
            return days
    if label == "Unknown" and raw in (None, ""):
        return None
    return 0


class ProductMonitor:
    def __init__(self, supplier_service):
        self.s = supplier_service
        self._lock = asyncio.Lock()

    async def scan_all_suppliers(self):
        """Use the same validated, atomic sync as the supplier admin panel."""
        synced = failed = 0
        async with self._lock:
            suppliers = await self.s.rows("SELECT id FROM wholesale_suppliers WHERE enabled=1")
            for supplier in suppliers:
                sid = supplier["id"]
                try:
                    await self.s.sync(sid)
                    synced += 1
                except Exception as exc:
                    failed += 1
                    logger.warning("Catalog sync failed for supplier %s (%s)", sid, type(exc).__name__)
                    try:
                        await self.s.write(
                            "UPDATE wholesale_suppliers SET last_error=? WHERE id=?",
                            ("Catalog sync failed. Check the connection and API key.", sid),
                        )
                    except Exception:
                        logger.warning("Could not record sync status for supplier %s", sid)
        return synced, failed

    async def worker(self, interval=300):
        while True:
            try:
                await self.scan_all_suppliers()
            except Exception as exc:
                logger.warning("Catalog monitor unavailable (%s)", type(exc).__name__)
            await asyncio.sleep(interval)
