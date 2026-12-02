"""/meus-pedidos: histórico do cliente e botão para rever a entrega (link/chave) de pedidos pagos."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from database.supabase_client import DatabaseError
from utils.embeds import STATUS_LABELS, brand_embed, delivery_embed
from utils.formatting import discord_ts, is_http_url, money, truncate
from utils.responses import reply

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.my_orders")


def my_orders_embed(bot: "WhiteLabelBot", orders: list[dict[str, Any]]) -> discord.Embed:
    embed = brand_embed(bot.cfg, title="📦 Meus pedidos", description="Seus últimos pedidos nesta loja.")
    for o in orders:
        extra = f" • cupom `{o['coupon_code']}`" if o.get("coupon_code") else ""
        embed.add_field(
            name=f"#{o['order_number']} — {truncate(o['product_name'], 60)}",
            value=f"{STATUS_LABELS.get(o['status'], o['status'])} • **{money(o['amount'])}**{extra}\n{discord_ts(o.get('created_at'))}",
            inline=False,
        )
    return embed


class DeliverySelect(discord.ui.Select):
    def __init__(self, bot: "WhiteLabelBot", paid: list[dict[str, Any]]) -> None:
        options = [
            discord.SelectOption(label=truncate(f"#{o['order_number']} — {o['product_name']}", 100), value=o["id"])
            for o in paid[:25]
        ]
        super().__init__(placeholder="Rever a entrega de um pedido pago…", options=options)
        self.bot = bot

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            order = await self.bot.db.get_order(self.values[0])
            if order is None or order["user_id"] != str(interaction.user.id) or order["status"] != "paid":
                await interaction.followup.send("Pedido não encontrado.", ephemeral=True)
                return
            product = await self.bot.db.get_product(order.get("product_id"))
            if product is None:
                await interaction.followup.send("O produto deste pedido não existe mais. Fale com a equipe.", ephemeral=True)
                return
            key_row = await self.bot.db.get_key_for_order(order["id"]) if product.get("requires_key") else None
        except DatabaseError:
            await interaction.followup.send("⚠️ Banco de dados indisponível. Tente novamente.", ephemeral=True)
            return
        view = discord.ui.View()
        if is_http_url(product.get("delivery_url")):
            view.add_item(discord.ui.Button(label="Acessar produto", emoji="🔗", url=product["delivery_url"].strip()))
        await interaction.followup.send(
            embed=delivery_embed(self.bot.cfg, order, product, key_row["key_value"] if key_row else None),
            view=view,
            ephemeral=True,
        )


class MyOrdersView(discord.ui.View):
    def __init__(self, bot: "WhiteLabelBot", orders: list[dict[str, Any]], owner_id: int) -> None:
        super().__init__(timeout=300)
        self.owner_id = owner_id
        paid = [o for o in orders if o["status"] == "paid"]
        if paid:
            self.add_item(DeliverySelect(bot, paid))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await reply(interaction, "Estes são os pedidos de outra pessoa. Use `/meus-pedidos`.")
            return False
        return True
