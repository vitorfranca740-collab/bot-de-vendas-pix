"""Entrypoint do bot White-Label de vendas (Discord + Pix + Supabase)."""
from __future__ import annotations

import asyncio
import logging
import sys
import uuid

import discord
from discord import app_commands
from discord.ext import commands

from config import ConfigError, Settings, load_settings
from database.supabase_client import Database, DatabaseError
from services.order_service import OrderService
from services.payment_service import PaymentService
from utils.checks import NotAdminError
from utils.responses import reply
from views.order_channel_view import PixOrderView
from views.rating_view import RatingView

log = logging.getLogger("wl.main")

EXTENSIONS = ("cogs.store", "cogs.admin", "cogs.payments")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
        force=True,
    )
    logging.getLogger("discord").setLevel(logging.WARNING)
    for noisy in ("httpx", "httpcore", "hpack", "postgrest", "supabase"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class WhiteLabelBot(commands.Bot):
    def __init__(self, cfg: Settings, db: Database) -> None:
        # Nenhuma intent privilegiada é necessária: tudo funciona por slash commands e botões.
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=discord.Intents.default(),
            help_command=None,
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.cfg = cfg
        self.db = db
        self.payments = PaymentService(self)  # precisa existir antes do OrderService ser usado
        self.order_service = OrderService(self)

    async def setup_hook(self) -> None:
        for extension in EXTENSIONS:
            await self.load_extension(extension)

        # Botões do canal do pedido continuam funcionando depois de reiniciar o bot.
        self.add_view(PixOrderView(self, with_card=self.payments.automatic, automatic=self.payments.automatic))
        self.add_view(RatingView(self))
        self.tree.on_error = self.on_app_command_error

        try:
            if self.cfg.guild_id:
                guild = discord.Object(id=self.cfg.guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("%s comando(s) sincronizado(s) no servidor %s (instantâneo).", len(synced), self.cfg.guild_id)
            else:
                synced = await self.tree.sync()
                log.info("%s comando(s) sincronizado(s) globalmente (pode levar alguns minutos).", len(synced))
        except discord.HTTPException:
            log.exception("Falha ao sincronizar os comandos de barra.")

    async def on_ready(self) -> None:
        assert self.user is not None
        log.info("✅ Online como %s (%s) • %s servidor(es)", self.user, self.user.id, len(self.guilds))
        await self.change_presence(
            activity=discord.Activity(type=discord.ActivityType.watching, name=f"{self.cfg.brand_name} • /comprar")
        )

    async def on_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, NotAdminError):
            await reply(interaction, f"🔒 {error}")
            return
        if isinstance(error, app_commands.CommandOnCooldown):
            await reply(interaction, f"⏳ Calma! Tente de novo em {error.retry_after:.0f}s.")
            return
        if isinstance(error, app_commands.CheckFailure):
            await reply(interaction, "🔒 Você não pode usar este comando aqui.")
            return

        error_id = uuid.uuid4().hex[:8]
        command = interaction.command.qualified_name if interaction.command else "?"
        log.error("Erro inesperado no comando /%s [erro %s]", command, error_id, exc_info=error)
        await reply(interaction, f"⚠️ Ocorreu um erro inesperado (código `{error_id}`). Avise a equipe.")


async def run() -> None:
    setup_logging()
    try:
        cfg = load_settings()
    except ConfigError as exc:
        log.critical("%s", exc)
        raise SystemExit(1) from exc

    db = Database(cfg.supabase_url, cfg.supabase_key)
    try:
        await db.ping()
    except DatabaseError as exc:
        log.critical(
            "Não consegui acessar o Supabase. Confira SUPABASE_URL / SUPABASE_KEY (service_role) e se o "
            "database/schema.sql foi executado no SQL Editor. Detalhe: %s",
            exc,
        )
        raise SystemExit(1) from exc

    bot = WhiteLabelBot(cfg, db)
    async with bot:
        try:
            await bot.start(cfg.discord_token)
        except discord.LoginFailure:
            log.critical("DISCORD_TOKEN inválido. Gere um novo em Developer Portal > Bot > Reset Token.")
            raise SystemExit(1) from None


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
