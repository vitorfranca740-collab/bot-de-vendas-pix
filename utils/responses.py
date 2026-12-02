"""Helpers para responder interações sem estourar 'Interaction already acknowledged'."""
from __future__ import annotations

import logging
from typing import Any

import discord

log = logging.getLogger("wl.responses")


async def reply(interaction: discord.Interaction, content: str | None = None, **kwargs: Any) -> None:
    """Responde de forma efêmera, usando response ou followup conforme o estado da interação."""
    kwargs.setdefault("ephemeral", True)
    try:
        if interaction.response.is_done():
            await interaction.followup.send(content, **kwargs)
        else:
            await interaction.response.send_message(content, **kwargs)
    except discord.HTTPException:
        log.warning("Não consegui responder à interação %s", interaction.id, exc_info=True)
