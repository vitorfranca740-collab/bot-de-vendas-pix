"""Regras de cupom de desconto (funções puras, fáceis de testar).

Um cupom é uma linha da tabela `coupons`:
    code, kind ('percent' | 'fixed'), value, max_uses, used_count, expires_at, product_id, is_active
"""
from __future__ import annotations

import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from utils.formatting import parse_dt, to_decimal, utcnow

MIN_FINAL_PRICE = Decimal("1.00")  # o Pix/pedido não aceita valor zerado
MAX_PERCENT = Decimal("90")
CODE_RE = re.compile(r"^[A-Z0-9_-]{3,24}$")


def normalize_code(raw: str | None) -> str:
    return (raw or "").strip().upper()


def is_valid_code(code: str) -> bool:
    return bool(CODE_RE.fullmatch(code))


def check_coupon(
    coupon: dict[str, Any] | None, product_id: str | None, now: datetime | None = None
) -> str | None:
    """Retorna None se o cupom vale, ou a mensagem do motivo de não valer."""
    now = now or utcnow()
    if coupon is None:
        return "Cupom não encontrado. Confira o código."
    if not coupon.get("is_active"):
        return "Este cupom está desativado."
    expires = parse_dt(coupon.get("expires_at"))
    if expires is not None and expires <= now:
        return "Este cupom expirou."
    max_uses = coupon.get("max_uses")
    if max_uses is not None and int(coupon.get("used_count") or 0) >= int(max_uses):
        return "Este cupom já atingiu o limite de usos."
    only = coupon.get("product_id")
    if only and product_id and only != product_id:
        return "Este cupom não vale para este produto."
    return None


def apply_discount(price: Any, coupon: dict[str, Any]) -> tuple[Decimal, Decimal]:
    """Retorna (preço final, desconto). Nunca deixa o valor final abaixo de R$ 1,00."""
    price = to_decimal(price).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    value = to_decimal(coupon.get("value"))
    if coupon.get("kind") == "percent":
        value = min(value, MAX_PERCENT)
        discount = (price * value / Decimal("100")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    else:
        discount = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    discount = max(Decimal("0"), min(discount, price - MIN_FINAL_PRICE))
    if price <= MIN_FINAL_PRICE:
        discount = Decimal("0")
    return price - discount, discount


def describe(coupon: dict[str, Any]) -> str:
    value = to_decimal(coupon.get("value"))
    if coupon.get("kind") == "percent":
        return f"{value.normalize():f}% de desconto"
    return f"R$ {value:.2f} de desconto".replace(".", ",")
