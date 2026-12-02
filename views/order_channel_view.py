"""Botões do canal privado do pedido (Copiar Pix / Já paguei / Cancelar).

A view é PERSISTENTE (timeout=None + custom_id fixos): os botões continuam funcionando mesmo
depois que o bot reinicia. O pedido é descoberto pelo ID do canal, então não há estado em memória.
"""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any

import discord

from database.supabase_client import DatabaseError
from utils.checks import find_admin_role, is_admin_member
from utils.formatting import money
from utils.responses import reply

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.order_channel")

_NOTICE_COOLDOWN_SECONDS = 60
_last_notice: dict[str, float] = {}


class ConfirmCancelView(discord.ui.View):
    """Confirmação de 2 passos para o cliente cancelar o próprio pedido."""

    def __init__(self, bot: "WhiteLabelBot", order: dict[str, Any], owner_id: int) -> None:
        super().__init__(timeout=60)
        self.bot = bot
        self.order = order
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id

    @discord.ui.button(label="Sim, cancelar pedido", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer()
        result = await self.bot.order_service.cancel_order(
            self.order["id"], interaction.user.id, interaction.user.display_name, "Cancelado pelo cliente"
        )
        self.stop()
        await interaction.edit_original_response(content=result.message, view=None)

    @discord.ui.button(label="Voltar", style=discord.ButtonStyle.secondary)
    async def back(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        self.stop()
        await interaction.response.edit_message(content="Ok, seu pedido foi mantido. 👍", view=None)


class PixOrderView(discord.ui.View):
    def __init__(self, bot: "WhiteLabelBot", with_card: bool = False, automatic: bool = False) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        if automatic:
            self.paid_notice.label = "Verificar pagamento"
            self.paid_notice.emoji = "🔄"
        if not with_card:
            self.remove_item(self.card_boleto)

    async def _get_order(self, interaction: discord.Interaction) -> dict[str, Any] | None:
        """Carrega o pedido do canal e valida: é do comprador (ou da equipe) e ainda está pendente."""
        try:
            order = await self.bot.db.get_order_by_channel(str(interaction.channel_id))
        except DatabaseError:
            await reply(interaction, "⚠️ Banco de dados indisponível. Tente novamente em instantes.")
            return None
        if order is None:
            await reply(interaction, "Não encontrei o pedido deste canal.")
            return None
        is_buyer = str(interaction.user.id) == order["user_id"]
        if not (is_buyer or is_admin_member(interaction.user, self.bot.cfg)):
            await reply(interaction, "Este botão é só para o comprador deste pedido.")
            return None
        if order["status"] != "pending":
            label = "pago" if order["status"] == "paid" else "cancelado"
            await reply(interaction, f"Este pedido já está **{label}**.")
            return None
        return order

    @discord.ui.button(label="Copiar Pix", emoji="📋", style=discord.ButtonStyle.primary, custom_id="wl:pix:copy")
    async def copy_pix(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        order = await self._get_order(interaction)
        if order is None:
            return
        # Mensagem SÓ com o código (sem crases/markdown): no celular, segure o texto e toque em "Copiar".
        await interaction.followup.send(
            order["pix_payload"], ephemeral=True, allowed_mentions=discord.AllowedMentions.none()
        )
        await interaction.followup.send(
            f"☝️ Esse é o seu **Pix Copia e Cola** de **{money(order['amount'])}**. "
            "Segure a mensagem acima e toque em **Copiar texto**.",
            ephemeral=True,
        )

    @discord.ui.button(label="Já paguei", emoji="✅", style=discord.ButtonStyle.success, custom_id="wl:pix:paid")
    async def paid_notice(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        order = await self._get_order(interaction)
        if order is None:
            return
        if order.get("payment_provider") == "mercadopago":
            # Pagamento automático: o botão só pede para o bot conferir agora, sem incomodar a equipe.
            try:
                confirmed = await self.bot.payments.check_order(order)
            except Exception:  # noqa: BLE001 - falha de rede não pode quebrar o botão
                log.warning("Falha ao conferir pagamento do pedido %s", order["id"], exc_info=True)
                await interaction.followup.send("⚠️ Não consegui conferir agora. Tente novamente em instantes.", ephemeral=True)
                return
            await interaction.followup.send(
                "✅ Pagamento encontrado! Sua entrega já vai aparecer aqui." if confirmed
                else "Ainda não vi o pagamento. Assim que o banco avisar, confirmo sozinho (costuma levar até 1 minuto). ⏳",
                ephemeral=True,
            )
            return
        now = time.monotonic()
        if now - _last_notice.get(order["id"], 0.0) < _NOTICE_COOLDOWN_SECONDS:
            await interaction.followup.send("Já avisei a equipe agora há pouco. Aguarde a confirmação. ⏳", ephemeral=True)
            return
        _last_notice[order["id"]] = now

        guild = interaction.guild
        role = find_admin_role(guild, self.bot.cfg) if guild else None
        mention = role.mention if role else "Equipe"
        if isinstance(interaction.channel, discord.abc.Messageable):
            await interaction.channel.send(
                f"🔔 {mention} — {interaction.user.mention} informou o pagamento do pedido "
                f"**#{order['order_number']}** ({money(order['amount'])}). "
                "Confira o comprovante e confirme em `/pedidos`.",
                allowed_mentions=discord.AllowedMentions(
                    users=[interaction.user], roles=[role] if role else False
                ),
            )
        await interaction.followup.send(
            "✅ Equipe avisada! Se ainda não enviou, anexe o **comprovante** neste canal.", ephemeral=True
        )

    @discord.ui.button(label="Cartão / Boleto", emoji="💳", style=discord.ButtonStyle.secondary, custom_id="wl:pix:card")
    async def card_boleto(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        order = await self._get_order(interaction)
        if order is None:
            return
        try:
            url = await self.bot.payments.checkout_link(order)
        except Exception:  # noqa: BLE001
            log.warning("Falha ao gerar link de checkout do pedido %s", order["id"], exc_info=True)
            await interaction.followup.send("⚠️ Não consegui gerar o link agora. Use o Pix ou tente novamente.", ephemeral=True)
            return
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Pagar com cartão ou boleto", emoji="💳", url=url))
        await interaction.followup.send(
            f"Valor: **{money(order['amount'])}**. Depois de pagar, a confirmação aparece aqui sozinha.",
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(label="Cancelar pedido", emoji="🛑", style=discord.ButtonStyle.danger, custom_id="wl:pix:cancel")
    async def cancel_order(self, interaction: discord.Interaction, _: discord.ui.Button) -> None:
        await interaction.response.defer(ephemeral=True)
        order = await self._get_order(interaction)
        if order is None:
            return
        await interaction.followup.send(
            f"Tem certeza que deseja cancelar o pedido **#{order['order_number']}**?",
            view=ConfirmCancelView(self.bot, order, interaction.user.id),
            ephemeral=True,
        )

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        log.exception("Erro nos botões do pedido (%s)", item, exc_info=error)
        await reply(interaction, "⚠️ Erro inesperado. Chame a equipe neste canal.")
