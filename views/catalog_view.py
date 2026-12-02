"""Catálogo paginado do /comprar."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Awaitable, Callable

import discord

from utils.embeds import product_embed
from utils.responses import reply

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.catalog")

BuyCallback = Callable[[discord.Interaction, dict[str, Any]], Awaitable[None]]


class CatalogView(discord.ui.View):
    """Uma página por produto: ◀️ ▶️ para navegar e 🛒 para comprar."""

    def __init__(
        self,
        bot: "WhiteLabelBot",
        products: list[dict[str, Any]],
        owner_id: int,
        on_buy: BuyCallback,
        *,
        timeout: float = 600,
    ) -> None:
        super().__init__(timeout=timeout)
        self.bot = bot
        self.products = products
        self.owner_id = owner_id
        self.on_buy = on_buy
        self.page = 0
        self.message_interaction: discord.Interaction | None = None
        self._sync_buttons()

    # -- estado ---------------------------------------------------------- #
    @property
    def current(self) -> dict[str, Any]:
        return self.products[self.page]

    def embed(self) -> discord.Embed:
        return product_embed(self.bot.cfg, self.current, self.page, len(self.products))

    def _sync_buttons(self) -> None:
        total = len(self.products)
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= total - 1
        self.page_button.label = f"{self.page + 1}/{total}"

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    # -- segurança ------------------------------------------------------- #
    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await reply(interaction, "Este catálogo é de outra pessoa. Use `/comprar` para abrir o seu.")
            return False
        return True

    # -- botões ---------------------------------------------------------- #
    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.page = max(0, self.page - 1)
        await self._refresh(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def page_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.page = min(len(self.products) - 1, self.page + 1)
        await self._refresh(interaction)

    @discord.ui.button(label="Comprar", emoji="🛒", style=discord.ButtonStyle.success, row=1)
    async def buy_button(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        # defer evita "interação falhou" enquanto criamos canal + Pix; e impede respostas duplicadas.
        await interaction.response.defer(ephemeral=True, thinking=True)
        await self.on_buy(interaction, self.current)

    # -- ciclo de vida --------------------------------------------------- #
    async def on_timeout(self) -> None:
        for item in self.children:
            item.disabled = True  # type: ignore[attr-defined]
        if self.message_interaction is not None:
            try:
                await self.message_interaction.edit_original_response(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Erro no catálogo (%s)", item, exc_info=error)
        await reply(interaction, "⚠️ Algo deu errado no catálogo. Use `/comprar` novamente.")
