"""Tarefa em segundo plano: confere os pagamentos pendentes no Mercado Pago (sem webhook, sem URL pública)."""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from discord.ext import commands, tasks

if TYPE_CHECKING:
    from main import WhiteLabelBot

log = logging.getLogger("wl.payments")


class PaymentsCog(commands.Cog):
    def __init__(self, bot: "WhiteLabelBot") -> None:
        self.bot = bot
        self._failures = 0
        if bot.payments.automatic:
            self.poll.change_interval(seconds=bot.cfg.mp_poll_seconds)
            self.poll.start()
        else:
            log.info("Modo manual: sem Mercado Pago, a equipe confirma os pagamentos em /pedidos.")

    def cog_unload(self) -> None:
        self.poll.cancel()

    @tasks.loop(seconds=20)
    async def poll(self) -> None:
        try:
            await self.bot.payments.sync_pending()
            self._failures = 0
        except Exception:  # noqa: BLE001 - o loop nunca pode morrer
            self._failures += 1
            if self._failures in (1, 5) or self._failures % 30 == 0:
                log.warning("Falha ao conferir pagamentos (%sx seguidas).", self._failures, exc_info=True)

    @poll.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: "WhiteLabelBot") -> None:
    await bot.add_cog(PaymentsCog(bot))
