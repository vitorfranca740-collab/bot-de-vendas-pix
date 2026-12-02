"""Camada de acesso a dados (Supabase). Toda a comunicação com o banco passa por aqui.

O cliente oficial do Supabase é síncrono, então cada chamada roda em uma thread
(`asyncio.to_thread`) para nunca travar o loop de eventos do Discord.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from supabase import Client, create_client

from utils.formatting import utcnow_iso

log = logging.getLogger("wl.db")

PAGE = 1000


class DatabaseError(RuntimeError):
    """Falha ao falar com o Supabase (detalhes completos ficam no log)."""


class Database:
    def __init__(self, url: str, key: str) -> None:
        self._client: Client = create_client(url, key)

    async def _run(self, label: str, fn: Callable[[], Any]) -> Any:
        try:
            return await asyncio.to_thread(fn)
        except Exception as exc:  # noqa: BLE001
            log.exception("Erro no Supabase (%s)", label)
            raise DatabaseError(f"{label}: {exc}") from exc

    @staticmethod
    def _first(rows: list[dict[str, Any]] | None) -> dict[str, Any] | None:
        return rows[0] if rows else None

    # ------------------------------------------------------------------ #
    # Saúde
    # ------------------------------------------------------------------ #
    async def ping(self) -> None:
        """Confere se as tabelas existem (schema.sql executado)."""
        for table in ("products", "orders", "delivery_keys", "event_logs", "coupons", "reviews"):
            await self._run(
                f"ping:{table}",
                lambda t=table: self._client.table(t).select("*").limit(1).execute(),
            )

    # ------------------------------------------------------------------ #
    # Produtos
    # ------------------------------------------------------------------ #
    async def list_products(self, active_only: bool = False) -> list[dict[str, Any]]:
        def query() -> list[dict[str, Any]]:
            qb = self._client.table("products").select("*")
            if active_only:
                qb = qb.eq("is_active", True)
            return qb.order("sort_order").order("created_at").execute().data

        return await self._run("list_products", query)

    async def get_product(self, product_id: str | None) -> dict[str, Any] | None:
        if not product_id:
            return None
        rows = await self._run(
            "get_product",
            lambda: self._client.table("products").select("*").eq("id", product_id).limit(1).execute().data,
        )
        return self._first(rows)

    async def create_product(self, data: dict[str, Any]) -> dict[str, Any]:
        rows = await self._run(
            "create_product", lambda: self._client.table("products").insert(data).execute().data
        )
        if not rows:
            raise DatabaseError("create_product: o Supabase não retornou o registro criado.")
        return rows[0]

    async def update_product(self, product_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        payload = {**changes, "updated_at": utcnow_iso()}
        rows = await self._run(
            "update_product",
            lambda: self._client.table("products").update(payload).eq("id", product_id).execute().data,
        )
        return self._first(rows)

    # ------------------------------------------------------------------ #
    # Chaves / licenças de entrega
    # ------------------------------------------------------------------ #
    async def add_delivery_keys(self, product_id: str, keys: list[str]) -> int:
        """Insere chaves ignorando duplicadas. Retorna quantas foram realmente adicionadas."""
        added = 0
        for start in range(0, len(keys), 200):
            chunk = [{"product_id": product_id, "key_value": k} for k in keys[start : start + 200]]
            rows = await self._run(
                "add_delivery_keys",
                lambda c=chunk: self._client.table("delivery_keys")
                .upsert(c, on_conflict="product_id,key_value", ignore_duplicates=True)
                .execute()
                .data,
            )
            added += len(rows or [])
        return added

    async def count_available_keys(self, product_id: str) -> int:
        resp = await self._run(
            "count_available_keys",
            lambda: self._client.table("delivery_keys")
            .select("id", count="exact")
            .eq("product_id", product_id)
            .eq("is_used", False)
            .limit(1)
            .execute(),
        )
        return int(resp.count or 0)

    async def claim_delivery_key(self, product_id: str, order_id: str) -> dict[str, Any] | None:
        """Reserva 1 chave livre de forma atômica (o UPDATE só vale se ainda estiver livre)."""
        for _ in range(5):
            rows = await self._run(
                "claim_key:select",
                lambda: self._client.table("delivery_keys")
                .select("id")
                .eq("product_id", product_id)
                .eq("is_used", False)
                .order("created_at")
                .limit(1)
                .execute()
                .data,
            )
            candidate = self._first(rows)
            if candidate is None:
                return None
            claimed = await self._run(
                "claim_key:update",
                lambda cid=candidate["id"]: self._client.table("delivery_keys")
                .update({"is_used": True, "used_by_order_id": order_id, "used_at": utcnow_iso()})
                .eq("id", cid)
                .eq("is_used", False)
                .execute()
                .data,
            )
            if claimed:
                return claimed[0]
        return None

    async def release_delivery_key(self, key_id: str) -> None:
        await self._run(
            "release_key",
            lambda: self._client.table("delivery_keys")
            .update({"is_used": False, "used_by_order_id": None, "used_at": None})
            .eq("id", key_id)
            .execute(),
        )

    async def get_key_for_order(self, order_id: str) -> dict[str, Any] | None:
        rows = await self._run(
            "get_key_for_order",
            lambda: self._client.table("delivery_keys")
            .select("*")
            .eq("used_by_order_id", order_id)
            .limit(1)
            .execute()
            .data,
        )
        return self._first(rows)

    # ------------------------------------------------------------------ #
    # Pedidos
    # ------------------------------------------------------------------ #
    async def create_order(self, data: dict[str, Any]) -> dict[str, Any]:
        rows = await self._run(
            "create_order", lambda: self._client.table("orders").insert(data).execute().data
        )
        if not rows:
            raise DatabaseError("create_order: o Supabase não retornou o pedido criado.")
        return rows[0]

    async def get_order(self, order_id: str) -> dict[str, Any] | None:
        rows = await self._run(
            "get_order",
            lambda: self._client.table("orders").select("*").eq("id", order_id).limit(1).execute().data,
        )
        return self._first(rows)

    async def get_order_by_channel(self, channel_id: str) -> dict[str, Any] | None:
        rows = await self._run(
            "get_order_by_channel",
            lambda: self._client.table("orders")
            .select("*")
            .eq("channel_id", channel_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
            .data,
        )
        return self._first(rows)

    async def update_order(self, order_id: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        payload = {**changes, "updated_at": utcnow_iso()}
        rows = await self._run(
            "update_order",
            lambda: self._client.table("orders").update(payload).eq("id", order_id).execute().data,
        )
        return self._first(rows)

    async def claim_order_status(
        self, order_id: str, from_status: str, to_status: str, changes: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        """Transição atômica de status. Retorna o pedido atualizado ou None se já mudou.

        É isto que impede dois admins (ou um duplo clique) de confirmarem/cancelarem o mesmo pedido.
        """
        payload = {**(changes or {}), "status": to_status, "updated_at": utcnow_iso()}
        rows = await self._run(
            "claim_order_status",
            lambda: self._client.table("orders")
            .update(payload)
            .eq("id", order_id)
            .eq("status", from_status)
            .execute()
            .data,
        )
        return self._first(rows)

    async def list_orders(
        self, status: str | None = None, *, limit: int = 1, offset: int = 0, ascending: bool = False
    ) -> list[dict[str, Any]]:
        def query() -> list[dict[str, Any]]:
            qb = self._client.table("orders").select("*")
            if status:
                qb = qb.eq("status", status)
            return (
                qb.order("created_at", desc=not ascending)
                .range(offset, offset + limit - 1)
                .execute()
                .data
            )

        return await self._run("list_orders", query)

    async def count_orders(self, status: str | None = None) -> int:
        def query() -> int:
            qb = self._client.table("orders").select("id", count="exact")
            if status:
                qb = qb.eq("status", status)
            return int(qb.limit(1).execute().count or 0)

        return await self._run("count_orders", query)

    async def list_open_orders_for_user(self, user_id: str, guild_id: str) -> list[dict[str, Any]]:
        return await self._run(
            "list_open_orders_for_user",
            lambda: self._client.table("orders")
            .select("*")
            .eq("user_id", user_id)
            .eq("guild_id", guild_id)
            .eq("status", "pending")
            .execute()
            .data,
        )

    async def list_expired_pending(self, cutoff_iso: str) -> list[dict[str, Any]]:
        return await self._run(
            "list_expired_pending",
            lambda: self._client.table("orders")
            .select("*")
            .eq("status", "pending")
            .lt("created_at", cutoff_iso)
            .limit(100)
            .execute()
            .data,
        )

    async def fetch_paid_orders(self) -> list[dict[str, Any]]:
        """Todos os pedidos pagos (colunas mínimas) para o /dashboard, paginado de 1000 em 1000."""
        results: list[dict[str, Any]] = []
        offset = 0
        while True:
            rows = await self._run(
                "fetch_paid_orders",
                lambda o=offset: self._client.table("orders")
                .select("id,product_name,amount,paid_at")
                .eq("status", "paid")
                .order("paid_at", desc=True)
                .range(o, o + PAGE - 1)
                .execute()
                .data,
            )
            results.extend(rows)
            if len(rows) < PAGE:
                return results
            offset += PAGE

    # ------------------------------------------------------------------ #
    # Logs de eventos
    # ------------------------------------------------------------------ #
    async def insert_event_log(
        self,
        event_type: str,
        message: str,
        order_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        await self._run(
            "insert_event_log",
            lambda: self._client.table("event_logs")
            .insert(
                {
                    "event_type": event_type,
                    "message": message[:1900],
                    "order_id": order_id,
                    "metadata": metadata or {},
                }
            )
            .execute(),
        )

    # ------------------------------------------------------------------ #
    # Pagamento automático (Mercado Pago)
    # ------------------------------------------------------------------ #
    async def list_pending_mp_orders(self) -> list[dict[str, Any]]:
        return await self._run(
            "list_pending_mp_orders",
            lambda: self._client.table("orders")
            .select("*")
            .eq("status", "pending")
            .eq("payment_provider", "mercadopago")
            .order("created_at")
            .limit(200)
            .execute()
            .data,
        )

    async def list_recent_cancelled_mp_orders(self, days: int = 3) -> list[dict[str, Any]]:
        from datetime import timedelta

        from utils.formatting import utcnow

        since = (utcnow() - timedelta(days=days)).isoformat()
        return await self._run(
            "list_recent_cancelled_mp_orders",
            lambda: self._client.table("orders")
            .select("*")
            .eq("status", "cancelled")
            .eq("payment_provider", "mercadopago")
            .is_("late_alerted_at", "null")
            .gte("cancelled_at", since)
            .limit(100)
            .execute()
            .data,
        )

    # ------------------------------------------------------------------ #
    # Cupons
    # ------------------------------------------------------------------ #
    async def get_coupon(self, code: str) -> dict[str, Any] | None:
        rows = await self._run(
            "get_coupon",
            lambda: self._client.table("coupons").select("*").eq("code", code).limit(1).execute().data,
        )
        return self._first(rows)

    async def list_coupons(self) -> list[dict[str, Any]]:
        return await self._run(
            "list_coupons",
            lambda: self._client.table("coupons").select("*").order("created_at", desc=True).limit(50).execute().data,
        )

    async def create_coupon(self, data: dict[str, Any]) -> dict[str, Any]:
        rows = await self._run("create_coupon", lambda: self._client.table("coupons").insert(data).execute().data)
        if not rows:
            raise DatabaseError("create_coupon: o Supabase não retornou o cupom criado.")
        return rows[0]

    async def update_coupon(self, code: str, changes: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._run(
            "update_coupon",
            lambda: self._client.table("coupons").update(changes).eq("code", code).execute().data,
        )
        return self._first(rows)

    async def redeem_coupon(self, coupon: dict[str, Any]) -> bool:
        """Usa 1 vez o cupom de forma atômica: o UPDATE só vale se o contador não mudou nesse meio tempo."""
        used = int(coupon.get("used_count") or 0)
        rows = await self._run(
            "redeem_coupon",
            lambda: self._client.table("coupons")
            .update({"used_count": used + 1})
            .eq("code", coupon["code"])
            .eq("used_count", used)
            .execute()
            .data,
        )
        return bool(rows)

    async def release_coupon(self, code: str) -> None:
        """Devolve 1 uso (pedido cancelado/expirado). Melhor esforço."""
        current = await self.get_coupon(code)
        if current is None or int(current.get("used_count") or 0) <= 0:
            return
        await self.update_coupon(code, {"used_count": int(current["used_count"]) - 1})

    # ------------------------------------------------------------------ #
    # Avaliações
    # ------------------------------------------------------------------ #
    async def upsert_review(self, data: dict[str, Any]) -> dict[str, Any] | None:
        rows = await self._run(
            "upsert_review",
            lambda: self._client.table("reviews").upsert(data, on_conflict="order_id").execute().data,
        )
        return self._first(rows)

    async def get_review_for_order(self, order_id: str) -> dict[str, Any] | None:
        rows = await self._run(
            "get_review_for_order",
            lambda: self._client.table("reviews").select("*").eq("order_id", order_id).limit(1).execute().data,
        )
        return self._first(rows)

    async def review_stats(self) -> tuple[int, float]:
        """(quantidade, nota média)."""
        results: list[int] = []
        offset = 0
        while True:
            rows = await self._run(
                "review_stats",
                lambda o=offset: self._client.table("reviews").select("rating").range(o, o + PAGE - 1).execute().data,
            )
            results.extend(int(r["rating"]) for r in rows)
            if len(rows) < PAGE:
                break
            offset += PAGE
        return (len(results), sum(results) / len(results)) if results else (0, 0.0)

    # ------------------------------------------------------------------ #
    # Histórico do cliente e proteção
    # ------------------------------------------------------------------ #
    async def list_orders_for_user(self, user_id: str, guild_id: str, limit: int = 10) -> list[dict[str, Any]]:
        return await self._run(
            "list_orders_for_user",
            lambda: self._client.table("orders")
            .select("*")
            .eq("user_id", user_id)
            .eq("guild_id", guild_id)
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data,
        )

    async def list_recent_cancelled_for_user(self, user_id: str, guild_id: str, since_iso: str) -> list[dict[str, Any]]:
        return await self._run(
            "list_recent_cancelled_for_user",
            lambda: self._client.table("orders")
            .select("id,status,cancelled_by,cancelled_at")
            .eq("user_id", user_id)
            .eq("guild_id", guild_id)
            .eq("status", "cancelled")
            .gte("cancelled_at", since_iso)
            .limit(50)
            .execute()
            .data,
        )

    async def count_paid_orders_for_user(self, user_id: str, guild_id: str) -> int:
        resp = await self._run(
            "count_paid_orders_for_user",
            lambda: self._client.table("orders")
            .select("id", count="exact")
            .eq("user_id", user_id)
            .eq("guild_id", guild_id)
            .eq("status", "paid")
            .limit(1)
            .execute(),
        )
        return int(resp.count or 0)

