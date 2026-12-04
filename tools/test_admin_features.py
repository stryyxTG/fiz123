from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import shopbot.db as db_module
from shopbot.keyboards import admin_broadcast_audience_kb, admin_promo_detail_kb, admin_promos_kb, admin_root_kb, admin_shop_kb, admin_stats_kb, admin_user_block_kb, admin_user_manage_kb


async def main() -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        db_module.DB_PATH = Path(temp_dir) / "admin_features.db"
        await db_module.init_db()

        async with db_module.get_db_conn() as connection:
            async with connection.execute("PRAGMA index_list(users)") as cursor:
                user_indexes = {str(row["name"]) for row in await cursor.fetchall()}
        assert "idx_users_username_nocase" in user_indexes

        department_id = await db_module.create_resell_department(
            title="Contacts check",
            requirements="",
            purchase_price=1.0,
            created_by=999,
        )
        department = await db_module.get_resell_department(department_id)
        assert department["contact_count_check_enabled"] == 1
        assert await db_module.set_resell_department_contact_count_check(department_id, False)
        department = await db_module.get_resell_department(department_id)
        assert department["contact_count_check_enabled"] == 0
        assert await db_module.deactivate_resell_department(department_id)
        closed_department = await db_module.get_resell_department(department_id)
        assert closed_department["is_active"] == 0
        assert str(closed_department["title"]).startswith("Contacts check __deleted__#")
        recreated_department_id = await db_module.create_resell_department(
            title="Contacts check",
            requirements="new",
            purchase_price=1.5,
            created_by=999,
        )
        assert recreated_department_id != department_id
        assert [row["title"] for row in await db_module.list_resell_departments()] == ["Contacts check"]

        legacy_department_id = await db_module.create_resell_department(
            title="Legacy deleted",
            requirements="",
            purchase_price=1.0,
            created_by=999,
        )
        assert await db_module.deactivate_resell_department(legacy_department_id)
        async with db_module.get_db_conn() as connection:
            await connection.execute(
                "UPDATE resell_departments SET title = ? WHERE department_id = ?",
                ("Legacy deleted", legacy_department_id),
            )
            await connection.commit()
        await db_module.init_db()
        legacy_department = await db_module.get_resell_department(legacy_department_id)
        assert str(legacy_department["title"]).startswith("Legacy deleted __deleted__#")
        assert await db_module.create_resell_department(
            title="Legacy deleted",
            requirements="new",
            purchase_price=2.0,
            created_by=999,
        )

        await db_module.upsert_user(101, "buyer", "Buyer")
        await db_module.upsert_user(202, "seller", "Seller")
        await db_module.upsert_user(303, "SellerHelper", "Second Seller")
        assert [int(row["user_id"]) for row in await db_module.search_users("101")] == [101]
        assert [int(row["user_id"]) for row in await db_module.search_users("@SELLER")] == [202]
        assert [int(row["user_id"]) for row in await db_module.search_users("sell")] == [202, 303]
        assert [int(row["user_id"]) for row in await db_module.search_users("Second")] == [303]
        assert await db_module.request_seller_access(202)
        assert await db_module.decide_seller_access(202, True, 999)

        await db_module.add_sales_hold(202, 10.0)
        sales, hold = await db_module.settle_sales_hold(
            202,
            10.0,
            9.5,
            actor_id=999,
            payout_account_count=4,
            payout_source="sessions",
            payout_department_key="7",
        )
        assert (sales, hold) == (9.5, 0.0)

        now = db_module.utcnow()
        async with db_module.get_db_conn() as connection:
            await connection.execute(
                """
                INSERT INTO products (
                    title, country, price, session_path, status, created_by,
                    created_at, sold_to, sold_at, sold_price
                ) VALUES ('T', 'RU', 2.5, 'x', 'sold', 999, ?, 101, ?, 2.5)
                """,
                (now, now),
            )
            await connection.commit()

        stats = await db_module.get_admin_period_stats("all")
        assert stats["users"] == 3
        assert stats["approved_sellers"] == 1
        assert stats["shop_sold_count"] == 1
        assert stats["shop_revenue"] == 2.5
        assert stats["resell_bought_count"] == 4
        assert stats["resell_paid_amount"] == 9.5
        assert await db_module.list_broadcast_user_ids("sellers") == [202]

        await db_module.set_user_block_status(202, "resell", True)
        assert await db_module.list_broadcast_user_ids("sellers") == []
        stats = await db_module.get_admin_period_stats("today")
        assert stats["resell_blocked_only"] == 1
        assert stats["resell_bought_count"] == 4

        await db_module.set_user_block_status(202, "bot", True)
        stats = await db_module.get_admin_period_stats("all")
        assert stats["bot_blocked"] == 1
        assert stats["resell_blocked_only"] == 0

        # Simulate a payout made by an older build and verify one-time backfill.
        async with db_module.get_db_conn() as connection:
            await connection.execute(
                """
                INSERT INTO balance_events (
                    user_id, amount, kind, note, actor_id, created_at
                ) VALUES (?, ?, 'resell_payout', ?, ?, ?)
                """,
                (202, 3.0, "Payout for 1 archive(s), 2 account(s), expected 2.5", 999, now),
            )
            await connection.commit()
        await db_module.init_db()
        await db_module.init_db()
        stats = await db_module.get_admin_period_stats("all")
        assert stats["resell_bought_count"] == 6
        assert stats["resell_paid_amount"] == 12.5

        stats_buttons = [
            button.callback_data
            for row in admin_stats_kb("all").inline_keyboard
            for button in row
        ]
        assert stats_buttons == [
            "admin_stats:today", "admin_stats:week",
            "admin_stats:month", "admin_stats:all", "admin_root",
        ]
        assert len(admin_broadcast_audience_kb().inline_keyboard) == 3
        assert len(
            admin_user_block_kb(202, bot_blocked=True, resell_blocked=False).inline_keyboard
        ) == 4
        root_callbacks = [button.callback_data for row in admin_root_kb().inline_keyboard for button in row]
        shop_callbacks = [button.callback_data for row in admin_shop_kb().inline_keyboard for button in row]
        assert "admin_user_search" in root_callbacks
        assert "admin_promos" in root_callbacks
        assert "admin_user_search" not in shop_callbacks
        user_card_callbacks = [button.callback_data for row in admin_user_manage_kb(202).inline_keyboard for button in row]
        assert "admin_user_access:202" in user_card_callbacks
        assert user_card_callbacks[-1] == "admin_root"
        card_block_callbacks = [
            button.callback_data
            for row in admin_user_block_kb(
                202,
                bot_blocked=False,
                resell_blocked=False,
                back_callback="admin_user_card:202",
            ).inline_keyboard
            for button in row
        ]
        assert "admin_user_block_toggle:bot:202:card" in card_block_callbacks
        assert "admin_user_search" in card_block_callbacks
        assert card_block_callbacks[-1] == "admin_user_card:202"

    with tempfile.TemporaryDirectory() as promo_dir:
        db_module.DB_PATH = Path(promo_dir) / "promos.db"
        await db_module.init_db()

        async def add_cart_product(user_id: int, price: float, suffix: str) -> int:
            now = db_module.utcnow()
            async with db_module.get_db_conn() as connection:
                cursor = await connection.execute(
                    """
                    INSERT INTO products (
                        title, country, price, session_path, status,
                        created_by, created_at
                    ) VALUES (?, 'RU', ?, ?, 'available', 999, ?)
                    """,
                    (f"Promo product {suffix}", price, f"{suffix}.session", now),
                )
                product_id = int(cursor.lastrowid)
                await connection.execute(
                    "INSERT INTO cart_items (user_id, product_id, added_at) VALUES (?, ?, ?)",
                    (user_id, product_id, now),
                )
                await connection.commit()
            return product_id

        await db_module.upsert_user(501, "promo_one", "Promo One")
        await db_module.upsert_user(502, "promo_two", "Promo Two")
        await db_module.upsert_user(503, "promo_three", "Promo Three")
        await db_module.add_balance(501, 100.0, "test", "promo test")
        await db_module.add_balance(502, 5.0, "test", "promo test")
        await db_module.add_balance(503, 100.0, "test", "promo test")
        first_ids = [
            await add_cart_product(501, 10.0, "first-a"),
            await add_cart_product(501, 20.0, "first-b"),
        ]

        promo = await db_module.create_promo_code("save10", 10.0, 2, 999)
        assert str(promo["code"]) == "SAVE10"
        assert db_module.calculate_promo_pricing([10.0, 20.0], 10.0)["total"] == 27.0
        assert db_module.calculate_promo_pricing([10.0], 100.0)["total"] == 0.0
        ok, reason, _ = await db_module.apply_promo_code(501, "@bad")
        assert not ok and reason == "invalid"
        ok, reason, applied = await db_module.apply_promo_code(501, "save10")
        assert ok and reason == "ok" and str(applied["code"]) == "SAVE10"
        preview = await db_module.get_cart_pricing(501, [10.0, 20.0])
        assert preview["subtotal"] == 30.0
        assert preview["discount_amount"] == 3.0
        assert preview["total"] == 27.0

        first_purchase = await db_module.purchase_cart(501)
        assert first_purchase.ok
        assert first_purchase.subtotal == 30.0
        assert first_purchase.discount_amount == 3.0
        assert first_purchase.total == 27.0
        assert first_purchase.balance == 73.0
        assert first_purchase.promo_code == "SAVE10"
        assert await db_module.get_applied_promo(501) is None

        async with db_module.get_db_conn() as connection:
            placeholders = ",".join("?" for _ in first_ids)
            async with connection.execute(
                f"SELECT sold_price FROM products WHERE product_id IN ({placeholders}) ORDER BY product_id",
                tuple(first_ids),
            ) as cursor:
                sold_prices = [float(row["sold_price"]) for row in await cursor.fetchall()]
        assert sold_prices == [9.0, 18.0]

        ok, reason, _ = await db_module.apply_promo_code(501, "SAVE10")
        assert not ok and reason == "already_used"

        await add_cart_product(502, 10.0, "second")
        ok, reason, _ = await db_module.apply_promo_code(502, "SAVE10")
        assert ok and reason == "ok"
        insufficient = await db_module.purchase_cart(502)
        assert not insufficient.ok and insufficient.reason == "insufficient_funds"
        assert insufficient.total == 9.0
        assert await db_module.get_applied_promo(502) is not None
        promo_after_failure = await db_module.get_promo_code(int(promo["promo_id"]))
        assert int(promo_after_failure["activation_count"]) == 1

        await db_module.add_balance(502, 10.0, "test", "promo retry")
        second_purchase = await db_module.purchase_cart(502)
        assert second_purchase.ok and second_purchase.total == 9.0

        exhausted_promo = await db_module.get_promo_code(int(promo["promo_id"]))
        assert int(exhausted_promo["activation_count"]) == 2
        ok, reason, _ = await db_module.apply_promo_code(503, "SAVE10")
        assert not ok and reason == "exhausted"

        disabled = await db_module.create_promo_code("OFF20", 20.0, 5, 999)
        assert await db_module.set_promo_code_active(int(disabled["promo_id"]), False)
        ok, reason, _ = await db_module.apply_promo_code(503, "OFF20")
        assert not ok and reason == "inactive"
        try:
            await db_module.create_promo_code("save10", 15.0, 5, 999)
        except ValueError as exc:
            assert str(exc) == "promo_code_exists"
        else:
            raise AssertionError("Duplicate promo code was accepted")

        await db_module.upsert_user(504, "promo_race_one", "Promo Race One")
        await db_module.upsert_user(505, "promo_race_two", "Promo Race Two")
        await db_module.add_balance(504, 100.0, "test", "promo race")
        await db_module.add_balance(505, 100.0, "test", "promo race")
        await add_cart_product(504, 10.0, "race-one")
        await add_cart_product(505, 10.0, "race-two")
        race_promo = await db_module.create_promo_code("RACE50", 50.0, 1, 999)
        assert (await db_module.apply_promo_code(504, "RACE50"))[:2] == (True, "ok")
        assert (await db_module.apply_promo_code(505, "RACE50"))[:2] == (True, "ok")
        race_results = await asyncio.gather(
            db_module.purchase_cart(504),
            db_module.purchase_cart(505),
        )
        assert sum(1 for result in race_results if result.ok) == 1
        assert sorted(result.reason for result in race_results) == ["ok", "promo_unavailable"]
        race_promo_after = await db_module.get_promo_code(int(race_promo["promo_id"]))
        assert int(race_promo_after["activation_count"]) == 1
        race_balances = sorted([
            await db_module.get_balance(504),
            await db_module.get_balance(505),
        ])
        assert race_balances == [95.0, 100.0]


        promo_list_callbacks = [
            button.callback_data
            for row in admin_promos_kb().inline_keyboard
            for button in row
        ]
        assert promo_list_callbacks == ["admin_promo_create", "admin_root"]
        promo_detail_callbacks = [
            button.callback_data
            for row in admin_promo_detail_kb(7, active=True, page=2).inline_keyboard
            for button in row
        ]
        assert promo_detail_callbacks == ["admin_promo_toggle:7:2", "admin_promos:2"]
    with tempfile.TemporaryDirectory() as legacy_dir:
        legacy_db_path = Path(legacy_dir) / "legacy.db"
        with closing(sqlite3.connect(legacy_db_path)) as legacy_db:
            legacy_db.execute(
                """
                CREATE TABLE resell_departments (
                    department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL UNIQUE,
                    requirements TEXT NOT NULL DEFAULT '',
                    purchase_price REAL NOT NULL DEFAULT 0,
                    spam_check_enabled INTEGER NOT NULL DEFAULT 1,
                    leomatch_check_enabled INTEGER NOT NULL DEFAULT 1,
                    blacklist_check_enabled INTEGER NOT NULL DEFAULT 1,
                    chat_count_check_enabled INTEGER NOT NULL DEFAULT 1,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_by INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            legacy_db.execute(
                """
                CREATE TABLE purchases (
                    purchase_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    product_id INTEGER NOT NULL,
                    price REAL NOT NULL,
                    batch_id TEXT,
                    created_at TEXT NOT NULL
                )
                """
            )
        db_module.DB_PATH = legacy_db_path
        await db_module.init_db()
        async with db_module.get_db_conn() as migrated_db:
            async with migrated_db.execute("PRAGMA table_info(resell_departments)") as cursor:
                columns = {str(row[1]) for row in await cursor.fetchall()}
        assert "contact_count_check_enabled" in columns
        async with db_module.get_db_conn() as migrated_db:
            async with migrated_db.execute("PRAGMA table_info(purchases)") as cursor:
                purchase_columns = {str(row[1]) for row in await cursor.fetchall()}
        assert "code_fetched_at" in purchase_columns
        await asyncio.sleep(0.1)

    print("admin feature database flow: OK")


if __name__ == "__main__":
    asyncio.run(main())
