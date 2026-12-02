"""Pagamento automático: cria o Pix no Mercado Pago e confirma o pedido sozinho quando ele é pago.

Funciona por consulta periódica (polling), sem webhook. Se `MP_ACCESS_TOKEN` não estiver no .env,
nada disso é usado e o bot continua no modo manual (Pix estático + confirmação pela equipe).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from database.supabase_client import DatabaseError
from services.log_service import log_event
from services.mercadopago import MercadoPagoClient, MercadoPagoError, clamp_expiration, pick_approved
from services.pix_generator import build_pix_payload, build_txid
from services.qr_service import make_qr_png
from utils.formatting import money

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.payments")


@dataclass
class Prepared:
    provider: str  # 'mercadopago' | 'manual'
    txid: str
    payload: str
    qr_png: bytes | None
    mp_payment_id: str | None = None


class PaymentService:
    def __init__(self, bot: "WhiteLabelBot") -> None:
        self.bot = bot
        cfg = bot.cfg
        self.mp: MercadoPagoClient | None = (
            MercadoPagoClient(cfg.mp_access_token, cfg.mp_payer_email) if cfg.mp_access_token else None
        )
        self._late_alerted: set[str] = set()

    @property
    def automatic(self) -> bool:
        return self.mp is not None

    # ------------------------------------------------------------------ #
    # Criar a cobrança do pedido
    # ------------------------------------------------------------------ #
    async def prepare(self, order: dict[str, Any], amount: Decimal, product_name: str, user_id: int) -> Prepared:
        cfg = self.bot.cfg
        if self.mp is not None:
            try:
                charge = await self.mp.create_pix(
                    order_id=order["id"],
                    order_number=order["order_number"],
                    amount=amount,
                    description=f"{cfg.brand_name} - {product_name}",
                    expires_at=clamp_expiration(cfg.order_expire_hours),
                )
                return Prepared(
                    "mercadopago",
                    f"MP{charge.payment_id}"[:25],
                    charge.qr_code,
                    charge.qr_png or make_qr_png(charge.qr_code),
                    charge.payment_id,
                )
            except MercadoPagoError as exc:
                if not cfg.pix_key:
                    raise
                await log_event(
                    self.bot,
                    "error",
                    f"Mercado Pago falhou ao criar o Pix do pedido #{order['order_number']} ({exc}). "
                    "Usei o Pix manual como reserva: confirme esse pedido na mão em `/pedidos`.",
                    order=order,
                    level=logging.WARNING,
                )
        txid = build_txid(order["order_number"], user_id, cfg.pix_txid_prefix)
        payload = build_pix_payload(
            key=cfg.pix_key,
            receiver_name=cfg.pix_receiver_name,
            receiver_city=cfg.pix_receiver_city,
            amount=amount,
            txid=txid,
        )
        return Prepared("manual", txid, payload, make_qr_png(payload))

    async def checkout_link(self, order: dict[str, Any]) -> str:
        """Link do Mercado Pago para pagar com cartão ou boleto (além do Pix)."""
        if self.mp is None:
            raise MercadoPagoError("Pagamento por cartão/boleto não está ativado.")
        return await self.mp.create_checkout_link(
            order_id=order["id"],
            title=f"{self.bot.cfg.brand_name} - {order['product_name']}",
            amount=order["amount"],
            expires_at=clamp_expiration(self.bot.cfg.order_expire_hours),
        )

    # ------------------------------------------------------------------ #
    # Conferir pagamentos
    # ------------------------------------------------------------------ #
    async def check_order(self, order: dict[str, Any]) -> bool:
        """Confere um pedido pendente no Mercado Pago. True se encontrou pagamento aprovado e confirmou."""
        if self.mp is None or order.get("payment_provider") != "mercadopago":
            return False
        payments = await self.mp.find_payments(order["id"])
        approved = pick_approved(payments, order["amount"])
        if approved is None:
            return False
        result = await self.bot.order_service.confirm_order(
            order["id"],
            "mercadopago",
            "Mercado Pago (automático)",
            extra={"mp_payment_id": str(approved.get("id"))},
        )
        log.info("Pedido #%s confirmado pelo Mercado Pago (%s).", order["order_number"], result.ok)
        return result.ok or (result.order or {}).get("status") == "paid"

    async def sync_pending(self) -> int:
        """Roda a cada poucos segundos: confirma o que foi pago e avisa de pagamentos tardios."""
        if self.mp is None:
            return 0
        confirmed = 0
        try:
            pending = await self.bot.db.list_pending_mp_orders()
        except DatabaseError:
            return 0
        for order in pending:
            try:
                if await self.check_order(order):
                    confirmed += 1
            except MercadoPagoError as exc:
                log.warning("Mercado Pago indisponível ao conferir o pedido #%s: %s", order["order_number"], exc)
                break  # se o serviço caiu, não adianta insistir nos demais agora
            except DatabaseError:
                break
        await self._alert_late_payments()
        return confirmed

    async def _alert_late_payments(self) -> None:
        """Pedido já cancelado/expirado que recebeu pagamento: avisa a equipe (1 vez) para reembolsar/reativar."""
        try:
            cancelled = await self.bot.db.list_recent_cancelled_mp_orders()
        except DatabaseError:
            return
        for order in cancelled:
            if order["id"] in self._late_alerted or order.get("late_alerted_at"):
                continue
            try:
                approved = pick_approved(await self.mp.find_payments(order["id"]), order["amount"])  # type: ignore[union-attr]
            except MercadoPagoError:
                return
            if approved is None:
                continue
            self._late_alerted.add(order["id"])
            try:
                from utils.formatting import utcnow_iso

                await self.bot.db.update_order(order["id"], {"late_alerted_at": utcnow_iso(), "mp_payment_id": str(approved.get("id"))})
            except DatabaseError:
                pass
            await log_event(
                self.bot,
                "error",
                f"💸 O pedido **#{order['order_number']}** ({money(order['amount'])}) estava cancelado/expirado, "
                f"mas o cliente <@{order['user_id']}> PAGOU (Mercado Pago #{approved.get('id')}). "
                "Reembolse no painel do Mercado Pago ou entregue manualmente.",
                order=order,
                level=logging.WARNING,
            )
