"""Focused tests for exact money, authoritative checkout, and cache invalidation."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from pyscale.client import AsyncClient
from pyscale.money import InvalidMoneyError, paise_to_rupees, rupees_to_paise
from pyscale.products import CheckoutStatus, Product, ProductService, SQLiteProductRepository
from pyscale.protocol import SimpleString
from pyscale.server import PyScaleServer, ServerConfig


def test_money_conversion_rejects_float_and_fractional_paisa() -> None:
    assert rupees_to_paise("199.99") == 19999
    assert rupees_to_paise(Decimal("0.20")) == 20
    assert rupees_to_paise(12) == 1200
    assert paise_to_rupees(2005) == "20.05"
    for invalid in (1.1, "1.001", "-0.01", "NaN", True):
        with pytest.raises(InvalidMoneyError):
            rupees_to_paise(invalid)
    for invalid in (-1, True, 1.5):
        with pytest.raises(InvalidMoneyError):
            paise_to_rupees(invalid)


def test_checkout_rechecks_price_and_reserves_stock_atomically() -> None:
    async def scenario() -> None:
        path = Path.cwd() / f".test-products-{uuid4().hex}.sqlite3"
        repository = SQLiteProductRepository(path)
        try:
            await repository.initialize()
            await repository.create_product(Product("p1", "Keyboard", 12999, 2))
            changed = await repository.checkout("p1", 1, 12000)
            assert changed.status is CheckoutStatus.PRICE_CHANGED
            assert changed.authoritative_price_paise == 12999
            assert changed.charged_total_paise is None
            assert (await repository.get_product("p1")).stock == 2

            results = await asyncio.gather(
                repository.checkout("p1", 1, 12999),
                repository.checkout("p1", 1, 12999),
                repository.checkout("p1", 1, 12999),
            )
            assert sum(result.status is CheckoutStatus.SUCCESS for result in results) == 2
            assert sum(result.status is CheckoutStatus.OUT_OF_STOCK for result in results) == 1
            assert all(
                result.charged_total_paise == 12999
                for result in results
                if result.status is CheckoutStatus.SUCCESS
            )
            assert (await repository.get_product("p1")).stock == 0
            assert (await repository.checkout("missing", 1, 100)).status is CheckoutStatus.NOT_FOUND
        finally:
            path.unlink(missing_ok=True)

    asyncio.run(scenario())


def test_product_service_invalidates_cache_after_database_price_update() -> None:
    async def scenario() -> None:
        database_path = Path.cwd() / f".test-product-service-{uuid4().hex}.sqlite3"
        server = PyScaleServer(ServerConfig(port=0))
        await server.start()
        try:
            repository = SQLiteProductRepository(database_path)
            await repository.initialize()
            await repository.create_product(Product("lamp-7", "Lamp", 2500, 5))
            async with AsyncClient(port=server.port) as cache_client:
                service = ProductService(repository, cache_client, ttl_seconds=30)
                assert (await service.get_product("lamp-7")).price_paise == 2500
                assert (await service.get_product("lamp-7")).price_paise == 2500
                assert await service.update_price("lamp-7", 3000) is True
                assert (await service.get_product("lamp-7")).price_paise == 3000
                result = await service.checkout("lamp-7", 1, 2500)
                assert result.status is CheckoutStatus.PRICE_CHANGED
                assert result.authoritative_price_paise == 3000
                assert (await repository.get_product("lamp-7")).stock == 5
        finally:
            await server.close()
            database_path.unlink(missing_ok=True)

    asyncio.run(scenario())


def test_info_exposes_connection_and_bounded_handler_latency_metrics() -> None:
    async def scenario() -> None:
        server = PyScaleServer(ServerConfig(port=0))
        await server.start()
        try:
            async with AsyncClient(port=server.port) as client:
                assert await client.execute("PING") == SimpleString(b"PONG")
                info = await client.execute("INFO")
                assert isinstance(info, bytes)
                text = info.decode()
                assert "active_connections:1" in text
                assert "total_connections:1" in text
                assert "latency_ping_count:1" in text
        finally:
            await server.close()

    asyncio.run(scenario())
