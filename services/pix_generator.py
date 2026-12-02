"""Gerador e validador de Pix Copia e Cola (BR Code / EMV-QRPS) no padrão do Banco Central.

Este módulo é puro (sem dependências externas) para ser fácil de testar.

Estrutura gerada (ordem das tags):
    00 Payload Format Indicator ........ "01"
    01 Point of Initiation Method ...... "11" (QR estático reutilizável, com valor)
    26 Merchant Account Information
         00 GUI ........................ "br.gov.bcb.pix"
         01 Chave Pix
         02 Descrição (opcional)
    52 Merchant Category Code .......... "0000"
    53 Moeda ........................... "986" (BRL)
    54 Valor ........................... "0.00"
    58 País ............................ "BR"
    59 Nome do recebedor ............... sem acentos, até 25 caracteres
    60 Cidade do recebedor ............. sem acentos, até 15 caracteres
    62 Additional Data Field
         05 TXID (alfanumérico, até 25)
    63 CRC16-CCITT (poly 0x1021, init 0xFFFF)
"""
from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

GUI = "br.gov.bcb.pix"
MAX_AMOUNT = Decimal("9999999999.99")

_RE_CPF = re.compile(r"^\d{3}\.?\d{3}\.?\d{3}-?\d{2}$")
_RE_CNPJ = re.compile(r"^\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}$")
_RE_UUID = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_RE_EMAIL = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
_RE_PHONE = re.compile(r"^\+\d{10,14}$")


class PixError(ValueError):
    """Erro de configuração ou de dados ao gerar/validar um Pix."""


# --------------------------------------------------------------------------- #
# Utilitários
# --------------------------------------------------------------------------- #
def crc16_ccitt(data: str | bytes) -> str:
    """CRC16-CCITT (FALSE): polinômio 0x1021, valor inicial 0xFFFF. Retorna 4 hex maiúsculos."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if (crc & 0x8000) else (crc << 1)
            crc &= 0xFFFF
    return f"{crc:04X}"


def sanitize_text(text: str | None, max_len: int, fallback: str = "NA") -> str:
    """Remove acentos/símbolos, deixa MAIÚSCULO e limita o tamanho (campos 59 e 60)."""
    normalized = unicodedata.normalize("NFKD", text or "")
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    cleaned = re.sub(r"[^A-Za-z0-9 ]+", " ", ascii_text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().upper()
    cleaned = cleaned[:max_len].strip()
    return cleaned or fallback


def sanitize_txid(txid: str | None) -> str:
    """TXID: somente A-Z a-z 0-9, de 1 a 25 caracteres. '***' = sem identificador."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", txid or "")[:25]
    return cleaned or "***"


def build_txid(order_number: int, user_id: int | str, prefix: str = "WL") -> str:
    """Identificador rastreável: prefixo + nº do pedido + final do ID do usuário (≤ 25 chars)."""
    prefix = re.sub(r"[^A-Za-z0-9]", "", prefix or "")[:6]
    suffix = re.sub(r"\D", "", str(user_id))[-6:]
    return sanitize_txid(f"{prefix}{int(order_number):06d}U{suffix}")


def normalize_pix_key(key: str | None) -> str:
    """Valida o formato da chave e devolve a forma canônica usada no BR Code."""
    value = (key or "").strip()
    if not value:
        raise PixError("A chave Pix está vazia.")
    if _RE_CPF.match(value) or _RE_CNPJ.match(value):
        return re.sub(r"\D", "", value)
    if _RE_UUID.match(value):
        return value.lower()
    if _RE_EMAIL.match(value):
        return value.lower()
    if _RE_PHONE.match(value):
        return value
    raise PixError(
        "Chave Pix em formato inválido. Use CPF/CNPJ (só números), e-mail, "
        "telefone no formato +5511999999999 ou chave aleatória (UUID)."
    )


def format_amount(amount: Any) -> str:
    """Formata o valor como '0.00' (ponto decimal, 2 casas)."""
    try:
        value = Decimal(str(amount))
    except InvalidOperation as exc:
        raise PixError(f"Valor inválido: {amount!r}") from exc
    value = value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if value <= 0:
        raise PixError("O valor do Pix precisa ser maior que zero.")
    if value > MAX_AMOUNT:
        raise PixError("O valor do Pix excede o limite do BR Code.")
    return f"{value:.2f}"


def _tlv(tag: str, value: str) -> str:
    if not value.isascii():
        raise PixError(f"A tag {tag} contém caracteres não-ASCII.")
    if len(value) > 99:
        raise PixError(f"A tag {tag} excede 99 caracteres.")
    return f"{tag}{len(value):02d}{value}"


# --------------------------------------------------------------------------- #
# Geração
# --------------------------------------------------------------------------- #
def build_pix_payload(
    *,
    key: str,
    receiver_name: str,
    receiver_city: str,
    amount: Any | None = None,
    txid: str | None = "***",
    description: str | None = None,
) -> str:
    """Monta o Pix Copia e Cola completo (com CRC16 válido)."""
    merchant_info = _tlv("00", GUI) + _tlv("01", normalize_pix_key(key))
    if description:
        merchant_info += _tlv("02", sanitize_text(description, 40, fallback="PIX"))
    if len(merchant_info) > 99:
        raise PixError("Chave Pix + descrição excedem o limite de 99 caracteres da tag 26.")

    parts = [
        _tlv("00", "01"),
        _tlv("01", "11"),
        _tlv("26", merchant_info),
        _tlv("52", "0000"),
        _tlv("53", "986"),
    ]
    if amount is not None:
        parts.append(_tlv("54", format_amount(amount)))
    parts += [
        _tlv("58", "BR"),
        _tlv("59", sanitize_text(receiver_name, 25, fallback="RECEBEDOR")),
        _tlv("60", sanitize_text(receiver_city, 15, fallback="BRASIL")),
        _tlv("62", _tlv("05", sanitize_txid(txid))),
    ]
    body = "".join(parts) + "6304"
    return body + crc16_ccitt(body)


# --------------------------------------------------------------------------- #
# Leitura / validação
# --------------------------------------------------------------------------- #
def parse_tlv(data: str) -> list[tuple[str, str]]:
    """Decodifica uma sequência TLV (tag de 2 dígitos + tamanho de 2 dígitos + valor)."""
    items: list[tuple[str, str]] = []
    i = 0
    while i < len(data):
        if i + 4 > len(data):
            raise PixError("Estrutura TLV truncada.")
        tag, length_raw = data[i : i + 2], data[i + 2 : i + 4]
        if not (tag.isdigit() and length_raw.isdigit()):
            raise PixError(f"Cabeçalho TLV inválido na posição {i}.")
        length = int(length_raw)
        value = data[i + 4 : i + 4 + length]
        if len(value) != length:
            raise PixError(f"Valor da tag {tag} menor que o tamanho declarado.")
        items.append((tag, value))
        i += 4 + length
    return items


def validate_pix_payload(payload: str) -> list[str]:
    """Retorna a lista de problemas encontrados (lista vazia = payload válido)."""
    errors: list[str] = []
    payload = (payload or "").strip()

    if not payload.startswith("000201"):
        errors.append("Não começa com 000201 (Payload Format Indicator).")
    if len(payload) < 12 or payload[-8:-4] != "6304":
        errors.append("Não termina com a tag 6304 + CRC.")
        return errors

    expected_crc = crc16_ccitt(payload[:-4])
    if payload[-4:].upper() != expected_crc:
        errors.append(f"CRC16 inválido (esperado {expected_crc}, recebido {payload[-4:]}).")

    try:
        top = dict(parse_tlv(payload))
    except PixError as exc:
        errors.append(str(exc))
        return errors

    if top.get("53") != "986":
        errors.append("Moeda (tag 53) deve ser 986.")
    if top.get("58") != "BR":
        errors.append("País (tag 58) deve ser BR.")
    for tag, label in (("59", "nome do recebedor"), ("60", "cidade do recebedor")):
        if not top.get(tag):
            errors.append(f"Falta a tag {tag} ({label}).")
    if len(top.get("59", "")) > 25:
        errors.append("Nome do recebedor excede 25 caracteres.")
    if len(top.get("60", "")) > 15:
        errors.append("Cidade do recebedor excede 15 caracteres.")
    if "54" in top and not re.fullmatch(r"\d{1,10}\.\d{2}", top["54"]):
        errors.append("Valor (tag 54) fora do formato 0.00.")

    if "26" not in top:
        errors.append("Falta a tag 26 (Merchant Account Information).")
    else:
        try:
            merchant = dict(parse_tlv(top["26"]))
            if merchant.get("00", "").lower() != GUI:
                errors.append("GUI da tag 26 deve ser br.gov.bcb.pix.")
            if not merchant.get("01"):
                errors.append("Falta a chave Pix (tag 26/01).")
        except PixError as exc:
            errors.append(f"Tag 26 inválida: {exc}")

    if "62" in top:
        try:
            extra = dict(parse_tlv(top["62"]))
            if not re.fullmatch(r"[A-Za-z0-9]{1,25}|\*\*\*", extra.get("05", "")):
                errors.append("TXID (62/05) inválido.")
        except PixError as exc:
            errors.append(f"Tag 62 inválida: {exc}")
    else:
        errors.append("Falta a tag 62 (TXID).")

    return errors


def is_valid_pix_payload(payload: str) -> bool:
    return not validate_pix_payload(payload)


def describe_pix_payload(payload: str) -> dict[str, str | None]:
    """Extrai os campos principais de um payload (útil para conferência/diagnóstico)."""
    top = dict(parse_tlv(payload.strip()))
    merchant = dict(parse_tlv(top.get("26", "")))
    extra = dict(parse_tlv(top.get("62", "")))
    return {
        "key": merchant.get("01"),
        "name": top.get("59"),
        "city": top.get("60"),
        "amount": top.get("54"),
        "txid": extra.get("05"),
    }
