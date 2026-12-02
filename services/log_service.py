"""Registro de eventos: console + tabela event_logs + canal de logs do Discord (opcional)."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from utils.formatting import truncate

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.events")

EVENT_STYLE = {
    "order_created": ("🆕 Novo pedido", 0x3498DB),
    "payment_confirmed": ("✅ Pagamento confirmado", 0x2ECC71),
    "delivery_sent": ("📬 Entrega enviada", 0x2ECC71),
    "delivery_failed": ("⚠️ Falha na entrega", 0xE67E22),
    "order_cancelled": ("🛑 Pedido cancelado", 0xE74C3C),
    "order_expired": ("⌛ Pedido expirado", 0x95A5A6),
    "order_closed": ("🗂️ Pedido encerrado", 0x95A5A6),
    "catalog_changed": ("🛠️ Catálogo alterado", 0x9B59B6),
    "abuse_blocked": ("⛔ Cliente bloqueado", 0xE67E22),
    "role_granted": ("🎖️ Cargo concedido", 0x9B59B6),
    "coupon_changed": ("🏷️ Cupom alterado", 0x9B59B6),
    "review": ("⭐ Nova avaliação", 0xF1C40F),
    "error": ("❌ Erro", 0xE74C3C),
}


async def log_event(
    bot: "WhiteLabelBot",
    event_type: str,
    message: str,
    *,
    order: dict[str, Any] | None = None,
    level: int = logging.INFO,
) -> None:
    """Nunca levanta exceção: log é acessório e não pode derrubar o fluxo principal."""
    try:
        log.log(level, "[%s] %s", event_type, message)

        try:
            await bot.db.insert_event_log(
                event_type,
                message,
                order_id=order["id"] if order else None,
                metadata={"order_number": order.get("order_number")} if order else {},
            )
        except Exception:  # noqa: BLE001 - já registrado na camada de banco
            pass

        channel_id = bot.cfg.logs_channel_id
        if not channel_id:
            return
        channel = bot.get_channel(channel_id)
        if not isinstance(channel, discord.abc.Messageable):
            return
        title, color = EVENT_STYLE.get(event_type, (event_type, bot.cfg.brand_color))
        embed = discord.Embed(title=title, description=truncate(message, 3500), color=color)
        embed.timestamp = discord.utils.utcnow()
        if order:
            embed.set_footer(text=f"Pedido #{order.get('order_number')}")
        await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except Exception:  # noqa: BLE001
        log.warning("Falha ao registrar evento %s", event_type, exc_info=True)
