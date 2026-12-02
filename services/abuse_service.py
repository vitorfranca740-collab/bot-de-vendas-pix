"""Proteção contra abuso: quem abre pedido atrás de pedido sem pagar é bloqueado por um tempo."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable

from utils.formatting import parse_dt, utcnow


def count_abandoned(orders: Iterable[dict[str, Any]], user_id: str, since: datetime) -> int:
    """Conta pedidos do usuário cancelados por ele mesmo ou pelo sistema (expirados) desde `since`.

    Cancelamento feito pela equipe NÃO conta (não é culpa do cliente).
    """
    total = 0
    for order in orders:
        if order.get("status") != "cancelled":
            continue
        cancelled_by = str(order.get("cancelled_by") or "")
        if cancelled_by not in ("system", user_id):
            continue
        when = parse_dt(order.get("cancelled_at"))
        if when is not None and when >= since:
            total += 1
    return total


def blocked_until(
    orders: Iterable[dict[str, Any]], user_id: str, max_abandoned: int, window_hours: int, now: datetime | None = None
) -> datetime | None:
    """Se o usuário passou do limite, devolve até quando fica bloqueado; senão None."""
    if max_abandoned <= 0:
        return None
    now = now or utcnow()
    since = now - timedelta(hours=window_hours)
    relevant = [
        o for o in orders
        if o.get("status") == "cancelled" and str(o.get("cancelled_by") or "") in ("system", user_id)
        and (parse_dt(o.get("cancelled_at")) or since) >= since
    ]
    if len(relevant) < max_abandoned:
        return None
    last = max(parse_dt(o.get("cancelled_at")) for o in relevant)  # type: ignore[type-var]
    until = last + timedelta(hours=window_hours)
    return until if until > now else None
