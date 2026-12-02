"""Construção de todos os embeds. A identidade visual vem sempre do `cfg` (White-Label)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord

from utils.formatting import discord_ts, money, truncate

if TYPE_CHECKING:
    from config import Settings

STATUS_LABELS = {
    "pending": "🟡 Pendente",
    "paid": "🟢 Pago",
    "cancelled": "🔴 Cancelado",
}
DELIVERY_LABELS = {
    "pending": "⏳ Aguardando",
    "delivered": "✅ Entregue",
    "failed": "⚠️ Falhou",
}


def brand_embed(
    cfg: "Settings",
    title: str | None = None,
    description: str | None = None,
    *,
    color: int | None = None,
    footer_extra: str | None = None,
) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=color or cfg.brand_color)
    footer = f"{footer_extra} • {cfg.brand_footer}" if footer_extra else cfg.brand_footer
    embed.set_footer(text=truncate(footer, 2000), icon_url=cfg.brand_logo_url)
    return embed


def product_embed(cfg: "Settings", product: dict[str, Any], page: int, total: int) -> discord.Embed:
    embed = brand_embed(
        cfg,
        title=f"🛍️ {product['name']}",
        description=truncate(product.get("description") or "Sem descrição.", 1800),
        footer_extra=f"Item {page + 1}/{total}",
    )
    embed.add_field(name="💰 Preço", value=f"**{money(product['price'])}**", inline=True)
    embed.add_field(name="🏷️ Versão", value=product.get("version") or "—", inline=True)
    embed.add_field(name="📜 Licença", value=product.get("license_type") or "—", inline=True)
    embed.set_author(name=f"{cfg.brand_name} • Catálogo", icon_url=cfg.brand_logo_url)
    if cfg.brand_logo_url:
        embed.set_thumbnail(url=cfg.brand_logo_url)
    if product.get("image_url"):
        embed.set_image(url=product["image_url"])
    elif cfg.brand_banner_url:
        embed.set_image(url=cfg.brand_banner_url)
    return embed


def order_embed(
    cfg: "Settings", order: dict[str, Any], index: int | None = None, total: int | None = None
) -> discord.Embed:
    status = order.get("status", "pending")
    color = {"pending": 0xF1C40F, "paid": 0x2ECC71, "cancelled": 0xE74C3C}.get(status, cfg.brand_color)
    embed = brand_embed(
        cfg,
        title=f"📦 Pedido #{order['order_number']}",
        color=color,
        footer_extra=f"Pedido {index + 1}/{total}" if index is not None and total else None,
    )
    embed.add_field(name="👤 Comprador", value=f"<@{order['user_id']}>\n`{order.get('user_name') or '—'}`", inline=True)
    embed.add_field(name="🛍️ Produto", value=truncate(order.get("product_name"), 200), inline=True)
    embed.add_field(name="💰 Valor", value=f"**{money(order['amount'])}**", inline=True)
    embed.add_field(name="📌 Status", value=STATUS_LABELS.get(status, status), inline=True)
    embed.add_field(name="🕒 Criado", value=discord_ts(order.get("created_at")), inline=True)
    channel_id = order.get("channel_id")
    embed.add_field(name="💬 Canal", value=f"<#{channel_id}>" if channel_id else "—", inline=True)

    if status == "paid":
        embed.add_field(name="✅ Pago", value=discord_ts(order.get("paid_at")), inline=True)
        embed.add_field(
            name="👮 Confirmado por",
            value=order.get("confirmed_by_name") or "—",
            inline=True,
        )
        delivery = DELIVERY_LABELS.get(order.get("delivery_status", "pending"), "—")
        if order.get("delivery_error"):
            delivery += f"\n`{truncate(order['delivery_error'], 150)}`"
        embed.add_field(name="📬 Entrega", value=delivery, inline=True)
    if status == "cancelled":
        embed.add_field(name="🛑 Cancelado", value=discord_ts(order.get("cancelled_at")), inline=True)
        embed.add_field(name="📝 Motivo", value=truncate(order.get("cancel_reason") or "—", 300), inline=False)
    if order.get("txid"):
        embed.add_field(name="🔖 TXID", value=f"`{order['txid']}`", inline=False)
    return embed


def order_welcome_embed(cfg: "Settings", order: dict[str, Any], product: dict[str, Any]) -> discord.Embed:
    embed = brand_embed(
        cfg,
        title=f"🧾 Pedido #{order['order_number']} criado",
        description=(
            f"Olá, <@{order['user_id']}>! Este canal é **privado**: só você e a equipe veem.\n\n"
            f"{cfg.brand_support_text}"
        ),
    )
    embed.add_field(name="🛍️ Produto", value=f"**{product['name']}**", inline=False)
    embed.add_field(name="💰 Valor", value=f"**{money(order['amount'])}**", inline=True)
    embed.add_field(name="🏷️ Versão", value=product.get("version") or "—", inline=True)
    embed.add_field(name="📜 Licença", value=product.get("license_type") or "—", inline=True)
    if cfg.brand_logo_url:
        embed.set_thumbnail(url=cfg.brand_logo_url)
    return embed


def pix_embed(cfg: "Settings", order: dict[str, Any], with_qr: bool, automatic: bool = False) -> discord.Embed:
    step3 = (
        "**3.** Pronto! O pagamento é **confirmado sozinho em até ~1 minuto** e a entrega aparece aqui. "
        "Se demorar, toque em **🔄 Verificar pagamento**.\n\n"
        if automatic
        else "**3.** Envie o comprovante aqui e toque em **✅ Já paguei**.\n\n"
    )
    embed = brand_embed(
        cfg,
        title="💳 Pagamento via Pix",
        description=(
            f"Valor exato: **{money(order['amount'])}**\n\n"
            "**1.** Abra o app do seu banco e escolha **Pix Copia e Cola**"
            + (" (ou leia o QR Code abaixo)" if with_qr else "")
            + ".\n**2.** Cole o código, confira o valor e o recebedor e pague.\n"
            + step3
            + f"```{order['pix_payload']}```"
            "No celular, toque em **📋 Copiar Pix** para receber o código em texto puro."
        ),
        color=0x2ECC71,
    )
    embed.add_field(name="🔖 Identificador", value=f"`{order.get('txid')}`", inline=True)
    embed.add_field(name="⏳ Validade do pedido", value="Expira automaticamente se não for pago", inline=True)
    if with_qr:
        embed.set_image(url="attachment://pix_qrcode.png")
    return embed


def delivery_embed(
    cfg: "Settings", order: dict[str, Any], product: dict[str, Any], key: str | None
) -> discord.Embed:
    embed = brand_embed(
        cfg,
        title="🎉 Pagamento confirmado!",
        description=(
            f"Obrigado pela compra, <@{order['user_id']}>! Seu acesso ao "
            f"**{product['name']}** está liberado abaixo."
        ),
        color=0x2ECC71,
    )
    embed.add_field(name="🏷️ Versão", value=product.get("version") or "—", inline=True)
    embed.add_field(name="📜 Licença", value=product.get("license_type") or "—", inline=True)
    embed.add_field(name="📦 Pedido", value=f"#{order['order_number']}", inline=True)
    if product.get("delivery_url"):
        embed.add_field(name="🔗 Acesso", value=truncate(product["delivery_url"], 1000), inline=False)
    if key:
        embed.add_field(name="🔑 Sua chave de licença", value=f"```{truncate(key, 900)}```", inline=False)
    if product.get("delivery_instructions"):
        embed.add_field(
            name="📘 Instruções", value=truncate(product["delivery_instructions"], 1000), inline=False
        )
    embed.add_field(
        name="💡 Importante",
        value="Guarde este canal: o acesso fica salvo aqui. Qualquer dúvida, chame a equipe.",
        inline=False,
    )
    if cfg.brand_logo_url:
        embed.set_thumbnail(url=cfg.brand_logo_url)
    return embed
