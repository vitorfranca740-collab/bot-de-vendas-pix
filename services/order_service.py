"""Regras de negócio dos pedidos: criar, confirmar+entregar, cancelar, expirar, encerrar.

Fica separado da interface (cogs/views) para ser reutilizado por botões, comandos e tarefas
automáticas sem duplicar lógica. Todas as transições de status são ATÔMICAS no banco
(`claim_order_status`), então duplo clique ou dois admins agindo juntos nunca duplicam
entrega nem confirmação.
"""
from __future__ import annotations

import asyncio
import io
import logging
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

import discord

from database.supabase_client import DatabaseError
from services.abuse_service import blocked_until
from services.coupon_service import apply_discount, check_coupon, describe, normalize_code
from services.log_service import log_event
from services.mercadopago import MercadoPagoError
from services.pix_generator import PixError
from services.transcript_service import collect_messages, render_transcript
from utils.checks import find_admin_role
from utils.embeds import brand_embed, delivery_embed, order_welcome_embed, pix_embed
from utils.formatting import discord_ts, is_http_url, money, slugify, utcnow, utcnow_iso

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.orders")

DB_DOWN = "⚠️ O banco de dados está indisponível no momento. Tente novamente em instantes."


@dataclass
class Result:
    ok: bool
    message: str
    order: dict[str, Any] | None = None


class OrderService:
    def __init__(self, bot: "WhiteLabelBot") -> None:
        self.bot = bot
        self._locks: dict[str, asyncio.Lock] = {}
        self._bg_tasks: set[asyncio.Task[None]] = set()

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @property
    def cfg(self):
        return self.bot.cfg

    @property
    def db(self):
        return self.bot.db

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _guild_of(self, order: dict[str, Any]) -> discord.Guild | None:
        try:
            return self.bot.get_guild(int(order["guild_id"]))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _channel_of(guild: discord.Guild | None, order: dict[str, Any]) -> discord.TextChannel | None:
        if guild is None or not order.get("channel_id"):
            return None
        try:
            channel = guild.get_channel(int(order["channel_id"]))
        except ValueError:
            return None
        return channel if isinstance(channel, discord.TextChannel) else None

    @staticmethod
    async def _get_member(guild: discord.Guild, user_id: str | int) -> discord.Member | None:
        """Busca o membro no cache e, se faltar (sem intent de membros), direto na API."""
        try:
            uid = int(user_id)
        except (TypeError, ValueError):
            return None
        member = guild.get_member(uid)
        if member is not None:
            return member
        try:
            return await guild.fetch_member(uid)
        except discord.HTTPException:
            return None

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _delete_channel_later(self, channel: discord.TextChannel, seconds: int, reason: str) -> None:
        await asyncio.sleep(seconds)
        try:
            await channel.delete(reason=reason)
        except discord.NotFound:
            pass
        except discord.HTTPException:
            log.warning("Não consegui apagar o canal %s", channel.id, exc_info=True)

    # ------------------------------------------------------------------ #
    # Criar pedido
    # ------------------------------------------------------------------ #
    async def create_order(
        self, guild: discord.Guild, member: discord.Member, product: dict[str, Any], coupon_code: str | None = None
    ) -> Result:
        async with self._lock(f"user:{member.id}"):
            try:
                return await self._create_order_locked(guild, member, product, coupon_code)
            except DatabaseError:
                return Result(False, DB_DOWN)
            except PixError as exc:
                await log_event(self.bot, "error", f"Configuração Pix inválida: {exc}", level=logging.ERROR)
                return Result(False, "⚠️ O Pix da loja está mal configurado. Avise a equipe.")
            except MercadoPagoError as exc:
                await log_event(self.bot, "error", f"Mercado Pago: {exc}", level=logging.ERROR)
                return Result(False, "⚠️ Não consegui gerar o pagamento agora. Tente de novo em instantes ou avise a equipe.")
            except discord.Forbidden:
                await log_event(
                    self.bot,
                    "error",
                    "Sem permissão para criar o canal do pedido. Conceda **Gerenciar Canais** "
                    "(e acesso à categoria de pedidos) ao bot.",
                    level=logging.ERROR,
                )
                return Result(False, "⚠️ Não consegui criar seu canal privado (permissão do bot). Avise a equipe.")
            except discord.HTTPException as exc:
                await log_event(self.bot, "error", f"Erro da API do Discord ao criar pedido: {exc}", level=logging.ERROR)
                return Result(False, "⚠️ O Discord recusou a criação do canal. Tente novamente em instantes.")

    async def _create_order_locked(
        self, guild: discord.Guild, member: discord.Member, product: dict[str, Any], coupon_code: str | None
    ) -> Result:
        if not product or not product.get("is_active"):
            return Result(False, "Este item não está mais disponível no catálogo.")

        # Pedidos já abertos deste usuário (remove os "órfãos" cujo canal sumiu).
        live: list[tuple[dict[str, Any], discord.TextChannel]] = []
        for existing in await self.db.list_open_orders_for_user(str(member.id), str(guild.id)):
            channel = self._channel_of(guild, existing)
            if channel is None:
                await self.db.claim_order_status(
                    existing["id"],
                    "pending",
                    "cancelled",
                    {
                        "cancelled_at": utcnow_iso(),
                        "cancelled_by": "system",
                        "cancel_reason": "Canal do pedido não existe mais.",
                    },
                )
                continue
            live.append((existing, channel))

        for existing, channel in live:
            if existing.get("product_id") == product["id"]:
                return Result(
                    False,
                    f"📌 Você já tem um pedido em aberto para **{product['name']}**: {channel.mention}",
                    existing,
                )
        if len(live) >= self.cfg.max_open_orders:
            return Result(
                False,
                f"Você já tem {len(live)} pedidos em aberto. Pague ou cancele um deles antes de abrir outro.",
            )

        # Proteção: quem abandona pedido atrás de pedido fica bloqueado por um tempo.
        if self.cfg.abuse_max_abandoned > 0:
            since = (utcnow() - timedelta(hours=self.cfg.abuse_window_hours)).isoformat()
            recent = await self.db.list_recent_cancelled_for_user(str(member.id), str(guild.id), since)
            until = blocked_until(recent, str(member.id), self.cfg.abuse_max_abandoned, self.cfg.abuse_window_hours)
            if until is not None:
                await log_event(
                    self.bot,
                    "abuse_blocked",
                    f"{member.mention} foi bloqueado de abrir pedidos até {discord_ts(until.isoformat(), 'f')} "
                    f"(muitos pedidos cancelados/expirados sem pagar).",
                )
                return Result(
                    False,
                    f"⛔ Você abriu e cancelou muitos pedidos sem pagar. Tente de novo {discord_ts(until.isoformat(), 'R')} "
                    "ou fale com a equipe.",
                )

        # Cupom (opcional)
        price = Decimal(str(product["price"]))
        amount, discount = price, Decimal("0")
        coupon: dict[str, Any] | None = None
        code = normalize_code(coupon_code)
        if code:
            coupon = await self.db.get_coupon(code)
            problem = check_coupon(coupon, product["id"])
            if problem:
                return Result(False, f"🏷️ {problem}")
            assert coupon is not None
            amount, discount = apply_discount(price, coupon)
            if not await self.db.redeem_coupon(coupon):
                return Result(False, "🏷️ Este cupom acabou de ser usado por outra pessoa. Tente novamente.")

        order: dict[str, Any] | None = None
        channel: discord.TextChannel | None = None
        try:
            order = await self.db.create_order(
                {
                    "guild_id": str(guild.id),
                    "user_id": str(member.id),
                    "user_name": member.name,
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "amount": str(amount),
                    "original_amount": str(price),
                    "discount": str(discount),
                    "coupon_code": code or None,
                    "status": "pending",
                }
            )
            prepared = await self.bot.payments.prepare(order, amount, product["name"], member.id)
            channel = await self._create_channel(guild, member, order, product)
            updated = await self.db.update_order(
                order["id"],
                {
                    "channel_id": str(channel.id),
                    "txid": prepared.txid,
                    "pix_payload": prepared.payload,
                    "payment_provider": prepared.provider,
                    "mp_payment_id": prepared.mp_payment_id,
                },
            )
            order = updated or {
                **order,
                "channel_id": str(channel.id),
                "txid": prepared.txid,
                "pix_payload": prepared.payload,
                "payment_provider": prepared.provider,
            }
            await self._send_order_messages(guild, channel, member, order, product, prepared.qr_png, coupon)
        except Exception as exc:
            log.exception("Falha ao abrir o pedido #%s; desfazendo.", (order or {}).get("order_number"))
            if channel is not None:
                try:
                    await channel.delete(reason="Falha ao abrir pedido")
                except discord.HTTPException:
                    pass
            if order is not None:
                try:
                    await self.db.claim_order_status(
                        order["id"],
                        "pending",
                        "cancelled",
                        {
                            "cancelled_at": utcnow_iso(),
                            "cancelled_by": "system_error",  # erro nosso: não conta como abandono do cliente
                            "cancel_reason": f"Erro interno ao abrir o pedido: {type(exc).__name__}",
                        },
                    )
                except DatabaseError:
                    pass
            if coupon is not None:
                await self._release_coupon_code(code)
            raise

        await log_event(
            self.bot,
            "order_created",
            f"{member.mention} abriu o pedido de **{product['name']}** ({money(amount)}"
            + (f", cupom `{code}`" if code else "")
            + f") em {channel.mention}.",
            order=order,
        )
        return Result(
            True,
            f"✅ Pedido **#{order['order_number']}** criado! Acesse {channel.mention} para pagar com Pix.",
            order,
        )

    async def _release_coupon_code(self, code: str | None) -> None:
        if not code:
            return
        try:
            await self.db.release_coupon(code)
        except DatabaseError:
            log.warning("Não consegui devolver o uso do cupom %s", code)

    async def _create_channel(
        self,
        guild: discord.Guild,
        member: discord.Member,
        order: dict[str, Any],
        product: dict[str, Any],
    ) -> discord.TextChannel:
        buyer_perms = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
        )
        staff_perms = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
            manage_messages=True,
        )
        bot_perms = discord.PermissionOverwrite(
            view_channel=True,
            send_messages=True,
            read_message_history=True,
            attach_files=True,
            embed_links=True,
            manage_channels=True,
            manage_messages=True,
        )
        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: buyer_perms,
            guild.me: bot_perms,
        }
        admin_role = find_admin_role(guild, self.cfg)
        if admin_role is not None:
            overwrites[admin_role] = staff_perms

        category = None
        if self.cfg.orders_category_id:
            candidate = guild.get_channel(self.cfg.orders_category_id)
            if isinstance(candidate, discord.CategoryChannel):
                category = candidate
            else:
                log.warning("ORDERS_CATEGORY_ID=%s não é uma categoria válida.", self.cfg.orders_category_id)

        return await guild.create_text_channel(
            name=f"pedido-{order['order_number']}-{slugify(member.name, 18)}",
            category=category,
            overwrites=overwrites,
            topic=f"Pedido #{order['order_number']} • {product['name']} • comprador {member.id}",
            reason=f"Pedido #{order['order_number']} de {member}",
        )

    async def _send_order_messages(
        self,
        guild: discord.Guild,
        channel: discord.TextChannel,
        member: discord.Member,
        order: dict[str, Any],
        product: dict[str, Any],
        qr_png: bytes | None,
        coupon: dict[str, Any] | None = None,
    ) -> None:
        from views.order_channel_view import PixOrderView  # evita import circular

        automatic = order.get("payment_provider") == "mercadopago"
        welcome = order_welcome_embed(self.cfg, order, product)
        if coupon is not None:
            welcome.add_field(
                name="🏷️ Cupom aplicado",
                value=f"`{coupon['code']}` — {describe(coupon)} (de {money(order.get('original_amount'))} por **{money(order['amount'])}**)",
                inline=False,
            )
        embeds = [welcome, pix_embed(self.cfg, order, with_qr=qr_png is not None, automatic=automatic)]
        file = discord.File(io.BytesIO(qr_png), filename="pix_qrcode.png") if qr_png else discord.utils.MISSING

        admin_role = find_admin_role(guild, self.cfg)
        content = member.mention + (f" {admin_role.mention}" if admin_role and not automatic else "")
        await channel.send(
            content=content,
            embeds=embeds,
            file=file,
            view=PixOrderView(self.bot, with_card=self.bot.payments.automatic, automatic=automatic),
            allowed_mentions=discord.AllowedMentions(
                users=[member], roles=[admin_role] if admin_role and not automatic else False
            ),
        )

    # ------------------------------------------------------------------ #
    # Confirmar pagamento + entrega automática
    # ------------------------------------------------------------------ #
    async def confirm_order(
        self, order_id: str, actor_id: int | str, actor_name: str, extra: dict[str, Any] | None = None
    ) -> Result:
        async with self._lock(f"order:{order_id}"):
            try:
                return await self._confirm_locked(order_id, str(actor_id), actor_name, extra)
            except DatabaseError:
                return Result(False, DB_DOWN)

    async def _confirm_locked(
        self, order_id: str, actor_id: str, actor_name: str, extra: dict[str, Any] | None = None
    ) -> Result:
        order = await self.db.get_order(order_id)
        if order is None:
            return Result(False, "Pedido não encontrado.")
        if order["status"] != "pending":
            return Result(False, f"O pedido #{order['order_number']} já está **{order['status']}**; nada foi alterado.", order)

        product = await self.db.get_product(order.get("product_id"))
        if product is None:
            return Result(False, "O produto deste pedido não existe mais; não há o que entregar.", order)

        claimed = await self.db.claim_order_status(
            order_id,
            "pending",
            "paid",
            {"paid_at": utcnow_iso(), "confirmed_by": actor_id, "confirmed_by_name": actor_name, **(extra or {})},
        )
        if claimed is None:
            return Result(False, "Este pedido acabou de ser processado por outra pessoa.", order)
        order = claimed

        key_row: dict[str, Any] | None = None
        if product.get("requires_key"):
            key_row = await self.db.claim_delivery_key(product["id"], order_id)
            if key_row is None:
                # Sem estoque de chaves: desfaz a confirmação para não vender sem entregar.
                await self.db.update_order(
                    order_id,
                    {"status": "pending", "paid_at": None, "confirmed_by": None, "confirmed_by_name": None},
                )
                await log_event(
                    self.bot,
                    "error",
                    f"Sem chaves disponíveis para **{product['name']}** ao confirmar o pedido #{order['order_number']}.",
                    order=order,
                    level=logging.WARNING,
                )
                return Result(
                    False,
                    f"❌ Não há chaves livres para **{product['name']}**. Adicione com `/adicionar-chaves` "
                    "e confirme novamente. O pedido continua pendente.",
                    order,
                )

        await log_event(
            self.bot,
            "payment_confirmed",
            f"Pedido **#{order['order_number']}** ({money(order['amount'])}) confirmado por **{actor_name}**.",
            order=order,
        )
        delivered, error = await self._deliver(order, product, key_row["key_value"] if key_row else None)
        order = await self._record_delivery(order, delivered, error)

        if delivered:
            return Result(True, f"✅ Pedido #{order['order_number']} confirmado e entrega enviada no canal privado.", order)
        return Result(
            True,
            f"⚠️ Pedido #{order['order_number']} confirmado, mas a **entrega falhou** ({error}). "
            "Use **🔁 Reenviar entrega** quando o problema for resolvido.",
            order,
        )

    async def _record_delivery(self, order: dict[str, Any], delivered: bool, error: str | None) -> dict[str, Any]:
        changes: dict[str, Any] = (
            {"delivery_status": "delivered", "delivered_at": utcnow_iso(), "delivery_error": None}
            if delivered
            else {"delivery_status": "failed", "delivery_error": (error or "erro desconhecido")[:400]}
        )
        try:
            updated = await self.db.update_order(order["id"], changes)
        except DatabaseError:
            updated = None
        return updated or {**order, **changes}

    async def _deliver(
        self, order: dict[str, Any], product: dict[str, Any], key: str | None
    ) -> tuple[bool, str | None]:
        guild = self._guild_of(order)
        channel = self._channel_of(guild, order)
        if channel is None:
            msg = "o canal privado do pedido não existe mais"
            await log_event(self.bot, "delivery_failed", f"Pedido #{order['order_number']}: {msg}.", order=order, level=logging.ERROR)
            return False, msg

        view = discord.ui.View()
        if is_http_url(product.get("delivery_url")):
            view.add_item(discord.ui.Button(label="Acessar produto", emoji="🔗", url=product["delivery_url"].strip()))

        try:
            await channel.send(
                content=f"<@{order['user_id']}>",
                embed=delivery_embed(self.cfg, order, product, key),
                view=view,
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=int(order["user_id"]))]),
            )
        except discord.Forbidden:
            msg = "o bot não tem permissão para escrever no canal"
        except discord.HTTPException as exc:
            msg = f"erro do Discord ({exc.status})"
        else:
            await log_event(
                self.bot,
                "delivery_sent",
                f"Entrega do pedido **#{order['order_number']}** enviada em {channel.mention}.",
                order=order,
            )
            await self._rename_channel(channel, f"pago-{order['order_number']}-{slugify(order.get('user_name'), 18)}")
            await self._after_delivery(channel, guild, order)
            return True, None

        await log_event(self.bot, "delivery_failed", f"Pedido #{order['order_number']}: {msg}.", order=order, level=logging.ERROR)
        return False, msg

    @staticmethod
    async def _rename_channel(channel: discord.TextChannel, name: str) -> None:
        try:
            await channel.edit(name=name, reason="Atualização de status do pedido")
        except discord.HTTPException:
            log.debug("Não consegui renomear o canal %s", channel.id, exc_info=True)

    async def resend_delivery(self, order_id: str, actor_name: str) -> Result:
        async with self._lock(f"order:{order_id}"):
            try:
                order = await self.db.get_order(order_id)
                if order is None:
                    return Result(False, "Pedido não encontrado.")
                if order["status"] != "paid":
                    return Result(False, "Só é possível reenviar a entrega de pedidos **pagos**.", order)
                product = await self.db.get_product(order.get("product_id"))
                if product is None:
                    return Result(False, "O produto deste pedido não existe mais.", order)
                key_value = None
                if product.get("requires_key"):
                    key_row = await self.db.get_key_for_order(order_id) or await self.db.claim_delivery_key(
                        product["id"], order_id
                    )
                    if key_row is None:
                        return Result(False, "Sem chave vinculada e sem estoque. Use `/adicionar-chaves`.", order)
                    key_value = key_row["key_value"]
                delivered, error = await self._deliver(order, product, key_value)
                order = await self._record_delivery(order, delivered, error)
                if delivered:
                    return Result(True, f"✅ Entrega do pedido #{order['order_number']} reenviada por {actor_name}.", order)
                return Result(False, f"⚠️ A entrega falhou novamente: {error}.", order)
            except DatabaseError:
                return Result(False, DB_DOWN)

    # ------------------------------------------------------------------ #
    # Cancelar / expirar
    # ------------------------------------------------------------------ #
    async def cancel_order(
        self, order_id: str, actor_id: int | str, actor_name: str, reason: str | None = None
    ) -> Result:
        async with self._lock(f"order:{order_id}"):
            try:
                return await self._cancel_locked(order_id, str(actor_id), actor_name, reason)
            except DatabaseError:
                return Result(False, DB_DOWN)

    async def _cancel_locked(self, order_id: str, actor_id: str, actor_name: str, reason: str | None) -> Result:
        order = await self.db.get_order(order_id)
        if order is None:
            return Result(False, "Pedido não encontrado.")
        if order["status"] != "pending":
            return Result(False, f"O pedido #{order['order_number']} já está **{order['status']}**; nada foi alterado.", order)

        reason = (reason or "").strip() or "Sem motivo informado"
        claimed = await self.db.claim_order_status(
            order_id,
            "pending",
            "cancelled",
            {"cancelled_at": utcnow_iso(), "cancelled_by": actor_id, "cancel_reason": reason[:300]},
        )
        if claimed is None:
            return Result(False, "Este pedido acabou de ser processado por outra pessoa.", order)
        order = claimed
        await self._release_coupon_code(order.get("coupon_code"))

        await log_event(
            self.bot,
            "order_cancelled",
            f"Pedido **#{order['order_number']}** cancelado por **{actor_name}**. Motivo: {reason}",
            order=order,
        )
        await self._wind_down_cancelled_channel(order, actor_name, reason)
        return Result(True, f"🛑 Pedido #{order['order_number']} cancelado.", order)

    async def _wind_down_cancelled_channel(self, order: dict[str, Any], actor_name: str, reason: str) -> None:
        guild = self._guild_of(order)
        channel = self._channel_of(guild, order)
        if channel is None or guild is None:
            return
        try:
            embed = brand_embed(
                self.cfg,
                title="🛑 Pedido cancelado",
                description=f"O pedido **#{order['order_number']}** foi cancelado por **{actor_name}**.\n**Motivo:** {reason}",
                color=0xE74C3C,
            )
            await channel.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
            buyer = await self._get_member(guild, order["user_id"])
            if buyer is not None:
                await channel.set_permissions(buyer, send_messages=False, reason="Pedido cancelado")
            await self._rename_channel(channel, f"cancelado-{order['order_number']}")
        except discord.HTTPException:
            log.warning("Falha ao atualizar o canal do pedido cancelado %s", channel.id, exc_info=True)

        delay = self.cfg.cancelled_channel_delete_seconds
        if delay > 0:
            self._spawn(self._delete_channel_later(channel, delay, f"Pedido #{order['order_number']} cancelado"))

    async def expire_pending(self) -> int:
        """Cancela pedidos pendentes antigos. Chamado periodicamente pela tarefa de manutenção."""
        hours = self.cfg.order_expire_hours
        if hours <= 0:
            return 0
        cutoff = (utcnow() - timedelta(hours=hours)).isoformat()
        expired = await self.db.list_expired_pending(cutoff)
        count = 0
        for order in expired:
            async with self._lock(f"order:{order['id']}"):
                claimed = await self.db.claim_order_status(
                    order["id"],
                    "pending",
                    "cancelled",
                    {
                        "cancelled_at": utcnow_iso(),
                        "cancelled_by": "system",
                        "cancel_reason": f"Expirado após {hours}h sem pagamento.",
                    },
                )
            if claimed is None:
                continue
            count += 1
            await self._release_coupon_code(claimed.get("coupon_code"))
            await log_event(
                self.bot,
                "order_expired",
                f"Pedido **#{claimed['order_number']}** expirou após {hours}h sem pagamento.",
                order=claimed,
            )
            await self._wind_down_cancelled_channel(claimed, "Sistema", f"Expirado após {hours}h sem pagamento.")
        return count

    # ------------------------------------------------------------------ #
    # Encerrar canal (pedido pago/cancelado)
    # ------------------------------------------------------------------ #
    async def close_order_channel(
        self, channel: discord.TextChannel, mode: str, actor_name: str
    ) -> Result:
        try:
            order = await self.db.get_order_by_channel(str(channel.id))
        except DatabaseError:
            return Result(False, DB_DOWN)
        if order is None:
            return Result(False, "Este canal não pertence a nenhum pedido.")
        if order["status"] == "pending":
            return Result(False, "O pedido ainda está **pendente**. Confirme ou cancele antes de encerrar.", order)

        try:
            await self.db.update_order(order["id"], {"closed_at": utcnow_iso()})
        except DatabaseError:
            return Result(False, DB_DOWN, order)
        await self._send_transcript(channel, order)
        await log_event(
            self.bot,
            "order_closed",
            f"Canal do pedido **#{order['order_number']}** encerrado por **{actor_name}** ({'apagado' if mode == 'delete' else 'arquivado'}).",
            order=order,
        )

        if mode == "delete":
            self._spawn(self._delete_channel_later(channel, 5, f"Pedido #{order['order_number']} encerrado"))
            return Result(True, "🗑️ Canal será apagado em 5 segundos.", order)

        guild = channel.guild
        try:
            buyer = await self._get_member(guild, order["user_id"])
            if buyer is not None:
                await channel.set_permissions(buyer, send_messages=False, reason="Pedido encerrado")
            await channel.send(
                embed=brand_embed(self.cfg, title="🗂️ Pedido encerrado", description="Este canal foi arquivado pela equipe."),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            await self._rename_channel(channel, f"fechado-{order['order_number']}")
        except discord.HTTPException:
            log.warning("Falha ao arquivar o canal %s", channel.id, exc_info=True)
            return Result(False, "Não consegui arquivar o canal (verifique as permissões do bot).", order)
        return Result(True, "🗂️ Canal arquivado (o cliente não pode mais enviar mensagens).", order)

    # ------------------------------------------------------------------ #
    # Pós-entrega: avaliação, cargos de cliente/VIP
    # ------------------------------------------------------------------ #
    async def _after_delivery(self, channel: discord.TextChannel, guild: discord.Guild | None, order: dict[str, Any]) -> None:
        from views.rating_view import RatingView  # evita import circular

        try:
            await channel.send(
                embed=brand_embed(
                    self.cfg,
                    title="⭐ Como foi sua compra?",
                    description="Sua nota ajuda outros clientes e a nossa equipe. Leva 5 segundos.",
                ),
                view=RatingView(self.bot),
            )
        except discord.HTTPException:
            log.debug("Não consegui enviar o pedido de avaliação.", exc_info=True)
        if guild is not None:
            self._spawn(self._grant_roles(guild, order))

    async def _grant_roles(self, guild: discord.Guild, order: dict[str, Any]) -> None:
        """Dá o cargo de cliente e, ao atingir VIP_MIN_ORDERS compras pagas, o cargo VIP."""
        ids: list[int] = []
        if self.cfg.customer_role_id:
            ids.append(self.cfg.customer_role_id)
        try:
            if self.cfg.vip_role_id:
                paid = await self.db.count_paid_orders_for_user(order["user_id"], order["guild_id"])
                if paid >= self.cfg.vip_min_orders:
                    ids.append(self.cfg.vip_role_id)
        except DatabaseError:
            pass
        if not ids:
            return
        member = await self._get_member(guild, order["user_id"])
        if member is None:
            return
        for role_id in ids:
            role = guild.get_role(role_id)
            if role is None or role in member.roles:
                continue
            try:
                await member.add_roles(role, reason=f"Compra do pedido #{order['order_number']}")
                await log_event(self.bot, "role_granted", f"{member.mention} recebeu o cargo **{role.name}**.", order=order)
            except discord.Forbidden:
                await log_event(
                    self.bot,
                    "error",
                    f"Não consegui dar o cargo **{role.name}**: coloque o cargo do bot ACIMA dele e dê a permissão Gerenciar Cargos.",
                    level=logging.WARNING,
                )
            except discord.HTTPException:
                log.warning("Falha ao dar o cargo %s", role_id, exc_info=True)

    # ------------------------------------------------------------------ #
    # Transcrição do canal (vai para o canal de logs)
    # ------------------------------------------------------------------ #
    async def _send_transcript(self, channel: discord.TextChannel, order: dict[str, Any]) -> None:
        logs_id = self.cfg.logs_channel_id
        target = self.bot.get_channel(logs_id) if logs_id else None
        if not isinstance(target, discord.abc.Messageable):
            return
        try:
            messages = await collect_messages(channel)
            html_doc = render_transcript(order, messages, self.cfg.brand_name)
            file = discord.File(io.BytesIO(html_doc.encode("utf-8")), filename=f"pedido-{order['order_number']}.html")
            await target.send(
                content=f"🗒️ Transcrição do pedido **#{order['order_number']}** ({len(messages)} mensagens).",
                file=file,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except (discord.HTTPException, OSError):
            log.warning("Não consegui enviar a transcrição do pedido #%s", order.get("order_number"), exc_info=True)

