"""Verificações de permissão (equipe administrativa)."""
from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands

if TYPE_CHECKING:
    from config import Settings


class NotAdminError(app_commands.CheckFailure):
    """Usuário sem permissão de equipe."""


def is_admin_member(member: discord.abc.User | None, cfg: "Settings") -> bool:
    """Admin = permissão 'Administrador' no servidor OU cargo configurado (ID ou nome)."""
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator:
        return True
    for role in member.roles:
        if cfg.admin_role_id and role.id == cfg.admin_role_id:
            return True
        if role.name.casefold() == cfg.admin_role_name.casefold():
            return True
    return False


def find_admin_role(guild: discord.Guild, cfg: "Settings") -> discord.Role | None:
    if cfg.admin_role_id:
        role = guild.get_role(cfg.admin_role_id)
        if role:
            return role
    return discord.utils.find(lambda r: r.name.casefold() == cfg.admin_role_name.casefold(), guild.roles)


def admin_only():
    """Decorator para slash commands restritos à equipe."""

    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise NotAdminError("Use este comando dentro de um servidor.")
        if not is_admin_member(interaction.user, interaction.client.cfg):  # type: ignore[attr-defined]
            raise NotAdminError("Apenas a equipe administrativa pode usar este comando.")
        return True

    return app_commands.check(predicate)
