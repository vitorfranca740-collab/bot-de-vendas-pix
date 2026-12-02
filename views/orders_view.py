"""Painel administrativo de pedidos (/pedidos): paginação, filtro, confirmar, cancelar, reenviar."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import discord

from database.supabase_client import DatabaseError
from utils.checks import is_admin_member
from utils.embeds import brand_embed, order_embed
from utils.responses import reply

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.orders_view")

FILTERS = {
    "pending": ("Pendentes", "🟡"),
    "paid": ("Pagos", "🟢"),
    "cancelled": ("Cancelados", "🔴"),
    "all": ("Todos", "📋"),
}


class CancelReasonModal(discord.ui.Modal, title="Cancelar pedido"):
    reason = discord.ui.TextInput(
        label="Motivo (opcional)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=300,
        placeholder="Ex.: pagamento não identificado",
    )

    def __init__(self, panel: "OrdersView") -> None:
        super().__init__(timeout=300)
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        await self.panel.run_cancel(interaction, str(self.reason.value or ""))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.exception("Erro no modal de cancelamento", exc_info=error)
        await reply(interaction, "⚠️ Não consegui cancelar. Veja os logs do bot.")


class FilterSelect(discord.ui.Select):
    def __init__(self, current: str) -> None:
        options = [
            discord.SelectOption(label=label, value=value, emoji=emoji, default=value == current)
            for value, (label, emoji) in FILTERS.items()
        ]
        super().__init__(placeholder="Filtrar por status", options=options, row=2)

    async def callback(self, interaction: discord.Interaction) -> None:
        panel: OrdersView = self.view  # type: ignore[assignment]
        await interaction.response.defer()
        panel.status = self.values[0]
        panel.index = 0
        await panel.render(interaction)


class OrdersView(discord.ui.View):
    """Mostra 1 pedido por página (como no tutorial), com ações rápidas para a equipe."""

    def __init__(self, bot: "WhiteLabelBot", admin: discord.Member, status: str = "pending") -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.admin = admin
        self.status = status
        self.index = 0
        self.total = 0
        self.order: dict[str, Any] | None = None
        self.original: discord.Interaction | None = None
        self.filter_select = FilterSelect(status)
        self.add_item(self.filter_select)

    # -- dados ----------------------------------------------------------- #
    async def load(self) -> None:
        status = None if self.status == "all" else self.status
        self.total = await self.bot.db.count_orders(status)
        if self.total == 0:
            self.order = None
            self.index = 0
            return
        self.index = max(0, min(self.index, self.total - 1))
        rows = await self.bot.db.list_orders(
            status, limit=1, offset=self.index, ascending=(self.status == "pending")
        )
        self.order = rows[0] if rows else None

    def embed(self) -> discord.Embed:
        if self.order is None:
            label = FILTERS[self.status][0].lower()
            return brand_embed(
                self.bot.cfg,
                title="📭 Nenhum pedido",
                description=f"Não há pedidos **{label}** no momento.",
            )
        return order_embed(self.bot.cfg, self.order, self.index, self.total)

    def _sync(self) -> None:
        has_order = self.order is not None
        status = self.order["status"] if self.order else None
        self.prev_button.disabled = not has_order or self.index <= 0
        self.next_button.disabled = not has_order or self.index >= self.total - 1
        self.confirm_button.disabled = status != "pending"
        self.cancel_button.disabled = status != "pending"
        self.resend_button.disabled = status != "paid"
        for option in self.filter_select.options:
            option.default = option.value == self.status

    async def render(self, interaction: discord.Interaction) -> None:
        """Recarrega do banco e atualiza a mensagem (a interação já deve ter sido 'deferida')."""
        try:
            await self.load()
        except DatabaseError:
            await reply(interaction, "⚠️ Banco de dados indisponível. Tente novamente.")
            return
        self._sync()
        await interaction.edit_original_response(embed=self.embed(), view=self)

    # -- segurança ------------------------------------------------------- #
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_admin_member(interaction.user, self.bot.cfg):
            await reply(interaction, "Apenas a equipe administrativa pode usar este painel.")
            return False
        return True

    # -- navegação ------------------------------------------------------- #
    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.index -= 1
        await self.render(interaction)

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        self.index += 1
        await self.render(interaction)

    @discord.ui.button(emoji="🔄", style=discord.ButtonStyle.secondary, row=0)
    async def refresh_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        await self.render(interaction)

    # -- ações ----------------------------------------------------------- #
    @discord.ui.button(label="Confirmar Pagamento", emoji="✅", style=discord.ButtonStyle.success, row=1)
    async def confirm_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        # defer imediato + checagem de estado atômica no serviço = sem clique duplo.
        await interaction.response.defer()
        if self.order is None:
            return
        result = await self.bot.order_service.confirm_order(
            self.order["id"], interaction.user.id, interaction.user.display_name
        )
        await self.render(interaction)
        await interaction.followup.send(result.message, ephemeral=True)

    @discord.ui.button(label="Cancelar", emoji="❌", style=discord.ButtonStyle.danger, row=1)
    async def cancel_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        if self.order is None:
            await interaction.response.defer()
            return
        await interaction.response.send_modal(CancelReasonModal(self))

    @discord.ui.button(label="Reenviar entrega", emoji="🔁", style=discord.ButtonStyle.primary, row=1)
    async def resend_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        if self.order is None:
            return
        result = await self.bot.order_service.resend_delivery(self.order["id"], interaction.user.display_name)
        await self.render(interaction)
        await interaction.followup.send(result.message, ephemeral=True)

    async def run_cancel(self, interaction: discord.Interaction, reason: str) -> None:
        if self.order is None:
            return
        result = await self.bot.order_service.cancel_order(
            self.order["id"], interaction.user.id, interaction.user.display_name, reason
        )
        await self.render(interaction)
        await interaction.followup.send(result.message, ephemeral=True)

    # -- ciclo de vida --------------------------------------------------- #
    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True  # type: ignore[attr-defined]
        if self.original is not None:
            try:
                await self.original.edit_original_response(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Erro no painel de pedidos (%s)", item, exc_info=error)
        await reply(interaction, "⚠️ Erro inesperado no painel. Veja os logs do bot.")
