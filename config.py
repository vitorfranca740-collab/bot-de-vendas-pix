"""Configuração central e identidade White-Label.

TUDO que muda de uma marca para outra vem das variáveis de ambiente (.env).
Nenhum outro arquivo deve ter nome de marca, cor ou dados Pix escritos no código.

Também aceita os nomes de variáveis do tutorial original (CHAVE_PIX, NOME_RECEBEDOR,
CIDADE_RECEBEDOR, CARGO_ADMIN_ID) para quem já tem um .env antigo.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from services.pix_generator import PixError, normalize_pix_key

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


class ConfigError(RuntimeError):
    """Erro de configuração (mensagem já pronta para mostrar ao dono do bot)."""


def _first(*names: str) -> str | None:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip():
            return value.strip()
    return None


def _opt_int(names: tuple[str, ...], errors: list[str]) -> int | None:
    raw = _first(*names)
    if raw is None:
        return None
    try:
        return int(raw)
    except ValueError:
        errors.append(f"{names[0]} deve ser um número inteiro (recebido: {raw!r}).")
        return None


def _int(names: tuple[str, ...], default: int, errors: list[str], minimum: int = 0) -> int:
    value = _opt_int(names, errors)
    if value is None:
        return default
    if value < minimum:
        errors.append(f"{names[0]} deve ser >= {minimum}.")
        return default
    return value


def _hex_color(raw: str | None, errors: list[str]) -> int:
    default = 0x5865F2
    if raw is None:
        return default
    cleaned = raw.strip().lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", cleaned):
        errors.append(f"BRAND_COLOR_HEX inválida: {raw!r} (use algo como #5865F2).")
        return default
    return int(cleaned, 16)


def _opt_url(name: str, errors: list[str]) -> str | None:
    value = _first(name)
    if value is None:
        return None
    if not re.match(r"^https?://\S+$", value):
        errors.append(f"{name} precisa ser uma URL http(s) válida.")
        return None
    return value


@dataclass(frozen=True)
class Settings:
    # Discord
    discord_token: str
    guild_id: int | None
    # Supabase
    supabase_url: str
    supabase_key: str
    # Pix
    pix_key: str
    pix_receiver_name: str
    pix_receiver_city: str
    pix_txid_prefix: str
    # Identidade White-Label
    brand_name: str
    brand_footer: str
    brand_color: int
    brand_logo_url: str | None
    brand_banner_url: str | None
    brand_support_text: str
    # Administração / canais
    admin_role_name: str
    admin_role_id: int | None
    orders_category_id: int | None
    logs_channel_id: int | None
    # Regras de negócio
    order_expire_hours: int
    max_open_orders: int
    cancelled_channel_delete_seconds: int
    # Pagamento automático (Mercado Pago). Vazio = modo manual (Pix estático + confirmação pela equipe).
    mp_access_token: str | None
    mp_payer_email: str
    mp_poll_seconds: int
    # Avaliações, cargos e proteção
    reviews_channel_id: int | None
    customer_role_id: int | None
    vip_role_id: int | None
    vip_min_orders: int
    abuse_max_abandoned: int
    abuse_window_hours: int

    @property
    def auto_payments(self) -> bool:
        return bool(self.mp_access_token)


def load_settings() -> Settings:
    errors: list[str] = []

    token = _first("DISCORD_TOKEN")
    if not token:
        errors.append("DISCORD_TOKEN não definido (token do bot no Developer Portal).")

    supabase_url = _first("SUPABASE_URL")
    if not supabase_url:
        errors.append("SUPABASE_URL não definido.")
    elif not supabase_url.startswith("https://"):
        errors.append("SUPABASE_URL deve começar com https:// (Project URL do Supabase).")

    supabase_key = _first("SUPABASE_KEY", "SUPABASE_SERVICE_KEY")
    if not supabase_key:
        errors.append("SUPABASE_KEY não definido (use a chave service_role).")

    mp_token = _first("MP_ACCESS_TOKEN")
    if mp_token and not re.fullmatch(r"(APP_USR|TEST)-[A-Za-z0-9_-]{20,}", mp_token):
        errors.append("MP_ACCESS_TOKEN parece inválido (o Access Token começa com APP_USR- ou TEST-).")

    # Com Mercado Pago o Pix estático é só reserva (opcional); sem ele, é obrigatório.
    manual_required = not mp_token
    pix_key_raw = _first("PIX_KEY", "CHAVE_PIX")
    pix_key = ""
    if not pix_key_raw:
        if manual_required:
            errors.append("PIX_KEY não definido (chave Pix que vai receber os pagamentos).")
    else:
        try:
            pix_key = normalize_pix_key(pix_key_raw)
        except PixError as exc:
            errors.append(f"PIX_KEY inválida: {exc}")

    receiver_name = _first("PIX_RECEIVER_NAME", "NOME_RECEBEDOR")
    if not receiver_name and (manual_required or pix_key):
        errors.append("PIX_RECEIVER_NAME não definido (nome do recebedor).")
    receiver_city = _first("PIX_RECEIVER_CITY", "CIDADE_RECEBEDOR")
    if not receiver_city and (manual_required or pix_key):
        errors.append("PIX_RECEIVER_CITY não definido (cidade do recebedor).")

    prefix = re.sub(r"[^A-Za-z0-9]", "", _first("PIX_TXID_PREFIX") or "WL")[:6] or "WL"

    settings = Settings(
        discord_token=token or "",
        guild_id=_opt_int(("GUILD_ID",), errors),
        supabase_url=(supabase_url or "").rstrip("/"),
        supabase_key=supabase_key or "",
        pix_key=pix_key,
        pix_receiver_name=receiver_name or "",
        pix_receiver_city=receiver_city or "",
        pix_txid_prefix=prefix,
        brand_name=_first("BRAND_NAME") or "Minha Loja",
        brand_footer=_first("BRAND_FOOTER") or "Obrigado pela preferência!",
        brand_color=_hex_color(_first("BRAND_COLOR_HEX"), errors),
        brand_logo_url=_opt_url("BRAND_LOGO_URL", errors),
        brand_banner_url=_opt_url("BRAND_BANNER_URL", errors),
        brand_support_text=_first("BRAND_SUPPORT_TEXT")
        or "Após pagar, envie o comprovante neste canal e aguarde a confirmação da equipe.",
        admin_role_name=_first("ADMIN_ROLE_NAME") or "Admin",
        admin_role_id=_opt_int(("ADMIN_ROLE_ID", "CARGO_ADMIN_ID"), errors),
        orders_category_id=_opt_int(("ORDERS_CATEGORY_ID",), errors),
        logs_channel_id=_opt_int(("LOGS_CHANNEL_ID",), errors),
        order_expire_hours=_int(("ORDER_EXPIRE_HOURS",), 24, errors),
        max_open_orders=_int(("MAX_OPEN_ORDERS",), 3, errors, minimum=1),
        cancelled_channel_delete_seconds=_int(("CANCELLED_CHANNEL_DELETE_SECONDS",), 30, errors),
        mp_access_token=mp_token,
        mp_payer_email=_first("MP_PAYER_EMAIL") or "cliente@email.com",
        mp_poll_seconds=_int(("MP_POLL_SECONDS",), 20, errors, minimum=10),
        reviews_channel_id=_opt_int(("REVIEWS_CHANNEL_ID",), errors),
        customer_role_id=_opt_int(("CUSTOMER_ROLE_ID",), errors),
        vip_role_id=_opt_int(("VIP_ROLE_ID",), errors),
        vip_min_orders=_int(("VIP_MIN_ORDERS",), 3, errors, minimum=1),
        abuse_max_abandoned=_int(("ABUSE_MAX_ABANDONED",), 3, errors),
        abuse_window_hours=_int(("ABUSE_WINDOW_HOURS",), 24, errors, minimum=1),
    )

    if errors:
        bullet_list = "\n".join(f"  • {e}" for e in errors)
        raise ConfigError(
            "Configuração inválida. Corrija o arquivo .env (veja .env.example):\n" + bullet_list
        )
    return settings
