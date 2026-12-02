"""Cog da loja: /comprar (catálogo paginado) + tarefa de expiração de pedidos."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord
from discord import app_commands
from discord.ext import commands, tasks

from database.supabase_client import DatabaseError
from utils.embeds import brand_embed
from utils.responses import reply
from services.coupon_service import is_valid_code, normalize_code
from views.catalog_view import CatalogView
from views.my_orders_view import MyOrdersView, my_orders_embed

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.store")


class CouponModal(discord.ui.Modal, title="Cupom de desconto"):
    code = discord.ui.TextInput(label="Código do cupom", max_length=24, placeholder="EX: BEMVINDO10")

    def __init__(self, store: "StoreCog", product: dict[str, Any]) -> None:
        super().__init__(timeout=300)
        self.store = store
        self.product = product

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        code = normalize_code(str(self.code.value))
        if not is_valid_code(code):
            await interaction.followup.send("Código inválido. Use só letras, números, - e _.", ephemeral=True)
            return
        await self.store.finish_buy(interaction, self.product, code)


class CouponChoiceView(discord.ui.View):
    """Aparece só se a loja tiver cupons ativos: finalizar direto ou aplicar um cupom."""

    def __init__(self, store: "StoreCog", product: dict[str, Any], owner_id: int) -> None:
        super().__init__(timeout=120)
        self.store = store
        self.product = product
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    @discord.ui.button(label="Tenho um cupom", emoji="🏷️", style=discord.ButtonStyle.primary)
    async def with_coupon(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.send_modal(CouponModal(self.store, self.product))
        self.stop()

    @discord.ui.button(label="Continuar sem cupom", emoji="🛒", style=discord.ButtonStyle.success)
    async def without(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        self.stop()
        await self.store.finish_buy(interaction, self.product, None)


class StoreCog(commands.Cog):
    def __init__(self, bot: "WhiteLabelBot") -> None:
        self.bot = bot

    async def cog_load(self) -> None:
        self.expire_loop.start()

    async def cog_unload(self) -> None:
        self.expire_loop.cancel()

    # ------------------------------------------------------------------ #
    # /comprar
    # ------------------------------------------------------------------ #
    @app_commands.command(name="comprar", description="Abre o catálogo de templates e sistemas.")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
    async def comprar(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            products = await self.bot.db.list_products(active_only=True)
        except DatabaseError:
            await interaction.followup.send("⚠️ Não consegui carregar o catálogo agora. Tente novamente em instantes.")
            return

        if not products:
            await interaction.followup.send(
                embed=brand_embed(
                    self.bot.cfg,
                    title="🛍️ Catálogo vazio",
                    description="Ainda não há itens disponíveis. Volte em breve!",
                )
            )
            return

        view = CatalogView(self.bot, products, interaction.user.id, self._handle_buy)
        view.message_interaction = interaction
        await interaction.followup.send(embed=view.embed(), view=view)

    async def _handle_buy(self, interaction: discord.Interaction, product: dict[str, Any]) -> None:
        """Chamado pelo botão 🛒. A interação já foi 'deferida' pelo botão."""
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.followup.send("Use a loja dentro do servidor.", ephemeral=True)
            return

        # Recarrega o produto: o preço/ativação pode ter mudado desde que o catálogo abriu.
        try:
            fresh = await self.bot.db.get_product(product["id"])
        except DatabaseError:
            await interaction.followup.send("⚠️ Banco de dados indisponível. Tente novamente.", ephemeral=True)
            return
        if fresh is None or not fresh.get("is_active"):
            await interaction.followup.send("Este item não está mais disponível. Abra `/comprar` novamente.", ephemeral=True)
            return

        try:
            has_coupons = any(c.get("is_active") for c in await self.bot.db.list_coupons())
        except DatabaseError:
            has_coupons = False
        if has_coupons:
            await interaction.followup.send(
                f"**{fresh['name']}** — tem um cupom de desconto?",
                view=CouponChoiceView(self, fresh, member.id),
                ephemeral=True,
            )
            return
        await self.finish_buy(interaction, fresh, None)

    async def finish_buy(self, interaction: discord.Interaction, product: dict[str, Any], coupon_code: str | None) -> None:
        guild = interaction.guild
        member = interaction.user
        if guild is None or not isinstance(member, discord.Member):
            await interaction.followup.send("Use a loja dentro do servidor.", ephemeral=True)
            return
        result = await self.bot.order_service.create_order(guild, member, product, coupon_code=coupon_code)
        await interaction.followup.send(result.message, ephemeral=True)

    # ------------------------------------------------------------------ #
    # /meus-pedidos
    # ------------------------------------------------------------------ #
    @app_commands.command(name="meus-pedidos", description="Veja seus pedidos e reveja a entrega dos que já pagou.")
    @app_commands.guild_only()
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
    async def meus_pedidos(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            orders = await self.bot.db.list_orders_for_user(str(interaction.user.id), str(interaction.guild_id), 10)
        except DatabaseError:
            await interaction.followup.send("⚠️ Não consegui carregar agora. Tente novamente em instantes.")
            return
        if not orders:
            await interaction.followup.send("Você ainda não tem pedidos. Use `/comprar` para começar! 🛍️")
            return
        await interaction.followup.send(
            embed=my_orders_embed(self.bot, orders), view=MyOrdersView(self.bot, orders, interaction.user.id)
        )

    # ------------------------------------------------------------------ #
    # Expiração automática de pedidos pendentes
    # ------------------------------------------------------------------ #
    @tasks.loop(minutes=10)
    async def expire_loop(self) -> None:
        try:
            expired = await self.bot.order_service.expire_pending()
            if expired:
                log.info("%s pedido(s) expirado(s).", expired)
        except Exception:  # noqa: BLE001 - a tarefa nunca pode morrer por um erro isolado
            log.exception("Falha na tarefa de expiração de pedidos")

    @expire_loop.before_loop
    async def _before_expire(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: "WhiteLabelBot") -> None:
    await bot.add_cog(StoreCog(bot))
