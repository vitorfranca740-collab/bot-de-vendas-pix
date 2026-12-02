"""Cliente mínimo do Mercado Pago (Pix automático e link de pagamento com cartão/boleto).

Sem webhook: o bot CONSULTA os pagamentos a cada poucos segundos (ver payment_service.py), então não
precisa de endereço público. O token (MP_ACCESS_TOKEN) nunca é escrito em log.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

log = logging.getLogger("wl.mp")

API = "https://api.mercadopago.com"
BRT = timezone(timedelta(hours=-3))
TIMEOUT_SECONDS = 15


class MercadoPagoError(RuntimeError):
    """Falha ao falar com o Mercado Pago (a mensagem é segura para mostrar à equipe)."""


@dataclass
class PixCharge:
    payment_id: str
    qr_code: str  # Pix Copia e Cola
    qr_png: bytes | None
    ticket_url: str | None


# ---------------------------------------------------------------------- #
# Funções puras (testadas sem rede)
# ---------------------------------------------------------------------- #
def money_float(amount: Any) -> float:
    return float(Decimal(str(amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def format_expiration(dt: datetime) -> str:
    """Formato do Mercado Pago: 2026-12-02T18:00:00.000-03:00."""
    local = dt.astimezone(BRT)
    return local.strftime("%Y-%m-%dT%H:%M:%S.000") + "-03:00"


def clamp_expiration(hours: int, now: datetime | None = None) -> datetime:
    """Pix no Mercado Pago aceita de 30 minutos a 30 dias. Sem prazo configurado, usa 24 h."""
    now = now or datetime.now(timezone.utc)
    hours = 24 if hours <= 0 else hours
    delta = min(max(timedelta(hours=hours), timedelta(minutes=35)), timedelta(days=29))
    return now + delta


def parse_pix_response(data: dict[str, Any]) -> PixCharge:
    tx = (data.get("point_of_interaction") or {}).get("transaction_data") or {}
    code = tx.get("qr_code")
    if not data.get("id") or not code:
        raise MercadoPagoError("O Mercado Pago não devolveu o código Pix.")
    png: bytes | None = None
    raw = tx.get("qr_code_base64")
    if raw:
        try:
            png = base64.b64decode(raw)
        except ValueError:
            png = None
    return PixCharge(str(data["id"]), str(code), png, tx.get("ticket_url"))


def pick_approved(payments: list[dict[str, Any]], expected: Any) -> dict[str, Any] | None:
    """Primeiro pagamento APROVADO cujo valor cobre o pedido (tolerância de 1 centavo)."""
    need = Decimal(str(expected)) - Decimal("0.01")
    for pay in sorted(payments, key=lambda p: str(p.get("date_created") or "")):
        if pay.get("status") != "approved":
            continue
        try:
            paid = Decimal(str(pay.get("transaction_amount")))
        except Exception:  # noqa: BLE001
            continue
        if paid >= need:
            return pay
    return None


# ---------------------------------------------------------------------- #
# Cliente HTTP
# ---------------------------------------------------------------------- #
class MercadoPagoClient:
    def __init__(self, access_token: str, payer_email: str) -> None:
        self._token = access_token
        self.payer_email = payer_email

    async def _request(
        self, method: str, path: str, *, json: dict[str, Any] | None = None, params: dict[str, Any] | None = None, idempotent: bool = False
    ) -> dict[str, Any]:
        import aiohttp  # importado aqui para os testes puros não exigirem a biblioteca

        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        if idempotent:
            headers["X-Idempotency-Key"] = str(uuid.uuid4())
        last_error = "erro desconhecido"
        for attempt in range(2):
            try:
                timeout = aiohttp.ClientTimeout(total=TIMEOUT_SECONDS)
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.request(method, API + path, json=json, params=params, headers=headers) as resp:
                        body = await resp.json(content_type=None)
                        if resp.status < 300:
                            return body if isinstance(body, dict) else {"results": body}
                        detail = body.get("message") if isinstance(body, dict) else None
                        last_error = f"HTTP {resp.status}: {detail or 'sem detalhes'}"
                        if resp.status < 500:
                            break  # erro do pedido (token, dados): repetir não adianta
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_error = f"rede: {type(exc).__name__}"
            await asyncio.sleep(1.5)
        raise MercadoPagoError(f"Mercado Pago recusou ou não respondeu ({last_error}).")

    async def create_pix(self, *, order_id: str, order_number: int, amount: Any, description: str, expires_at: datetime) -> PixCharge:
        data = await self._request(
            "POST",
            "/v1/payments",
            idempotent=True,
            json={
                "transaction_amount": money_float(amount),
                "description": description[:200],
                "payment_method_id": "pix",
                "external_reference": order_id,
                "date_of_expiration": format_expiration(expires_at),
                "payer": {"email": self.payer_email},
            },
        )
        return parse_pix_response(data)

    async def create_checkout_link(self, *, order_id: str, title: str, amount: Any, expires_at: datetime) -> str:
        data = await self._request(
            "POST",
            "/checkout/preferences",
            json={
                "items": [{"title": title[:120], "quantity": 1, "currency_id": "BRL", "unit_price": money_float(amount)}],
                "external_reference": order_id,
                "payer": {"email": self.payer_email},
                "expires": True,
                "expiration_date_to": format_expiration(expires_at),
            },
        )
        link = data.get("init_point")
        if not link:
            raise MercadoPagoError("O Mercado Pago não devolveu o link de pagamento.")
        return str(link)

    async def find_payments(self, order_id: str) -> list[dict[str, Any]]:
        data = await self._request(
            "GET",
            "/v1/payments/search",
            params={"external_reference": order_id, "sort": "date_created", "criteria": "desc", "range": "date_created",
                    "begin_date": "NOW-7DAYS", "end_date": "NOW"},
        )
        results = data.get("results")
        return results if isinstance(results, list) else []
