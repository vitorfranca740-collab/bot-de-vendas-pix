"""Cálculo das métricas do /dashboard (função pura, fácil de testar)."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from utils.formatting import parse_dt, to_decimal, utcnow

WINDOWS: dict[str, timedelta] = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def compute_sales_summary(
    paid_orders: Iterable[dict[str, Any]], now: datetime | None = None
) -> dict[str, Any]:
    """Resume pedidos PAGOS em 24h / 7d / 30d / total + ranking de produtos (30d)."""
    now = now or utcnow()
    summary: dict[str, Any] = {
        key: {"count": 0, "revenue": Decimal("0")} for key in (*WINDOWS.keys(), "total")
    }
    ranking: dict[str, dict[str, Any]] = defaultdict(lambda: {"count": 0, "revenue": Decimal("0")})

    for order in paid_orders:
        amount = to_decimal(order.get("amount"))
        paid_at = parse_dt(order.get("paid_at"))

        summary["total"]["count"] += 1
        summary["total"]["revenue"] += amount

        if paid_at is None:
            continue
        for key, delta in WINDOWS.items():
            if paid_at >= now - delta:
                summary[key]["count"] += 1
                summary[key]["revenue"] += amount
        if paid_at >= now - WINDOWS["30d"]:
            name = order.get("product_name") or "—"
            ranking[name]["count"] += 1
            ranking[name]["revenue"] += amount

    summary["top_products"] = sorted(
        ({"name": n, **v} for n, v in ranking.items()),
        key=lambda item: (item["count"], item["revenue"]),
        reverse=True,
    )[:5]
    total_count = summary["total"]["count"]
    summary["average_ticket"] = (
        summary["total"]["revenue"] / total_count if total_count else Decimal("0")
    )
    return summary
