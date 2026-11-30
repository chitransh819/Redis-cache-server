"""SQLite-backed reference product repository with authoritative checkout."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from pyscale.cache_aside import CacheAside, CommandClient, entity_cache_key


class CheckoutStatus(StrEnum):
    SUCCESS = "success"
    PRICE_CHANGED = "price_changed"
    NOT_FOUND = "not_found"
    OUT_OF_STOCK = "out_of_stock"


@dataclass(frozen=True)
class Product:
    product_id: str
    name: str
    price_paise: int
    stock: int


@dataclass(frozen=True)
class CheckoutResult:
    status: CheckoutStatus
    product_id: str
    authoritative_price_paise: int | None
    charged_total_paise: int | None
    available_stock: int | None


class SQLiteProductRepository:
    """Small stdlib adapter; each database operation runs off the event loop."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def _initialize(self) -> None:
        with closing(self._connect()) as connection, connection:
            connection.execute(
                """CREATE TABLE IF NOT EXISTS products (
                    product_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    price_paise INTEGER NOT NULL CHECK (price_paise >= 0),
                    stock INTEGER NOT NULL CHECK (stock >= 0)
                )"""
            )

    async def initialize(self) -> None:
        await asyncio.to_thread(self._initialize)

    def _create_product(self, product: Product) -> None:
        if (
            type(product.price_paise) is not int
            or product.price_paise < 0
            or type(product.stock) is not int
            or product.stock < 0
        ):
            raise ValueError("price_paise and stock must be non-negative integers")
        with closing(self._connect()) as connection, connection:
            connection.execute(
                "INSERT INTO products (product_id, name, price_paise, stock) VALUES (?, ?, ?, ?)",
                (product.product_id, product.name, product.price_paise, product.stock),
            )

    async def create_product(self, product: Product) -> None:
        await asyncio.to_thread(self._create_product, product)

    @staticmethod
    def _product_from_row(row: sqlite3.Row | None) -> Product | None:
        if row is None:
            return None
        return Product(row["product_id"], row["name"], row["price_paise"], row["stock"])

    def _get_product(self, product_id: str) -> Product | None:
        with closing(self._connect()) as connection, connection:
            row = connection.execute(
                "SELECT product_id, name, price_paise, stock FROM products WHERE product_id = ?",
                (product_id,),
            ).fetchone()
        return self._product_from_row(row)

    async def get_product(self, product_id: str) -> Product | None:
        return await asyncio.to_thread(self._get_product, product_id)

    def _update_price(self, product_id: str, price_paise: int) -> bool:
        if type(price_paise) is not int or price_paise < 0:
            raise ValueError("price_paise must be a non-negative integer")
        with closing(self._connect()) as connection, connection:
            cursor = connection.execute(
                "UPDATE products SET price_paise = ? WHERE product_id = ?",
                (price_paise, product_id),
            )
            return cursor.rowcount == 1

    async def update_price(self, product_id: str, price_paise: int) -> bool:
        """Update authoritative price; caller should invalidate its PyScale cache key."""
        return await asyncio.to_thread(self._update_price, product_id, price_paise)

    def _checkout(
        self, product_id: str, quantity: int, displayed_price_paise: int
    ) -> CheckoutResult:
        if type(quantity) is not int or quantity <= 0:
            raise ValueError("quantity must be a positive integer")
        if type(displayed_price_paise) is not int or displayed_price_paise < 0:
            raise ValueError("displayed_price_paise must be a non-negative integer")
        connection = self._connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT price_paise, stock FROM products WHERE product_id = ?",
                (product_id,),
            ).fetchone()
            if row is None:
                connection.commit()
                return CheckoutResult(CheckoutStatus.NOT_FOUND, product_id, None, None, None)
            price_paise = int(row["price_paise"])
            stock = int(row["stock"])
            if displayed_price_paise != price_paise:
                connection.commit()
                return CheckoutResult(
                    CheckoutStatus.PRICE_CHANGED, product_id, price_paise, None, stock
                )
            if stock < quantity:
                connection.commit()
                return CheckoutResult(
                    CheckoutStatus.OUT_OF_STOCK, product_id, price_paise, None, stock
                )
            connection.execute(
                "UPDATE products SET stock = stock - ? WHERE product_id = ?",
                (quantity, product_id),
            )
            connection.commit()
            return CheckoutResult(
                CheckoutStatus.SUCCESS,
                product_id,
                price_paise,
                price_paise * quantity,
                stock - quantity,
            )
        except BaseException:
            connection.rollback()
            raise
        finally:
            connection.close()

    async def checkout(
        self, product_id: str, quantity: int, displayed_price_paise: int
    ) -> CheckoutResult:
        """Validate display price and reserve stock atomically against SQLite."""
        return await asyncio.to_thread(self._checkout, product_id, quantity, displayed_price_paise)


class ProductService:
    """Reference app flow joining PyScale cache-aside and SQLite authority."""

    def __init__(
        self,
        repository: SQLiteProductRepository,
        cache_client: CommandClient,
        *,
        namespace: str = "shop",
        ttl_seconds: int = 60,
    ) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.repository = repository
        self.cache = CacheAside(cache_client)
        self.namespace = namespace
        self.ttl_seconds = ttl_seconds

    def _key(self, product_id: str) -> bytes:
        return entity_cache_key(self.namespace, "product", product_id, view="public")

    async def get_product(self, product_id: str) -> Product | None:
        async def load() -> bytes | None:
            product = await self.repository.get_product(product_id)
            if product is None:
                return None
            # Price crosses the cache boundary as an integer count of paise.
            return json.dumps(
                {
                    "product_id": product.product_id,
                    "name": product.name,
                    "price_paise": product.price_paise,
                    "stock": product.stock,
                },
                separators=(",", ":"),
            ).encode()

        encoded = await self.cache.get(self._key(product_id), load, ttl_seconds=self.ttl_seconds)
        if encoded is None:
            return None
        try:
            data = json.loads(encoded)
            if (
                not isinstance(data, dict)
                or not isinstance(data.get("product_id"), str)
                or not isinstance(data.get("name"), str)
                or type(data.get("price_paise")) is not int
                or type(data.get("stock")) is not int
                or data["price_paise"] < 0
                or data["stock"] < 0
            ):
                raise ValueError
            return Product(data["product_id"], data["name"], data["price_paise"], data["stock"])
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
            await self.cache.invalidate(self._key(product_id))
            raise ValueError("invalid cached product representation") from exc

    async def update_price(self, product_id: str, price_paise: int) -> bool:
        """Commit price first, then invalidate; return False when product is absent."""
        updated = False

        async def write_database() -> None:
            nonlocal updated
            updated = await self.repository.update_price(product_id, price_paise)

        await write_database()
        if updated:
            await self.cache.invalidate(self._key(product_id))
        return updated

    async def checkout(
        self, product_id: str, quantity: int, displayed_price_paise: int
    ) -> CheckoutResult:
        """Delegate critical checkout entirely to the authoritative DB transaction."""
        return await self.repository.checkout(product_id, quantity, displayed_price_paise)
