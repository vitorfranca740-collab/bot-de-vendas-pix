"""Avaliação do cliente (⭐ 1 a 5) depois da entrega. View persistente: funciona após reiniciar o bot."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import discord

from database.supabase_client import DatabaseError
from services.log_service import log_event
from utils.embeds import brand_embed
from utils.formatting import truncate
from utils.responses import reply

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.rating")


class RatingModal(discord.ui.Modal, title="Sua avaliação"):
    comment = discord.ui.TextInput(
        label="Quer deixar um comentário? (opcional)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=500,
        placeholder="O que você achou do produto e do atendimento?",
    )

    def __init__(self, bot: "WhiteLabelBot", rating: int, message: discord.Message | None) -> None:
        super().__init__(timeout=300)
        self.bot = bot
        self.rating = rating
        self.message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            order = await self.bot.db.get_order_by_channel(str(interaction.channel_id))
            if order is None or order["status"] != "paid":
                await interaction.followup.send("Só é possível avaliar um pedido pago.", ephemeral=True)
                return
            if str(interaction.user.id) != order["user_id"]:
                await interaction.followup.send("Só quem comprou pode avaliar este pedido.", ephemeral=True)
                return
            text = str(self.comment.value or "").strip() or None
            await self.bot.db.upsert_review(
                {
                    "order_id": order["id"],
                    "product_id": order.get("product_id"),
                    "user_id": order["user_id"],
                    "rating": self.rating,
                    "comment": text,
                }
            )
        except DatabaseError:
            await interaction.followup.send("⚠️ Não consegui salvar agora. Tente novamente em instantes.", ephemeral=True)
            return

        await interaction.followup.send(f"Obrigado pela nota {'⭐' * self.rating}! 💜", ephemeral=True)
        if self.message is not None:
            try:
                await self.message.edit(
                    embed=brand_embed(self.bot.cfg, title="⭐ Avaliação registrada", description=f"{'⭐' * self.rating}  Obrigado!"),
                    view=None,
                )
            except discord.HTTPException:
                pass
        await log_event(
            self.bot,
            "review",
            f"{interaction.user.mention} avaliou **{order['product_name']}** com {'⭐' * self.rating}"
            + (f"\n> {truncate(text, 400)}" if text else ""),
            order=order,
        )
        channel_id = self.bot.cfg.reviews_channel_id
        target = self.bot.get_channel(channel_id) if channel_id else None
        if isinstance(target, discord.abc.Messageable):
            embed = brand_embed(
                self.bot.cfg,
                title=f"{'⭐' * self.rating} {truncate(order['product_name'], 200)}",
                description=truncate(text, 1500) if text else "*Sem comentário.*",
            )
            embed.set_author(name=interaction.user.display_name, icon_url=interaction.user.display_avatar.url)
            try:
                await target.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                log.warning("Não consegui postar a avaliação no canal de avaliações.", exc_info=True)


class RatingView(discord.ui.View):
    def __init__(self, bot: "WhiteLabelBot") -> None:
        super().__init__(timeout=None)
        self.bot = bot

    async def _rate(self, interaction: discord.Interaction, rating: int) -> None:
        order = await self.bot.db.get_order_by_channel(str(interaction.channel_id))
        if order is None or str(interaction.user.id) != order["user_id"]:
            await reply(interaction, "Só quem comprou pode avaliar este pedido.")
            return
        await interaction.response.send_modal(RatingModal(self.bot, rating, interaction.message))

    @discord.ui.button(label="1", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="wl:rate:1")
    async def r1(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._rate(interaction, 1)

    @discord.ui.button(label="2", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="wl:rate:2")
    async def r2(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._rate(interaction, 2)

    @discord.ui.button(label="3", emoji="⭐", style=discord.ButtonStyle.secondary, custom_id="wl:rate:3")
    async def r3(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._rate(interaction, 3)

    @discord.ui.button(label="4", emoji="⭐", style=discord.ButtonStyle.primary, custom_id="wl:rate:4")
    async def r4(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._rate(interaction, 4)

    @discord.ui.button(label="5", emoji="⭐", style=discord.ButtonStyle.success, custom_id="wl:rate:5")
    async def r5(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await self._rate(interaction, 5)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Erro na avaliação (%s)", item, exc_info=error)
        await reply(interaction, "⚠️ Não consegui registrar agora. Tente de novo em instantes.")
