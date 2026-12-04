import tempfile
import unittest
from pathlib import Path

from shopbot import db


class LeaderboardQueriesTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "leaderboards.db"
        await db.init_db()
        now = "2026-10-22T12:00:00+00:00"
        async with db.get_db_conn() as conn:
            await conn.executemany(
                "INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                [
                    (101, "mirror_one", "Mirror One", now, now),
                    (202, "mirror_two", "Mirror Two", now, now),
                    (303, "buyer_many", "Buyer Many", now, now),
                    (404, "buyer_expensive", "Buyer Expensive", now, now),
                    (505, "ref_owner", "Referral Owner", now, now),
                ],
            )
            await conn.executemany(
                "INSERT INTO mirror_bots (owner_id, username, token, status, created_at) VALUES (?, ?, ?, ?, ?)",
                [
                    (101, "mirroronebot", "token-1", "active", now),
                    (202, "mirrortwobot", "", "deleted", now),
                ],
            )
            await conn.executemany(
                "INSERT INTO mirror_clients (mirror_id, owner_id, user_id, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                [
                    (1, 101, 303, now, now),
                    (1, 101, 404, now, now),
                ],
            )
            await conn.executemany(
                "INSERT INTO referral_commissions (referrer_id, buyer_id, source_kind, source_id, order_amount, percent, amount, created_at) VALUES (?, ?, 'shop', ?, ?, 3, ?, ?)",
                [
                    (101, 303, "mirror-order-1", 5.0, 0.15, now),
                    (101, 404, "mirror-order-2", 7.0, 0.21, now),
                    (202, 303, "mirror-order-3", 20.0, 0.60, now),
                ],
            )
            for number, (buyer_id, price) in enumerate(
                [(303, 1.0), (303, 1.0), (303, 1.0), (404, 10.0), (404, 10.0)],
                start=1,
            ):
                cursor = await conn.execute(
                    "INSERT INTO products (title, country, price, session_path, created_by, created_at) VALUES (?, 'RU', ?, ?, 1, ?)",
                    (f"Product {number}", price, f"/tmp/product-{number}.session", now),
                )
                await conn.execute(
                    "INSERT INTO purchases (user_id, product_id, price, batch_id, created_at) VALUES (?, ?, ?, ?, ?)",
                    (buyer_id, int(cursor.lastrowid), price, f"batch-{number}", now),
                )
            await conn.commit()

    async def asyncTearDown(self):
        db.DB_PATH = self.old_db_path
        self.temp_dir.cleanup()

    async def test_mirror_stats_and_top_do_not_duplicate_sales_for_each_client(self):
        stats = await db.get_mirror_admin_stats()
        self.assertEqual(stats["created_count"], 2)
        self.assertEqual(stats["active_count"], 1)
        self.assertEqual(stats["connected_count"], 1)
        self.assertEqual(stats["sold_count"], 3)
        self.assertEqual(stats["turnover"], 32.0)
        self.assertEqual(stats["commission"], 0.96)

        top = await db.list_mirror_leaderboard(limit=10)
        self.assertEqual([int(row["owner_id"]) for row in top], [101, 202])
        self.assertEqual(int(top[0]["clients_count"]), 2)
        self.assertEqual(int(top[0]["sold_count"]), 2)
        self.assertEqual(float(top[0]["turnover"]), 12.0)

    async def test_shop_buyer_top_ranks_count_before_revenue_and_exports_all_rows(self):
        top = await db.list_shop_buyer_leaderboard(limit=10)
        self.assertEqual([int(row["user_id"]) for row in top], [303, 404])
        self.assertEqual(int(top[0]["products_count"]), 3)
        self.assertEqual(float(top[0]["total_spent"]), 3.0)
        self.assertEqual(int(top[1]["products_count"]), 2)
        self.assertEqual(float(top[1]["total_spent"]), 20.0)

        all_rows = await db.list_shop_buyer_leaderboard(limit=None)
        self.assertEqual(len(all_rows), 2)

    async def test_admin_referral_balance_changes_are_auditable_and_cannot_go_negative(self):
        async with db.get_db_conn() as conn:
            await conn.execute("UPDATE users SET referral_balance = 12.5 WHERE user_id = 505")
            await conn.commit()

        result = await db.adjust_referral_balance(
            505,
            action="set",
            amount=8.25,
            note="test set",
            actor_id=1,
        )
        self.assertEqual(result, {"previous_balance": 12.5, "referral_balance": 8.25, "delta": -4.25})

        result = await db.adjust_referral_balance(
            505,
            action="topup",
            amount=1.75,
            note="test topup",
            actor_id=1,
        )
        self.assertEqual(result["referral_balance"], 10.0)

        result = await db.adjust_referral_balance(
            505,
            action="withdraw",
            amount=3.0,
            note="test withdraw",
            actor_id=1,
        )
        self.assertEqual(result["referral_balance"], 7.0)

        with self.assertRaisesRegex(ValueError, "not_enough_referral_balance"):
            await db.adjust_referral_balance(
                505,
                action="withdraw",
                amount=7.01,
                note="too much",
                actor_id=1,
            )

        result = await db.adjust_referral_balance(
            505,
            action="reset",
            note="test reset",
            actor_id=1,
        )
        self.assertEqual(result["previous_balance"], 7.0)
        self.assertEqual(result["referral_balance"], 0.0)

        async with db.get_db_conn() as conn:
            async with conn.execute(
                "SELECT kind, amount FROM balance_events WHERE user_id = 505 ORDER BY event_id"
            ) as cursor:
                events = await cursor.fetchall()
        self.assertEqual(
            [(row["kind"], float(row["amount"])) for row in events],
            [
                ("admin_referral_set", -4.25),
                ("admin_referral_topup", 1.75),
                ("admin_referral_withdraw", -3.0),
                ("admin_referral_reset", -7.0),
            ],
        )


if __name__ == "__main__":
    unittest.main()
