"""Cog administrativo: pedidos, dashboard, gestão de catálogo, chaves e encerramento de canais."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Optional

import discord
from discord import app_commands
from discord.ext import commands

from database.supabase_client import DatabaseError
from services.coupon_service import describe as describe_coupon, is_valid_code, normalize_code
from services.log_service import log_event
from services.pix_generator import PixError, build_pix_payload, describe_pix_payload, validate_pix_payload
from services.stats_service import compute_sales_summary
from utils.checks import admin_only
from utils.embeds import brand_embed
from utils.formatting import is_http_url, money, truncate, utcnow
from utils.responses import reply
from views.orders_view import OrdersView

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.admin")

DB_DOWN = "⚠️ Banco de dados indisponível. Tente novamente em instantes."
Name = app_commands.Range[str, 2, 100]
Description = app_commands.Range[str, 1, 1500]
Price = app_commands.Range[float, 0.01, 100000.0]


class AddKeysModal(discord.ui.Modal, title="Adicionar chaves de licença"):
    keys = discord.ui.TextInput(
        label="Uma chave por linha",
        style=discord.TextStyle.paragraph,
        placeholder="ABCD-1234-EFGH\nIJKL-5678-MNOP",
        max_length=4000,
    )

    def __init__(self, bot: "WhiteLabelBot", product: dict[str, Any]) -> None:
        super().__init__(timeout=600)
        self.bot = bot
        self.product = product

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        lines = [line.strip() for line in str(self.keys.value).splitlines()]
        unique = list(dict.fromkeys(line for line in lines if line))
        too_long = [k for k in unique if len(k) > 300]
        unique = [k for k in unique if len(k) <= 300]
        if not unique:
            await interaction.followup.send("Nenhuma chave válida encontrada.", ephemeral=True)
            return
        try:
            added = await self.bot.db.add_delivery_keys(self.product["id"], unique)
            stock = await self.bot.db.count_available_keys(self.product["id"])
        except DatabaseError:
            await interaction.followup.send(DB_DOWN, ephemeral=True)
            return
        extra = f"\n• {len(too_long)} ignorada(s) por passar de 300 caracteres." if too_long else ""
        await interaction.followup.send(
            f"🔑 **{added}** chave(s) adicionada(s) a **{self.product['name']}** "
            f"({len(unique) - added} duplicada(s) ignorada(s)).\nEstoque disponível: **{stock}**.{extra}",
            ephemeral=True,
        )
        await log_event(
            self.bot, "catalog_changed", f"{interaction.user.mention} adicionou {added} chave(s) a **{self.product['name']}**."
        )


class AdminCog(commands.Cog):
    def __init__(self, bot: "WhiteLabelBot") -> None:
        self.bot = bot

    # ------------------------------------------------------------------ #
    # Autocomplete de produtos
    # ------------------------------------------------------------------ #
    async def product_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        try:
            products = await self.bot.db.list_products()
        except DatabaseError:
            return []
        current = current.casefold()
        choices = []
        for p in products:
            if current and current not in p["name"].casefold():
                continue
            flag = "" if p.get("is_active") else " [inativo]"
            label = truncate(f"{p['name']} — {money(p['price'])}{flag}", 100)
            choices.append(app_commands.Choice(name=label, value=p["id"]))
        return choices[:25]

    async def _product_or_reply(self, interaction: discord.Interaction, product_id: str) -> dict[str, Any] | None:
        try:
            product = await self.bot.db.get_product(product_id)
        except DatabaseError:
            await reply(interaction, DB_DOWN)
            return None
        if product is None:
            await reply(interaction, "Template não encontrado. Escolha um item da lista de sugestões.")
        return product

    # ------------------------------------------------------------------ #
    # /pedidos
    # ------------------------------------------------------------------ #
    @app_commands.command(name="pedidos", description="[Equipe] Gerencia os pedidos: confirmar, cancelar e reenviar entrega.")
    @app_commands.guild_only()
    @admin_only()
    async def pedidos(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        assert isinstance(interaction.user, discord.Member)
        view = OrdersView(self.bot, interaction.user)
        view.original = interaction
        try:
            await view.load()
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        view._sync()
        await interaction.followup.send(embed=view.embed(), view=view)

    # ------------------------------------------------------------------ #
    # /dashboard
    # ------------------------------------------------------------------ #
    @app_commands.command(name="dashboard", description="[Equipe] Vendas e receita: 24h, 7 dias, 30 dias e total.")
    @app_commands.guild_only()
    @admin_only()
    async def dashboard(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            paid = await self.bot.db.fetch_paid_orders()
            pending = await self.bot.db.count_orders("pending")
            cancelled = await self.bot.db.count_orders("cancelled")
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return

        s = compute_sales_summary(paid)
        embed = brand_embed(
            self.bot.cfg, title=f"📊 Dashboard • {self.bot.cfg.brand_name}", description="Vendas **confirmadas** (pedidos pagos)."
        )
        for key, label in (("24h", "🕒 Últimas 24 horas"), ("7d", "📅 Últimos 7 dias"), ("30d", "🗓️ Últimos 30 dias")):
            embed.add_field(
                name=label, value=f"**{money(s[key]['revenue'])}**\n{s[key]['count']} venda(s)", inline=True
            )
        embed.add_field(
            name="💎 Receita total",
            value=f"**{money(s['total']['revenue'])}**\n{s['total']['count']} venda(s)",
            inline=True,
        )
        embed.add_field(name="🎯 Ticket médio", value=f"**{money(s['average_ticket'])}**", inline=True)
        embed.add_field(name="⏳ Pendentes / ❌ Cancelados", value=f"**{pending}** / **{cancelled}**", inline=True)
        try:
            n_reviews, avg_rating = await self.bot.db.review_stats()
        except DatabaseError:
            n_reviews, avg_rating = 0, 0.0
        if n_reviews:
            embed.add_field(name="⭐ Avaliação média", value=f"**{avg_rating:.2f}** / 5\n{n_reviews} avaliação(ões)", inline=True)
        discounts = sum(float(o.get("discount") or 0) for o in paid)
        if discounts:
            embed.add_field(name="🏷️ Descontos dados", value=f"**{money(discounts)}**", inline=True)
        if s["top_products"]:
            ranking = "\n".join(
                f"`{i}.` {truncate(p['name'], 45)} — {p['count']}x • {money(p['revenue'])}"
                for i, p in enumerate(s["top_products"], start=1)
            )
            embed.add_field(name="🏆 Mais vendidos (30 dias)", value=ranking, inline=False)
        if self.bot.cfg.brand_logo_url:
            embed.set_thumbnail(url=self.bot.cfg.brand_logo_url)
        await interaction.followup.send(embed=embed)

    # ------------------------------------------------------------------ #
    # Cupons
    # ------------------------------------------------------------------ #
    @app_commands.command(name="criar-cupom", description="[Equipe] Cria um cupom de desconto.")
    @app_commands.describe(
        codigo="Ex.: BEMVINDO10 (letras e números)",
        tipo="Porcentagem ou valor fixo em reais",
        valor="Ex.: 10 (10% ou R$ 10, conforme o tipo)",
        usos="Limite de usos (vazio = ilimitado)",
        dias="Validade em dias (vazio = sem validade)",
        produto="Vale só para este produto (vazio = todos)",
    )
    @app_commands.choices(
        tipo=[app_commands.Choice(name="Porcentagem (%)", value="percent"), app_commands.Choice(name="Valor fixo (R$)", value="fixed")]
    )
    @app_commands.autocomplete(produto=product_autocomplete)
    @app_commands.guild_only()
    @admin_only()
    async def criar_cupom(
        self,
        interaction: discord.Interaction,
        codigo: app_commands.Range[str, 3, 24],
        tipo: app_commands.Choice[str],
        valor: app_commands.Range[float, 0.01, 100000.0],
        usos: Optional[app_commands.Range[int, 1, 100000]] = None,
        dias: Optional[app_commands.Range[int, 1, 3650]] = None,
        produto: Optional[str] = None,
    ) -> None:
        await interaction.response.defer(ephemeral=True)
        code = normalize_code(codigo)
        if not is_valid_code(code):
            await interaction.followup.send("Código inválido. Use 3 a 24 caracteres: letras, números, - e _.")
            return
        if tipo.value == "percent" and valor > 90:
            await interaction.followup.send("Porcentagem máxima: 90%.")
            return
        try:
            if await self.bot.db.get_coupon(code):
                await interaction.followup.send(f"Já existe o cupom `{code}`. Use `/toggle-cupom` ou crie outro código.")
                return
            product_id = None
            if produto:
                found = await self.bot.db.get_product(produto)
                if found is None:
                    await interaction.followup.send("Produto não encontrado. Escolha na lista que aparece ao digitar.")
                    return
                product_id = found["id"]
            coupon = await self.bot.db.create_coupon(
                {
                    "code": code,
                    "kind": tipo.value,
                    "value": valor,
                    "max_uses": usos,
                    "expires_at": (utcnow() + timedelta(days=dias)).isoformat() if dias else None,
                    "product_id": product_id,
                }
            )
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        await log_event(self.bot, "coupon_changed", f"{interaction.user.mention} criou o cupom `{code}` ({describe_coupon(coupon)}).")
        await interaction.followup.send(f"✅ Cupom `{code}` criado: **{describe_coupon(coupon)}**.")

    @app_commands.command(name="listar-cupons", description="[Equipe] Lista os cupons e quantas vezes foram usados.")
    @app_commands.guild_only()
    @admin_only()
    async def listar_cupons(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            coupons = await self.bot.db.list_coupons()
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        if not coupons:
            await interaction.followup.send("Nenhum cupom criado ainda. Use `/criar-cupom`.")
            return
        lines = []
        for c in coupons[:25]:
            limit = c["max_uses"] if c.get("max_uses") else "∞"
            state = "🟢" if c["is_active"] else "⚪"
            lines.append(f"{state} `{c['code']}` — {describe_coupon(c)} • usos {c['used_count']}/{limit}")
        await interaction.followup.send(embed=brand_embed(self.bot.cfg, title="🏷️ Cupons", description="\n".join(lines)))

    @app_commands.command(name="toggle-cupom", description="[Equipe] Ativa ou desativa um cupom.")
    @app_commands.guild_only()
    @admin_only()
    async def toggle_cupom(self, interaction: discord.Interaction, codigo: app_commands.Range[str, 3, 24]) -> None:
        await interaction.response.defer(ephemeral=True)
        code = normalize_code(codigo)
        try:
            coupon = await self.bot.db.get_coupon(code)
            if coupon is None:
                await interaction.followup.send("Cupom não encontrado.")
                return
            await self.bot.db.update_coupon(code, {"is_active": not coupon["is_active"]})
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        await interaction.followup.send(f"Cupom `{code}` agora está **{'desativado' if coupon['is_active'] else 'ativo'}**.")

    # ------------------------------------------------------------------ #
    # Catálogo: adicionar / editar / ativar / listar
    # ------------------------------------------------------------------ #
    @app_commands.command(name="adicionar-template", description="[Equipe] Cadastra um novo template/sistema no catálogo.")
    @app_commands.describe(
        nome="Nome do template",
        descricao="Descrição que aparece no catálogo",
        preco="Preço em reais (ex.: 149.90)",
        versao="Versão (ex.: 1.0.0)",
        licenca="Tipo de licença (ex.: White-Label)",
        imagem_url="URL do banner/imagem do produto",
        link_entrega="Link entregue ao cliente após o pagamento",
        instrucoes="Instruções pós-compra enviadas junto da entrega",
        requer_chave="Se verdadeiro, entrega uma chave única de /adicionar-chaves",
    )
    @app_commands.guild_only()
    @admin_only()
    async def adicionar_template(
        self,
        interaction: discord.Interaction,
        nome: Name,
        descricao: Description,
        preco: Price,
        versao: app_commands.Range[str, 1, 30] = "1.0.0",
        licenca: app_commands.Range[str, 1, 60] = "White-Label",
        imagem_url: Optional[str] = None,
        link_entrega: Optional[str] = None,
        instrucoes: Optional[app_commands.Range[str, 1, 1000]] = None,
        requer_chave: bool = False,
    ) -> None:
        for label, url in (("imagem_url", imagem_url), ("link_entrega", link_entrega)):
            if url and not is_http_url(url):
                await reply(interaction, f"`{label}` precisa ser uma URL começando com http:// ou https://")
                return
        await interaction.response.defer(ephemeral=True)
        try:
            product = await self.bot.db.create_product(
                {
                    "name": nome.strip(),
                    "description": descricao.strip(),
                    "price": str(round(preco, 2)),
                    "version": versao.strip(),
                    "license_type": licenca.strip(),
                    "image_url": imagem_url.strip() if imagem_url else None,
                    "delivery_url": link_entrega.strip() if link_entrega else None,
                    "delivery_instructions": instrucoes.strip() if instrucoes else None,
                    "requires_key": requer_chave,
                    "is_active": True,
                }
            )
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        hint = "\nUse `/adicionar-chaves` para cadastrar o estoque de chaves." if requer_chave else ""
        await interaction.followup.send(f"✅ **{product['name']}** cadastrado por {money(product['price'])} e já está no catálogo.{hint}")
        await log_event(self.bot, "catalog_changed", f"{interaction.user.mention} cadastrou **{product['name']}** ({money(product['price'])}).")

    @app_commands.command(name="editar-template", description="[Equipe] Edita os dados de um template (só o que você preencher).")
    @app_commands.describe(produto="Template a editar")
    @app_commands.autocomplete(produto=product_autocomplete)
    @app_commands.guild_only()
    @admin_only()
    async def editar_template(
        self,
        interaction: discord.Interaction,
        produto: str,
        nome: Optional[Name] = None,
        descricao: Optional[Description] = None,
        preco: Optional[Price] = None,
        versao: Optional[app_commands.Range[str, 1, 30]] = None,
        licenca: Optional[app_commands.Range[str, 1, 60]] = None,
        imagem_url: Optional[str] = None,
        link_entrega: Optional[str] = None,
        instrucoes: Optional[app_commands.Range[str, 1, 1000]] = None,
        requer_chave: Optional[bool] = None,
    ) -> None:
        changes: dict[str, Any] = {}
        mapping = {
            "name": nome,
            "description": descricao,
            "version": versao,
            "license_type": licenca,
            "image_url": imagem_url,
            "delivery_url": link_entrega,
            "delivery_instructions": instrucoes,
            "requires_key": requer_chave,
        }
        for column, value in mapping.items():
            if value is not None:
                changes[column] = value.strip() if isinstance(value, str) else value
        if preco is not None:
            changes["price"] = str(round(preco, 2))
        for column in ("image_url", "delivery_url"):
            if column in changes and not is_http_url(changes[column]):
                await reply(interaction, f"`{column}` precisa ser uma URL começando com http:// ou https://")
                return
        if not changes:
            await reply(interaction, "Preencha pelo menos um campo para alterar.")
            return

        await interaction.response.defer(ephemeral=True)
        product = await self._product_or_reply(interaction, produto)
        if product is None:
            return
        try:
            updated = await self.bot.db.update_product(produto, changes)
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        await interaction.followup.send(f"✅ **{(updated or product)['name']}** atualizado ({', '.join(changes)}).")
        await log_event(self.bot, "catalog_changed", f"{interaction.user.mention} editou **{product['name']}**: {', '.join(changes)}.")

    @app_commands.command(name="editar-preco", description="[Equipe] Altera rapidamente o preço de um template.")
    @app_commands.describe(produto="Template", preco="Novo preço em reais")
    @app_commands.autocomplete(produto=product_autocomplete)
    @app_commands.guild_only()
    @admin_only()
    async def editar_preco(self, interaction: discord.Interaction, produto: str, preco: Price) -> None:
        await interaction.response.defer(ephemeral=True)
        product = await self._product_or_reply(interaction, produto)
        if product is None:
            return
        try:
            await self.bot.db.update_product(produto, {"price": str(round(preco, 2))})
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        await interaction.followup.send(
            f"💰 **{product['name']}**: {money(product['price'])} → **{money(preco)}**. "
            "Pedidos já abertos mantêm o valor antigo."
        )
        await log_event(self.bot, "catalog_changed", f"{interaction.user.mention} alterou o preço de **{product['name']}** para {money(preco)}.")

    @app_commands.command(name="toggle-template", description="[Equipe] Ativa/desativa um template no catálogo (sem apagar histórico).")
    @app_commands.describe(produto="Template")
    @app_commands.autocomplete(produto=product_autocomplete)
    @app_commands.guild_only()
    @admin_only()
    async def toggle_template(self, interaction: discord.Interaction, produto: str) -> None:
        await interaction.response.defer(ephemeral=True)
        product = await self._product_or_reply(interaction, produto)
        if product is None:
            return
        new_state = not product.get("is_active")
        try:
            await self.bot.db.update_product(produto, {"is_active": new_state})
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        state = "🟢 **ativado**" if new_state else "⚪ **desativado**"
        await interaction.followup.send(f"**{product['name']}** foi {state} no catálogo.")
        await log_event(self.bot, "catalog_changed", f"{interaction.user.mention} {'ativou' if new_state else 'desativou'} **{product['name']}**.")

    @app_commands.command(name="listar-templates", description="[Equipe] Lista todos os templates, preços e estoque de chaves.")
    @app_commands.guild_only()
    @admin_only()
    async def listar_templates(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            products = await self.bot.db.list_products()
            lines: list[str] = []
            for p in products:
                stock = ""
                if p.get("requires_key"):
                    stock = f" • 🔑 {await self.bot.db.count_available_keys(p['id'])} chave(s)"
                dot = "🟢" if p.get("is_active") else "⚪"
                lines.append(f"{dot} **{truncate(p['name'], 60)}** — {money(p['price'])} • v{p.get('version')}{stock}")
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        body = "\n".join(lines) or "Nenhum template cadastrado ainda. Use `/adicionar-template`."
        embed = brand_embed(self.bot.cfg, title="🗂️ Templates cadastrados", description=truncate(body, 4000))
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="adicionar-chaves", description="[Equipe] Adiciona chaves de licença ao estoque de um template.")
    @app_commands.describe(produto="Template que entrega chave única")
    @app_commands.autocomplete(produto=product_autocomplete)
    @app_commands.guild_only()
    @admin_only()
    async def adicionar_chaves(self, interaction: discord.Interaction, produto: str) -> None:
        try:
            product = await self.bot.db.get_product(produto)
        except DatabaseError:
            await reply(interaction, DB_DOWN)
            return
        if product is None:
            await reply(interaction, "Template não encontrado. Escolha um item da lista de sugestões.")
            return
        if not product.get("requires_key"):
            await reply(
                interaction,
                f"**{product['name']}** não está configurado para entregar chaves. "
                "Ative com `/editar-template` (`requer_chave: True`).",
            )
            return
        await interaction.response.send_modal(AddKeysModal(self.bot, product))

    # ------------------------------------------------------------------ #
    # Gestão de pedido dentro do canal
    # ------------------------------------------------------------------ #
    @app_commands.command(name="fechar-pedido", description="[Equipe] Encerra o canal de um pedido pago/cancelado (arquivar ou apagar).")
    @app_commands.describe(modo="O que fazer com o canal")
    @app_commands.choices(
        modo=[
            app_commands.Choice(name="Arquivar (mantém o histórico, bloqueia o cliente)", value="archive"),
            app_commands.Choice(name="Apagar canal", value="delete"),
        ]
    )
    @app_commands.guild_only()
    @admin_only()
    async def fechar_pedido(self, interaction: discord.Interaction, modo: app_commands.Choice[str]) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            await reply(interaction, "Use este comando dentro do canal do pedido.")
            return
        await interaction.response.defer(ephemeral=True)
        result = await self.bot.order_service.close_order_channel(
            interaction.channel, modo.value, interaction.user.display_name
        )
        await interaction.followup.send(result.message, ephemeral=True)

    @app_commands.command(name="reenviar-entrega", description="[Equipe] Reenvia a entrega do pedido deste canal.")
    @app_commands.guild_only()
    @admin_only()
    async def reenviar_entrega(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        try:
            order = await self.bot.db.get_order_by_channel(str(interaction.channel_id))
        except DatabaseError:
            await interaction.followup.send(DB_DOWN)
            return
        if order is None:
            await interaction.followup.send("Use este comando dentro do canal de um pedido.")
            return
        result = await self.bot.order_service.resend_delivery(order["id"], interaction.user.display_name)
        await interaction.followup.send(result.message)

    # ------------------------------------------------------------------ #
    # Diagnóstico do Pix
    # ------------------------------------------------------------------ #
    @app_commands.command(name="testar-pix", description="[Equipe] Gera um Pix de teste com a sua configuração para conferir no app do banco.")
    @app_commands.describe(valor="Valor de teste em reais (padrão: 1,00)")
    @app_commands.guild_only()
    @admin_only()
    async def testar_pix(self, interaction: discord.Interaction, valor: app_commands.Range[float, 0.01, 1000.0] = 1.0) -> None:
        cfg = self.bot.cfg
        try:
            payload = build_pix_payload(
                key=cfg.pix_key,
                receiver_name=cfg.pix_receiver_name,
                receiver_city=cfg.pix_receiver_city,
                amount=valor,
                txid=f"{cfg.pix_txid_prefix}TESTE",
            )
        except PixError as exc:
            await reply(interaction, f"❌ Configuração Pix inválida: {exc}")
            return
        problems = validate_pix_payload(payload)
        info = describe_pix_payload(payload)
        status = "✅ Payload válido (CRC16 OK)" if not problems else "❌ " + "; ".join(problems)
        await interaction.response.send_message(
            f"{status}\n**Recebedor:** {info['name']} • **Cidade:** {info['city']} • **Valor:** {money(valor)}\n"
            "Cole o código abaixo no app do seu banco e confira se o nome e o valor aparecem corretos "
            "(não precisa pagar):",
            ephemeral=True,
        )
        await interaction.followup.send(payload, ephemeral=True)


async def setup(bot: "WhiteLabelBot") -> None:
    await bot.add_cog(AdminCog(bot))
