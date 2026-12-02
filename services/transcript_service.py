"""Transcrição (histórico) do canal do pedido em um arquivo HTML simples, guardado nos logs."""
from __future__ import annotations

import html
from typing import Any

from utils.formatting import parse_dt


def render_transcript(order: dict[str, Any], messages: list[dict[str, Any]], brand: str) -> str:
    """Monta o HTML. `messages`: [{author, bot, created_at, content, attachments[], embeds[]}]."""
    rows: list[str] = []
    for m in messages:
        when = parse_dt(m.get("created_at"))
        stamp = when.strftime("%d/%m/%Y %H:%M:%S UTC") if when else ""
        body = html.escape(m.get("content") or "").replace("\n", "<br>")
        extras = [f"<em>[embed] {html.escape(t)}</em>" for t in m.get("embeds", []) if t]
        extras += [
            f'<a href="{html.escape(u, quote=True)}">📎 anexo</a>' for u in m.get("attachments", []) if u
        ]
        tag = ' <span class="bot">BOT</span>' if m.get("bot") else ""
        rows.append(
            f'<div class="m"><b>{html.escape(str(m.get("author") or "?"))}</b>{tag} '
            f'<small>{html.escape(stamp)}</small><div>{body}</div>'
            + ("<div>" + " ".join(extras) + "</div>" if extras else "")
            + "</div>"
        )
    title = f"{html.escape(brand)} — Pedido #{order.get('order_number')} ({html.escape(str(order.get('product_name') or ''))})"
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        f"<title>{title}</title><style>"
        "body{font:14px system-ui,sans-serif;background:#313338;color:#dbdee1;max-width:820px;margin:auto;padding:16px}"
        ".m{padding:8px 0;border-bottom:1px solid #3f4147}small{color:#949ba4;margin-left:6px}"
        ".bot{background:#5865f2;color:#fff;font-size:10px;border-radius:3px;padding:1px 4px}a{color:#00a8fc}"
        f"</style></head><body><h2>{title}</h2><p>Status: {html.escape(str(order.get('status')))} · "
        f"Valor: R$ {html.escape(str(order.get('amount')))}</p>" + "".join(rows) + "</body></html>"
    )


async def collect_messages(channel, limit: int = 1000) -> list[dict[str, Any]]:
    """Lê o histórico do canal (do mais antigo ao mais novo) e converte em dicionários simples."""
    out: list[dict[str, Any]] = []
    async for msg in channel.history(limit=limit, oldest_first=True):
        out.append(
            {
                "author": getattr(msg.author, "display_name", str(msg.author)),
                "bot": bool(getattr(msg.author, "bot", False)),
                "created_at": msg.created_at,
                "content": msg.content,
                "attachments": [a.url for a in msg.attachments],
                "embeds": [e.title or e.description or "" for e in msg.embeds],
            }
        )
    return out
