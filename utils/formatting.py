"""Funções puras de formatação (moeda, datas, textos, URLs)."""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any


def to_decimal(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:  # noqa: BLE001 - valor inesperado vira zero
        return Decimal("0")


def money(value: Any) -> str:
    """1234.5 -> 'R$ 1.234,50'."""
    d = to_decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    s = f"{d:,.2f}"  # 1,234.50
    return "R$ " + s.replace(",", "§").replace(".", ",").replace("§", ".")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def utcnow_iso() -> str:
    return utcnow().isoformat()


def parse_dt(value: Any) -> datetime | None:
    """Converte string ISO do Postgres/Supabase em datetime com timezone UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def discord_ts(value: Any, style: str = "R") -> str:
    """Timestamp dinâmico do Discord (<t:...:R>). Retorna '—' se vazio."""
    dt = parse_dt(value)
    if dt is None:
        return "—"
    return f"<t:{int(dt.timestamp())}:{style}>"


def is_http_url(value: str | None) -> bool:
    return bool(value) and bool(re.match(r"^https?://[^\s]+$", value.strip(), re.IGNORECASE))


def slugify(text: str | None, max_len: int = 20) -> str:
    """Nome seguro para canal do Discord (a-z, 0-9, hífen)."""
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return (slug[:max_len].strip("-")) or "cliente"


def truncate(text: str | None, limit: int, suffix: str = "…") -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: max(0, limit - len(suffix))].rstrip() + suffix
