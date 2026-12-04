from __future__ import annotations

from typing import Any

from ..db import add_sales_hold, get_resell_department


MONEY_EPSILON = 0.000001


async def get_hold_payload(state_data: dict[str, Any], account_count: int) -> dict[str, Any]:
    """Calculate the pending payout for a successfully accepted resell batch."""
    department_id = int(state_data.get("resell_department_id") or 0)
    department = await get_resell_department(department_id) if department_id else None
    unit_price = float(department["purchase_price"] or 0.0) if department else 0.0
    clean_count = max(0, int(account_count or 0))
    hold_amount = round(clean_count * unit_price, 8)
    if abs(hold_amount) < MONEY_EPSILON:
        hold_amount = 0.0
    return {
        "department_id": department_id or None,
        "department_title": str(department["title"] or "") if department else "",
        "account_count": clean_count,
        "unit_price": unit_price,
        "hold_amount": hold_amount,
    }


async def register_hold(seller_id: int, storage_name: str, hold_amount: float, account_count: int) -> None:
    """Add the calculated amount to sales hold after archive storage succeeds."""
    if hold_amount <= MONEY_EPSILON:
        return
    await add_sales_hold(
        seller_id,
        hold_amount,
        kind="resell_hold",
        note=f"Resell archive {storage_name}: {account_count} account(s)",
    )