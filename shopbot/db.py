from __future__ import annotations
import logging
import re
import uuid
import aiosqlite
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .paths import DB_PATH, product_session_base_path

logger = logging.getLogger(__name__)
MONEY_EPSILON = 0.000001
DB_SCHEMA_VERSION = 14

DB_INDEXES: tuple[tuple[str, str], ...] = (
    ("idx_users_joined_at", "CREATE INDEX IF NOT EXISTS idx_users_joined_at ON users(joined_at)"),
    ("idx_users_last_seen_at", "CREATE INDEX IF NOT EXISTS idx_users_last_seen_at ON users(last_seen_at)"),
    ("idx_users_username_nocase", "CREATE INDEX IF NOT EXISTS idx_users_username_nocase ON users(username COLLATE NOCASE)"),
    ("idx_products_status_product_id", "CREATE INDEX IF NOT EXISTS idx_products_status_product_id ON products(status, product_id DESC)"),
    ("idx_products_status_country_product_id", "CREATE INDEX IF NOT EXISTS idx_products_status_country_product_id ON products(status, country, product_id DESC)"),
    ("idx_products_status_sold_at", "CREATE INDEX IF NOT EXISTS idx_products_status_sold_at ON products(status, sold_at, product_id)"),
    ("idx_products_available_group", "CREATE INDEX IF NOT EXISTS idx_products_available_group ON products(status, country, title, price, product_id)"),
    ("idx_products_sold_to_sold_at", "CREATE INDEX IF NOT EXISTS idx_products_sold_to_sold_at ON products(sold_to, sold_at DESC, product_id DESC)"),
    ("idx_purchases_user_created", "CREATE INDEX IF NOT EXISTS idx_purchases_user_created ON purchases(user_id, created_at DESC, purchase_id DESC)"),
    ("idx_purchases_batch", "CREATE INDEX IF NOT EXISTS idx_purchases_batch ON purchases(batch_id, purchase_id)"),
    ("idx_cart_items_user_order", "CREATE INDEX IF NOT EXISTS idx_cart_items_user_order ON cart_items(user_id, cart_item_id DESC)"),
    ("idx_promo_codes_active_created", "CREATE INDEX IF NOT EXISTS idx_promo_codes_active_created ON promo_codes(is_active, created_at DESC)"),
    ("idx_promo_redemptions_redeemed", "CREATE INDEX IF NOT EXISTS idx_promo_redemptions_redeemed ON promo_redemptions(redeemed_at DESC)"),
    ("idx_balance_events_user_created", "CREATE INDEX IF NOT EXISTS idx_balance_events_user_created ON balance_events(user_id, created_at DESC, event_id DESC)"),
    ("idx_crypto_invoices_status_created", "CREATE INDEX IF NOT EXISTS idx_crypto_invoices_status_created ON crypto_invoices(status, created_at)"),
    ("idx_xrocket_invoices_status_created", "CREATE INDEX IF NOT EXISTS idx_xrocket_invoices_status_created ON xrocket_invoices(status, created_at)"),
    ("idx_heleket_invoices_status_created", "CREATE INDEX IF NOT EXISTS idx_heleket_invoices_status_created ON heleket_invoices(status, created_at)"),
    ("idx_topup_requests_status_created", "CREATE INDEX IF NOT EXISTS idx_topup_requests_status_created ON topup_requests(status, created_at)"),
    ("idx_service_orders_status_created", "CREATE INDEX IF NOT EXISTS idx_service_orders_status_created ON service_orders(status, created_at)"),
    ("idx_withdraw_requests_status_created", "CREATE INDEX IF NOT EXISTS idx_withdraw_requests_status_created ON withdraw_requests(status, created_at)"),
    ("idx_withdraw_requests_user_created", "CREATE INDEX IF NOT EXISTS idx_withdraw_requests_user_created ON withdraw_requests(user_id, created_at DESC)"),
    ("idx_seller_access_status_requested", "CREATE INDEX IF NOT EXISTS idx_seller_access_status_requested ON seller_access_requests(status, requested_at)"),
    ("idx_resell_departments_active_title", "CREATE INDEX IF NOT EXISTS idx_resell_departments_active_title ON resell_departments(is_active, title)"),
    ("idx_catalog_countries_active_created", "CREATE INDEX IF NOT EXISTS idx_catalog_countries_active_created ON catalog_countries(is_active, created_at, country_id)"),
    ("idx_catalog_departments_country_active", "CREATE INDEX IF NOT EXISTS idx_catalog_departments_country_active ON catalog_departments(country_id, is_active, title, price)"),
    ("idx_channel_join_status_updated", "CREATE INDEX IF NOT EXISTS idx_channel_join_status_updated ON channel_join_requests(status, updated_at)"),
    ("idx_resell_payout_history_created", "CREATE INDEX IF NOT EXISTS idx_resell_payout_history_created ON resell_payout_history(created_at)"),
    ("idx_market_sellers_active", "CREATE INDEX IF NOT EXISTS idx_market_sellers_active ON market_sellers(is_active, seller_id)"),
    ("idx_market_seller_requests_status_requested", "CREATE INDEX IF NOT EXISTS idx_market_seller_requests_status_requested ON market_seller_requests(status, requested_at)"),
    ("idx_market_countries_active_created", "CREATE INDEX IF NOT EXISTS idx_market_countries_active_created ON market_countries(is_active, created_at, country_id)"),
    ("idx_market_departments_seller_country", "CREATE INDEX IF NOT EXISTS idx_market_departments_seller_country ON market_departments(seller_id, country_id, is_active, department_id)"),
    ("idx_market_products_department_status", "CREATE INDEX IF NOT EXISTS idx_market_products_department_status ON market_products(department_id, status, product_id DESC)"),
    ("idx_market_products_seller_country", "CREATE INDEX IF NOT EXISTS idx_market_products_seller_country ON market_products(seller_id, country_id, status, product_id DESC)"),
    ("idx_market_products_country_status", "CREATE INDEX IF NOT EXISTS idx_market_products_country_status ON market_products(country_id, status, product_id DESC)"),
    ("idx_market_cart_items_user_order", "CREATE INDEX IF NOT EXISTS idx_market_cart_items_user_order ON market_cart_items(user_id, cart_item_id DESC)"),
    ("idx_market_reviews_seller_created", "CREATE INDEX IF NOT EXISTS idx_market_reviews_seller_created ON market_reviews(seller_id, created_at DESC)"),
    ("idx_market_reviews_order", "CREATE INDEX IF NOT EXISTS idx_market_reviews_order ON market_reviews(user_id, seller_id, batch_id)"),
    ("idx_market_purchases_review_due", "CREATE INDEX IF NOT EXISTS idx_market_purchases_review_due ON market_purchases(review_reminded_at, created_at, user_id, seller_id)"),
)


def normalize_money(value: float) -> float:
    value = round(float(value), 8)
    return 0.0 if abs(value) < MONEY_EPSILON else value


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@asynccontextmanager
async def get_db_conn():
    db = await aiosqlite.connect(DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("PRAGMA busy_timeout=30000")
    await db.execute("PRAGMA synchronous=NORMAL")
    await db.execute("PRAGMA temp_store=MEMORY")
    try:
        yield db
    finally:
        await db.close()


async def _table_columns(db: aiosqlite.Connection, table_name: str) -> set[str]:
    async with db.execute(f"PRAGMA table_info({table_name})") as cursor:
        return {str(row["name"]) for row in await cursor.fetchall()}


async def _add_column_if_missing(
    db: aiosqlite.Connection,
    table_name: str,
    columns: set[str],
    column_name: str,
    column_sql: str,
) -> bool:
    if column_name in columns:
        return False
    await db.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_sql}")
    columns.add(column_name)
    logger.info("DB migration applied | table=%s | column=%s", table_name, column_name)
    return True


async def _create_db_indexes(db: aiosqlite.Connection) -> None:
    for index_name, sql in DB_INDEXES:
        try:
            await db.execute(sql)
        except Exception:
            logger.exception("Could not create DB index | index=%s", index_name)
            raise


async def _release_deleted_resell_department_titles(db: aiosqlite.Connection) -> None:
    cursor = await db.execute(
        """
        UPDATE resell_departments
        SET title = title || ' __deleted__#' || department_id
        WHERE is_active = 0 AND instr(title, ' __deleted__#') = 0
        """
    )
    if cursor.rowcount and cursor.rowcount > 0:
        logger.info("DB migration applied | released_deleted_resell_department_titles=%s", cursor.rowcount)

async def _record_schema_version(db: aiosqlite.Connection) -> None:
    now = utcnow()
    await db.execute(
        """
        INSERT INTO schema_migrations (version, name, applied_at)
        VALUES (?, ?, ?)
        ON CONFLICT(version) DO UPDATE SET applied_at = excluded.applied_at
        """,
        (DB_SCHEMA_VERSION, "base_schema_and_indexes", now),
    )
    await db.execute(
        """
        INSERT INTO app_meta (key, value)
        VALUES ('db_schema_version', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (str(DB_SCHEMA_VERSION),),
    )


async def _ensure_market_seller_public_ids(db: aiosqlite.Connection) -> None:
    async with db.execute("SELECT seller_id, public_id FROM market_sellers ORDER BY seller_id ASC") as cursor:
        rows = await cursor.fetchall()
    used = {int(row["public_id"]) for row in rows if row["public_id"] is not None and 1000 <= int(row["public_id"]) <= 9999}
    next_id = 1000
    for row in rows:
        if row["public_id"] is not None:
            continue
        while next_id in used:
            next_id += 1
        if next_id > 9999:
            raise RuntimeError("Закончились 4-значные ID продавцов маркета.")
        await db.execute("UPDATE market_sellers SET public_id = ? WHERE seller_id = ?", (next_id, int(row["seller_id"])))
        used.add(next_id)
        next_id += 1

async def _ensure_market_departments(db: aiosqlite.Connection) -> None:
    now = utcnow()
    await db.execute(
        """
        INSERT INTO market_departments (seller_id, country_id, title, description, price, is_active, created_at, updated_at)
        SELECT
            mp.seller_id,
            mp.country_id,
            COALESCE(NULLIF(TRIM(ms.display_name), ''), 'Отдел маркета') AS title,
            COALESCE(ms.profile_note, '') AS description,
            COALESCE(NULLIF(ms.listing_price, 0), MIN(mp.price), 0) AS price,
            1,
            ?,
            ?
        FROM market_products mp
        JOIN market_sellers ms ON ms.seller_id = mp.seller_id
        LEFT JOIN market_departments md
          ON md.seller_id = mp.seller_id
         AND md.country_id = mp.country_id
         AND md.is_active = 1
        WHERE md.department_id IS NULL
        GROUP BY mp.seller_id, mp.country_id
        """,
        (now, now),
    )
    await db.execute(
        """
        UPDATE market_products
        SET department_id = (
            SELECT md.department_id
            FROM market_departments md
            WHERE md.seller_id = market_products.seller_id
              AND md.country_id = market_products.country_id
              AND md.is_active = 1
            ORDER BY md.department_id ASC
            LIMIT 1
        )
        WHERE department_id IS NULL
        """
    )


async def _ensure_market_cart_shared_products(db: aiosqlite.Connection) -> None:
    """Make market carts behave like shop carts: one item per buyer, not globally."""
    async with db.execute("PRAGMA index_list('market_cart_items')") as cursor:
        indexes = await cursor.fetchall()
    has_global_product_unique = False
    for index in indexes:
        if not bool(index[2]):
            continue
        index_name = str(index[1]).replace('"', '""')
        async with db.execute(f'PRAGMA index_info("{index_name}")') as cursor:
            columns = [str(row[2]) for row in await cursor.fetchall()]
        if columns == ["product_id"]:
            has_global_product_unique = True
            break
    if not has_global_product_unique:
        return

    await db.execute(
        """
        CREATE TABLE market_cart_items_new (
            cart_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            added_at TEXT NOT NULL,
            UNIQUE(user_id, product_id),
            FOREIGN KEY(product_id) REFERENCES market_products(product_id)
        )
        """
    )
    await db.execute(
        """
        INSERT OR IGNORE INTO market_cart_items_new (cart_item_id, user_id, product_id, added_at)
        SELECT cart_item_id, user_id, product_id, added_at
        FROM market_cart_items
        """
    )
    await db.execute("DROP TABLE market_cart_items")
    await db.execute("ALTER TABLE market_cart_items_new RENAME TO market_cart_items")
    logger.info("DB migration applied | market_cart_items now allows shared product carts")

async def init_db() -> None:
    async with get_db_conn() as db:
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                balance REAL NOT NULL DEFAULT 0,
                sales_balance REAL NOT NULL DEFAULT 0,
                sales_hold REAL NOT NULL DEFAULT 0,
                bot_blocked INTEGER NOT NULL DEFAULT 0,
                resell_blocked INTEGER NOT NULL DEFAULT 0,
                joined_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                agreement_accepted_at TEXT,
                captcha_verified_at TEXT,
                market_rules_accepted_on TEXT
            );
            CREATE TABLE IF NOT EXISTS seller_access_requests (
                user_id INTEGER PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                requested_at TEXT NOT NULL,
                decided_at TEXT,
                decided_by INTEGER,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS products (
                product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                country TEXT NOT NULL,
                price REAL NOT NULL,
                description TEXT,
                extra_code TEXT,
                session_path TEXT NOT NULL,
                phone TEXT,
                telegram_id INTEGER,
                username TEXT,
                first_name TEXT,
                twofa_password TEXT,
                status TEXT NOT NULL DEFAULT 'available',
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                sold_to INTEGER,
                sold_at TEXT,
                sold_price REAL,
                purchase_started_at TEXT,
                skip_session_cleanup INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS purchases (
                purchase_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                price REAL NOT NULL,
                batch_id TEXT,
                created_at TEXT NOT NULL,
                code_fetched_at TEXT,
                session_downloaded_at TEXT,
                tdata_downloaded_at TEXT,
                shop_session_terminated_at TEXT,
                FOREIGN KEY(product_id) REFERENCES products(product_id)
            );

            CREATE TABLE IF NOT EXISTS cart_items (
                cart_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                UNIQUE(user_id, product_id),
                FOREIGN KEY(product_id) REFERENCES products(product_id)
            );

            CREATE TABLE IF NOT EXISTS workout_accounts (
                account_id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_path TEXT NOT NULL,
                phone TEXT,
                telegram_id INTEGER,
                username TEXT,
                first_name TEXT,
                twofa_password TEXT,
                status TEXT NOT NULL DEFAULT 'clean',
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                sold_to INTEGER,
                sold_at TEXT,
                sold_price REAL
            );

            CREATE TABLE IF NOT EXISTS workout_purchases (
                purchase_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                account_id INTEGER NOT NULL,
                price REAL NOT NULL,
                batch_id TEXT,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                code_attempts_left INTEGER NOT NULL DEFAULT 10,
                code_fetched_at TEXT,
                FOREIGN KEY(account_id) REFERENCES workout_accounts(account_id)
            );

            CREATE TABLE IF NOT EXISTS workout_cart_items (
                cart_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                account_id INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                UNIQUE(user_id, account_id),
                FOREIGN KEY(account_id) REFERENCES workout_accounts(account_id)
            );

            CREATE TABLE IF NOT EXISTS mirror_bots (
                mirror_id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL DEFAULT 'TAIMarket Mirror',
                username TEXT,
                bot_id INTEGER,
                token TEXT,
                status TEXT NOT NULL DEFAULT 'active',
                shop_commission_enabled INTEGER NOT NULL DEFAULT 1,
                workout_commission_enabled INTEGER NOT NULL DEFAULT 1,
                commission_percent REAL NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                deleted_at TEXT
            );

            CREATE TABLE IF NOT EXISTS mirror_clients (
                client_id INTEGER PRIMARY KEY AUTOINCREMENT,
                mirror_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(user_id, mirror_id),
                FOREIGN KEY(mirror_id) REFERENCES mirror_bots(mirror_id)
            );

            CREATE TABLE IF NOT EXISTS mirror_commissions (
                commission_id INTEGER PRIMARY KEY AUTOINCREMENT,
                mirror_id INTEGER NOT NULL,
                owner_id INTEGER NOT NULL,
                buyer_id INTEGER NOT NULL,
                purchase_kind TEXT NOT NULL,
                purchase_ref TEXT,
                gross_amount REAL NOT NULL DEFAULT 0,
                percent REAL NOT NULL DEFAULT 0,
                amount REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                paid_at TEXT,
                FOREIGN KEY(mirror_id) REFERENCES mirror_bots(mirror_id)
            );
            CREATE TABLE IF NOT EXISTS promo_codes (
                promo_id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL COLLATE NOCASE UNIQUE,
                discount_percent REAL NOT NULL,
                activation_limit INTEGER NOT NULL,
                activation_count INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS promo_redemptions (
                redemption_id INTEGER PRIMARY KEY AUTOINCREMENT,
                promo_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                batch_id TEXT NOT NULL,
                discount_percent REAL NOT NULL,
                subtotal REAL NOT NULL,
                discount_amount REAL NOT NULL,
                paid_total REAL NOT NULL,
                redeemed_at TEXT NOT NULL,
                UNIQUE(promo_id, user_id),
                UNIQUE(batch_id),
                FOREIGN KEY(promo_id) REFERENCES promo_codes(promo_id),
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS user_applied_promos (
                user_id INTEGER PRIMARY KEY,
                promo_id INTEGER NOT NULL,
                applied_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(user_id),
                FOREIGN KEY(promo_id) REFERENCES promo_codes(promo_id)
            );

            CREATE TABLE IF NOT EXISTS balance_events (
                event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                kind TEXT NOT NULL,
                note TEXT,
                actor_id INTEGER,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS resell_payout_history (
                payout_id INTEGER PRIMARY KEY AUTOINCREMENT,
                balance_event_id INTEGER UNIQUE,
                seller_id INTEGER NOT NULL,
                department_key TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT '',
                account_count INTEGER NOT NULL,
                hold_amount REAL NOT NULL,
                paid_amount REAL NOT NULL,
                admin_id INTEGER,
                created_at TEXT NOT NULL,
                FOREIGN KEY(balance_event_id) REFERENCES balance_events(event_id)
            );

            CREATE TABLE IF NOT EXISTS resell_departments (
                department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL UNIQUE,
                requirements TEXT NOT NULL DEFAULT '',
                purchase_price REAL NOT NULL,
                spam_check_enabled INTEGER NOT NULL DEFAULT 1,
                leomatch_check_enabled INTEGER NOT NULL DEFAULT 1,
                blacklist_check_enabled INTEGER NOT NULL DEFAULT 1,
                chat_count_check_enabled INTEGER NOT NULL DEFAULT 1,
                contact_count_check_enabled INTEGER NOT NULL DEFAULT 1,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS catalog_countries (
                country_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                icon_custom_emoji_id TEXT,
                icon_text TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS market_sellers (
                seller_id INTEGER PRIMARY KEY,
                public_id INTEGER UNIQUE,
                is_active INTEGER NOT NULL DEFAULT 1,
                display_name TEXT,
                seller_name TEXT,
                listing_price REAL NOT NULL DEFAULT 0,
                profile_note TEXT,
                commission_percent REAL NOT NULL DEFAULT 0,
                profile_configured_at TEXT,
                granted_by INTEGER,
                granted_at TEXT NOT NULL,
                revoked_at TEXT,
                deleted_at TEXT,
                FOREIGN KEY(seller_id) REFERENCES users(user_id)
            );

            CREATE TABLE IF NOT EXISTS market_seller_requests (
                user_id INTEGER PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                application_text TEXT,
                requested_at TEXT NOT NULL,
                decided_at TEXT,
                decided_by INTEGER,
                FOREIGN KEY(user_id) REFERENCES users(user_id)
            );
            CREATE TABLE IF NOT EXISTS market_countries (
                country_id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                icon_custom_emoji_id TEXT,
                icon_text TEXT,
                phone_country_code TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS market_departments (
                department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER NOT NULL,
                country_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                price REAL NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(seller_id) REFERENCES market_sellers(seller_id),
                FOREIGN KEY(country_id) REFERENCES market_countries(country_id)
            );
            CREATE TABLE IF NOT EXISTS market_products (
                product_id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER NOT NULL,
                country_id INTEGER NOT NULL,
                department_id INTEGER,
                session_path TEXT NOT NULL,
                json_path TEXT NOT NULL,
                phone TEXT,
                telegram_id INTEGER,
                username TEXT,
                first_name TEXT,
                twofa_password TEXT,
                price REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'available',
                created_at TEXT NOT NULL,
                sold_to INTEGER,
                sold_at TEXT,
                sold_price REAL,
                FOREIGN KEY(seller_id) REFERENCES market_sellers(seller_id),
                FOREIGN KEY(country_id) REFERENCES market_countries(country_id),
                FOREIGN KEY(department_id) REFERENCES market_departments(department_id)
            );
            CREATE TABLE IF NOT EXISTS market_cart_items (
                cart_item_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                UNIQUE(user_id, product_id),
                FOREIGN KEY(product_id) REFERENCES market_products(product_id)
            );

            CREATE TABLE IF NOT EXISTS market_purchases (
                purchase_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                product_id INTEGER NOT NULL UNIQUE,
                price REAL NOT NULL,
                seller_amount REAL,
                owner_fee REAL NOT NULL DEFAULT 0,
                commission_percent REAL NOT NULL DEFAULT 0,
                batch_id TEXT NOT NULL,
                hold_until TEXT NOT NULL,
                released_at TEXT,
                created_at TEXT NOT NULL,
                code_fetched_at TEXT,
                session_downloaded_at TEXT,
                tdata_downloaded_at TEXT,
                session_terminated_at TEXT,
                FOREIGN KEY(product_id) REFERENCES market_products(product_id)
            );
            CREATE TABLE IF NOT EXISTS market_reviews (
                review_id INTEGER PRIMARY KEY AUTOINCREMENT,
                purchase_id INTEGER NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                seller_id INTEGER NOT NULL,
                batch_id TEXT NOT NULL DEFAULT '',
                rating INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(purchase_id) REFERENCES market_purchases(purchase_id)
            );
            CREATE TABLE IF NOT EXISTS catalog_departments (
                department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                country_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                price REAL NOT NULL,
                description TEXT,
                extra_code TEXT,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_by INTEGER,
                created_at TEXT NOT NULL,
                UNIQUE(country_id, title, price),
                FOREIGN KEY(country_id) REFERENCES catalog_countries(country_id)
            );

            CREATE TABLE IF NOT EXISTS removed_product_departments (
                department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                country TEXT NOT NULL,
                title TEXT NOT NULL,
                price REAL NOT NULL,
                removed_by INTEGER,
                removed_at TEXT NOT NULL,
                UNIQUE(country, title, price)
            );

            CREATE TABLE IF NOT EXISTS crypto_payments (
                invoice_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                processed_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS crypto_invoices (
                invoice_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                credit_amount REAL NOT NULL DEFAULT 0,
                fiat TEXT NOT NULL,
                pay_url TEXT,
                status TEXT NOT NULL DEFAULT 'created',
                created_at TEXT NOT NULL,
                paid_at TEXT,
                processed_at TEXT,
                message_chat_id INTEGER,
                message_id INTEGER
            );


            CREATE TABLE IF NOT EXISTS xrocket_payments (
                invoice_id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                processed_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS xrocket_invoices (
                invoice_id TEXT PRIMARY KEY,
                client_invoice_id TEXT UNIQUE NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                credit_amount REAL NOT NULL DEFAULT 0,
                asset TEXT NOT NULL,
                pay_url TEXT,
                status TEXT NOT NULL DEFAULT 'created',
                created_at TEXT NOT NULL,
                paid_at TEXT,
                processed_at TEXT,
                message_chat_id INTEGER,
                message_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS withdraw_requests (
                request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                target_user_id INTEGER NOT NULL,
                provider TEXT NOT NULL,
                asset TEXT NOT NULL DEFAULT 'USDT',
                amount REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                spend_id TEXT UNIQUE NOT NULL,
                provider_transfer_id TEXT,
                error_text TEXT,
                created_at TEXT NOT NULL,
                reviewed_by INTEGER,
                reviewed_at TEXT,
                message_chat_id INTEGER,
                message_id INTEGER,
                withdraw_source TEXT NOT NULL DEFAULT 'sales'
            );
            CREATE TABLE IF NOT EXISTS heleket_invoices (invoice_id TEXT PRIMARY KEY, order_id TEXT UNIQUE NOT NULL, user_id INTEGER NOT NULL, amount REAL NOT NULL, credit_amount REAL NOT NULL DEFAULT 0, currency TEXT NOT NULL, pay_url TEXT, status TEXT NOT NULL DEFAULT 'check', created_at TEXT NOT NULL, message_chat_id INTEGER, message_id INTEGER);
            CREATE TABLE IF NOT EXISTS heleket_payments (invoice_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, amount REAL NOT NULL, processed_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS topup_requests (
                request_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                method TEXT NOT NULL,
                amount REAL NOT NULL,
                currency TEXT NOT NULL,
                credit_amount REAL NOT NULL DEFAULT 0,
                receipt_type TEXT NOT NULL,
                receipt_file_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                reviewed_by INTEGER,
                reviewed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS topup_reviewers (
                user_id INTEGER PRIMARY KEY,
                added_by INTEGER NOT NULL,
                added_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS service_orders (
                order_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                first_name TEXT,
                service_type TEXT NOT NULL,
                service_label TEXT NOT NULL,
                recipient TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                reviewed_by INTEGER,
                reviewed_at TEXT,
                external_provider TEXT,
                external_task_id TEXT,
                external_status TEXT,
                external_error TEXT,
                external_updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS channel_join_requests (
                user_id INTEGER PRIMARY KEY,
                chat_id INTEGER NOT NULL,
                chat_username TEXT,
                invite_link TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                requested_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        await db.executescript(
            """
            CREATE TABLE IF NOT EXISTS referral_settings (
                settings_id INTEGER PRIMARY KEY CHECK (settings_id = 1),
                is_enabled INTEGER NOT NULL DEFAULT 1,
                default_percent REAL NOT NULL DEFAULT 1,
                shop_enabled INTEGER NOT NULL DEFAULT 1,
                workout_enabled INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS referral_links (
                referred_id INTEGER PRIMARY KEY,
                referrer_id INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS referral_percent_overrides (
                user_id INTEGER PRIMARY KEY,
                percent REAL NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS referral_commissions (
                commission_id INTEGER PRIMARY KEY AUTOINCREMENT,
                referrer_id INTEGER NOT NULL,
                buyer_id INTEGER NOT NULL,
                source_kind TEXT NOT NULL,
                source_id TEXT NOT NULL,
                order_amount REAL NOT NULL,
                percent REAL NOT NULL,
                amount REAL NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(source_kind, source_id)
            );
            """
        )
        await db.execute(
            """
            INSERT OR IGNORE INTO referral_settings
            (settings_id, is_enabled, default_percent, shop_enabled, workout_enabled, updated_at)
            VALUES (1, 1, 1, 1, 1, ?)
            """,
            (utcnow(),),
        )
        async with db.execute("PRAGMA table_info(catalog_countries)") as cursor:
            catalog_country_columns = {row["name"] for row in await cursor.fetchall()}
        if "icon_custom_emoji_id" not in catalog_country_columns:
            await db.execute("ALTER TABLE catalog_countries ADD COLUMN icon_custom_emoji_id TEXT")
            logger.info("Добавлена колонка icon_custom_emoji_id в таблицу catalog_countries")
        if "icon_text" not in catalog_country_columns:
            await db.execute("ALTER TABLE catalog_countries ADD COLUMN icon_text TEXT")
            logger.info("Добавлена колонка icon_text в таблицу catalog_countries")

        await db.execute(
            """
            INSERT INTO catalog_countries (name, icon_custom_emoji_id, icon_text, is_active, created_at)
            SELECT DISTINCT country, NULL, NULL, 1, ?
            FROM products
            WHERE TRIM(country) != ''
            ON CONFLICT(name) DO NOTHING
            """,
            (utcnow(),),
        )

        async with db.execute("PRAGMA table_info(products)") as cursor:
            product_columns = {row["name"] for row in await cursor.fetchall()}
        if "purchase_started_at" not in product_columns:
            await db.execute("ALTER TABLE products ADD COLUMN purchase_started_at TEXT")
        if "code_fetched_at" not in product_columns:
            await db.execute("ALTER TABLE products ADD COLUMN code_fetched_at TEXT")
            logger.info("Добавлена колонка code_fetched_at в таблицу products")

        purchase_columns = await _table_columns(db, "purchases")
        if purchase_columns and "code_fetched_at" not in purchase_columns:
            await db.execute("ALTER TABLE purchases ADD COLUMN code_fetched_at TEXT")
        if purchase_columns and "session_downloaded_at" not in purchase_columns:
            await db.execute("ALTER TABLE purchases ADD COLUMN session_downloaded_at TEXT")
        if purchase_columns and "tdata_downloaded_at" not in purchase_columns:
            await db.execute("ALTER TABLE purchases ADD COLUMN tdata_downloaded_at TEXT")
        if purchase_columns and "shop_session_terminated_at" not in purchase_columns:
            await db.execute("ALTER TABLE purchases ADD COLUMN shop_session_terminated_at TEXT")
        if "skip_session_cleanup" not in product_columns:
            await db.execute("ALTER TABLE products ADD COLUMN skip_session_cleanup INTEGER NOT NULL DEFAULT 0")
            logger.info("Добавлена колонка skip_session_cleanup в таблицу products")

        async with db.execute("PRAGMA table_info(users)") as cursor:
            user_columns = {row["name"] for row in await cursor.fetchall()}
        if "agreement_accepted_at" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN agreement_accepted_at TEXT")
            logger.info("Добавлена колонка agreement_accepted_at в таблицу users")
        if "captcha_verified_at" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN captcha_verified_at TEXT")
            logger.info("Added captcha_verified_at column to users")
        if "market_rules_accepted_on" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN market_rules_accepted_on TEXT")
            logger.info("Added market_rules_accepted_on column to users")
        if "referral_balance" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN referral_balance REAL NOT NULL DEFAULT 0")
            logger.info("Added referral_balance column to users")
        if "sales_balance" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN sales_balance REAL NOT NULL DEFAULT 0")
            logger.info("Added sales_balance column to users")
        if "sales_hold" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN sales_hold REAL NOT NULL DEFAULT 0")
            logger.info("Added sales_hold column to users")
        if "bot_blocked" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN bot_blocked INTEGER NOT NULL DEFAULT 0")
            logger.info("Added bot_blocked column to users")
        if "resell_blocked" not in user_columns:
            await db.execute("ALTER TABLE users ADD COLUMN resell_blocked INTEGER NOT NULL DEFAULT 0")
            logger.info("Added resell_blocked column to users")

        # Preserve all-time statistics for payouts made before this table existed.
        async with db.execute(
            """
            SELECT event_id, user_id, amount, note, actor_id, created_at
            FROM balance_events
            WHERE kind = 'resell_payout'
              AND event_id NOT IN (
                  SELECT balance_event_id FROM resell_payout_history
                  WHERE balance_event_id IS NOT NULL
              )
            """
        ) as cursor:
            legacy_payouts = await cursor.fetchall()
        for payout in legacy_payouts:
            note = str(payout["note"] or "")
            account_match = re.search(r"(\d+) account\(s\)", note)
            if not account_match:
                continue
            hold_match = re.search(r"expected\s+([0-9]+(?:\.[0-9]+)?)", note)
            paid_amount = normalize_money(float(payout["amount"] or 0.0))
            hold_amount = normalize_money(float(hold_match.group(1))) if hold_match else paid_amount
            await db.execute(
                """
                INSERT OR IGNORE INTO resell_payout_history (
                    balance_event_id, seller_id, account_count, hold_amount,
                    paid_amount, admin_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(payout["event_id"]), int(payout["user_id"]),
                    int(account_match.group(1)), hold_amount, paid_amount,
                    payout["actor_id"], str(payout["created_at"]),
                ),
            )

        async with db.execute("PRAGMA table_info(purchases)") as cursor:
            purchase_columns = {row["name"] for row in await cursor.fetchall()}
        if "batch_id" not in purchase_columns:
            await db.execute("ALTER TABLE purchases ADD COLUMN batch_id TEXT")
            await db.execute("UPDATE purchases SET batch_id = CAST(purchase_id AS TEXT) WHERE batch_id IS NULL OR TRIM(batch_id) = ''")
            logger.info("Добавлена колонка batch_id в таблицу purchases")
        
        async with db.execute("PRAGMA table_info(topup_requests)") as cursor:
            topup_columns = {row["name"] for row in await cursor.fetchall()}
        if topup_columns and "credit_amount" not in topup_columns:
            await db.execute("ALTER TABLE topup_requests ADD COLUMN credit_amount REAL NOT NULL DEFAULT 0")
            await db.execute("UPDATE topup_requests SET credit_amount = amount WHERE credit_amount = 0")
            logger.info("Добавлена колонка credit_amount в таблицу topup_requests")

        async with db.execute("PRAGMA table_info(service_orders)") as cursor:
            service_order_columns = {row["name"] for row in await cursor.fetchall()}
        if service_order_columns and "reviewed_by" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN reviewed_by INTEGER")
        if service_order_columns and "reviewed_at" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN reviewed_at TEXT")
        if service_order_columns and "external_provider" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN external_provider TEXT")
        if service_order_columns and "external_task_id" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN external_task_id TEXT")
        if service_order_columns and "external_status" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN external_status TEXT")
        if service_order_columns and "external_error" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN external_error TEXT")
        if service_order_columns and "external_updated_at" not in service_order_columns:
            await db.execute("ALTER TABLE service_orders ADD COLUMN external_updated_at TEXT")

        async with db.execute("PRAGMA table_info(channel_join_requests)") as cursor:
            join_request_columns = {row["name"] for row in await cursor.fetchall()}
        if join_request_columns and "status" not in join_request_columns:
            await db.execute("ALTER TABLE channel_join_requests ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'")
        if join_request_columns and "updated_at" not in join_request_columns:
            await db.execute("ALTER TABLE channel_join_requests ADD COLUMN updated_at TEXT")
            await db.execute("UPDATE channel_join_requests SET updated_at = requested_at WHERE updated_at IS NULL")
        
        async with db.execute("PRAGMA table_info(crypto_invoices)") as cursor:
            crypto_invoice_columns = {row["name"] for row in await cursor.fetchall()}
        if "message_chat_id" not in crypto_invoice_columns:
            await db.execute("ALTER TABLE crypto_invoices ADD COLUMN message_chat_id INTEGER")
        if "message_id" not in crypto_invoice_columns:
            await db.execute("ALTER TABLE crypto_invoices ADD COLUMN message_id INTEGER")
        if crypto_invoice_columns and "credit_amount" not in crypto_invoice_columns:
            await db.execute("ALTER TABLE crypto_invoices ADD COLUMN credit_amount REAL NOT NULL DEFAULT 0")
            await db.execute("UPDATE crypto_invoices SET credit_amount = amount WHERE credit_amount = 0")
            logger.info("Added credit_amount column to crypto_invoices")

        async with db.execute("PRAGMA table_info(xrocket_invoices)") as cursor:
            xrocket_invoice_columns = {row["name"] for row in await cursor.fetchall()}
        if xrocket_invoice_columns and "credit_amount" not in xrocket_invoice_columns:
            await db.execute("ALTER TABLE xrocket_invoices ADD COLUMN credit_amount REAL NOT NULL DEFAULT 0")
            await db.execute("UPDATE xrocket_invoices SET credit_amount = amount WHERE credit_amount = 0")
            logger.info("Added credit_amount column to xrocket_invoices")

        async with db.execute("PRAGMA table_info(heleket_invoices)") as cursor:
            heleket_invoice_columns = {row["name"] for row in await cursor.fetchall()}
        if heleket_invoice_columns and "credit_amount" not in heleket_invoice_columns:
            await db.execute("ALTER TABLE heleket_invoices ADD COLUMN credit_amount REAL NOT NULL DEFAULT 0")
            await db.execute("UPDATE heleket_invoices SET credit_amount = amount WHERE credit_amount = 0")
            logger.info("Added credit_amount column to heleket_invoices")

        async with db.execute("PRAGMA table_info(withdraw_requests)") as cursor:
            withdraw_request_columns = {row["name"] for row in await cursor.fetchall()}
        if withdraw_request_columns and "message_chat_id" not in withdraw_request_columns:
            await db.execute("ALTER TABLE withdraw_requests ADD COLUMN message_chat_id INTEGER")
        if withdraw_request_columns and "withdraw_source" not in withdraw_request_columns:
            await db.execute("ALTER TABLE withdraw_requests ADD COLUMN withdraw_source TEXT NOT NULL DEFAULT 'sales'")
        if withdraw_request_columns and "message_id" not in withdraw_request_columns:
            await db.execute("ALTER TABLE withdraw_requests ADD COLUMN message_id INTEGER")

        async with db.execute("PRAGMA table_info(resell_departments)") as cursor:
            resell_department_columns = {row["name"] for row in await cursor.fetchall()}
        if resell_department_columns and "spam_check_enabled" not in resell_department_columns:
            await db.execute("ALTER TABLE resell_departments ADD COLUMN spam_check_enabled INTEGER NOT NULL DEFAULT 1")
        if resell_department_columns and "leomatch_check_enabled" not in resell_department_columns:
            await db.execute("ALTER TABLE resell_departments ADD COLUMN leomatch_check_enabled INTEGER NOT NULL DEFAULT 1")
        if resell_department_columns and "blacklist_check_enabled" not in resell_department_columns:
            await db.execute("ALTER TABLE resell_departments ADD COLUMN blacklist_check_enabled INTEGER NOT NULL DEFAULT 1")
        if resell_department_columns and "chat_count_check_enabled" not in resell_department_columns:
            await db.execute("ALTER TABLE resell_departments ADD COLUMN chat_count_check_enabled INTEGER NOT NULL DEFAULT 1")
        if resell_department_columns and "contact_count_check_enabled" not in resell_department_columns:
            await db.execute("ALTER TABLE resell_departments ADD COLUMN contact_count_check_enabled INTEGER NOT NULL DEFAULT 1")
        if resell_department_columns:
            await _release_deleted_resell_department_titles(db)

        market_seller_columns = await _table_columns(db, "market_sellers")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "public_id", "public_id INTEGER")
        await _ensure_market_seller_public_ids(db)
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "display_name", "display_name TEXT")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "seller_name", "seller_name TEXT")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "listing_price", "listing_price REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "profile_note", "profile_note TEXT")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "commission_percent", "commission_percent REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "profile_configured_at", "profile_configured_at TEXT")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "granted_by", "granted_by INTEGER")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "granted_at", "granted_at TEXT NOT NULL DEFAULT ''")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "revoked_at", "revoked_at TEXT")
        await _add_column_if_missing(db, "market_sellers", market_seller_columns, "deleted_at", "deleted_at TEXT")
        market_country_columns = await _table_columns(db, "market_countries")
        await _add_column_if_missing(db, "market_countries", market_country_columns, "icon_custom_emoji_id", "icon_custom_emoji_id TEXT")
        await _add_column_if_missing(db, "market_countries", market_country_columns, "icon_text", "icon_text TEXT")
        await _add_column_if_missing(db, "market_countries", market_country_columns, "phone_country_code", "phone_country_code TEXT NOT NULL DEFAULT ''")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS market_departments (
                department_id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER NOT NULL,
                country_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                description TEXT,
                price REAL NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY(seller_id) REFERENCES market_sellers(seller_id),
                FOREIGN KEY(country_id) REFERENCES market_countries(country_id)
            )
        """)
        market_product_columns = await _table_columns(db, "market_products")
        await _add_column_if_missing(db, "market_products", market_product_columns, "price", "price REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_products", market_product_columns, "twofa_password", "twofa_password TEXT")
        await _add_column_if_missing(db, "market_products", market_product_columns, "department_id", "department_id INTEGER")
        await _ensure_market_departments(db)
        await _ensure_market_cart_shared_products(db)
        market_purchase_columns = await _table_columns(db, "market_purchases")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "seller_amount", "seller_amount REAL")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "seller_released_amount", "seller_released_amount REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "owner_fee", "owner_fee REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "commission_percent", "commission_percent REAL NOT NULL DEFAULT 0")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "released_at", "released_at TEXT")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "review_reminded_at", "review_reminded_at TEXT")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "code_fetched_at", "code_fetched_at TEXT")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "session_downloaded_at", "session_downloaded_at TEXT")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "tdata_downloaded_at", "tdata_downloaded_at TEXT")
        await _add_column_if_missing(db, "market_purchases", market_purchase_columns, "session_terminated_at", "session_terminated_at TEXT")
        market_review_columns = await _table_columns(db, "market_reviews")
        await _add_column_if_missing(db, "market_reviews", market_review_columns, "batch_id", "batch_id TEXT NOT NULL DEFAULT ''")
        await db.execute(
            """
            UPDATE market_reviews
            SET batch_id = COALESCE(
                (
                    SELECT COALESCE(NULLIF(mpur.batch_id, ''), CAST(mpur.purchase_id AS TEXT))
                    FROM market_purchases mpur
                    WHERE mpur.purchase_id = market_reviews.purchase_id
                ),
                CAST(purchase_id AS TEXT)
            )
            WHERE batch_id IS NULL OR TRIM(batch_id) = ''
            """
        )
        await db.execute("UPDATE market_purchases SET seller_amount = price WHERE seller_amount IS NULL")
        await _create_db_indexes(db)
        await _record_schema_version(db)
        await db.commit()
        logger.info("DB initialized | schema_version=%s | indexes=%s", DB_SCHEMA_VERSION, len(DB_INDEXES))


async def get_db_health() -> dict[str, object]:
    async with get_db_conn() as db:
        async with db.execute("PRAGMA integrity_check") as cursor:
            integrity_row = await cursor.fetchone()
        async with db.execute("PRAGMA quick_check") as cursor:
            quick_row = await cursor.fetchone()
        async with db.execute("PRAGMA page_count") as cursor:
            page_count = int((await cursor.fetchone())[0] or 0)
        async with db.execute("PRAGMA page_size") as cursor:
            page_size = int((await cursor.fetchone())[0] or 0)
        async with db.execute("SELECT value FROM app_meta WHERE key = 'db_schema_version'") as cursor:
            schema_row = await cursor.fetchone()
        async with db.execute("SELECT name FROM sqlite_master WHERE type='index' ORDER BY name") as cursor:
            index_rows = await cursor.fetchall()
        async with db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name") as cursor:
            table_rows = await cursor.fetchall()
    return {
        "path": str(DB_PATH),
        "schema_version": str(schema_row["value"] if schema_row else "0"),
        "expected_schema_version": DB_SCHEMA_VERSION,
        "integrity_check": str(integrity_row[0] if integrity_row else "unknown"),
        "quick_check": str(quick_row[0] if quick_row else "unknown"),
        "size_bytes": page_count * page_size,
        "tables": [str(row["name"]) for row in table_rows],
        "indexes": [str(row["name"]) for row in index_rows],
    }


async def optimize_db() -> None:
    async with get_db_conn() as db:
        await db.execute("PRAGMA optimize")
        await db.execute("PRAGMA wal_checkpoint(PASSIVE)")
        await db.commit()


async def vacuum_db() -> None:
    # Use only during planned maintenance. VACUUM can take time on large SQLite files.
    async with get_db_conn() as db:
        await db.execute("VACUUM")
        await db.commit()


async def record_channel_join_request(
    user_id: int,
    chat_id: int,
    chat_username: str | None,
    invite_link: str | None,
) -> None:
    async with get_db_conn() as db:
        now = utcnow()
        await db.execute(
            """
            INSERT INTO channel_join_requests (user_id, chat_id, chat_username, invite_link, status, requested_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                chat_id = excluded.chat_id,
                chat_username = excluded.chat_username,
                invite_link = excluded.invite_link,
                status = 'pending',
                requested_at = excluded.requested_at,
                updated_at = excluded.updated_at
            """,
            (user_id, chat_id, chat_username or "", invite_link or "", now, now),
        )
        await db.commit()


async def record_channel_member(
    user_id: int,
    chat_id: int,
    chat_username: str | None,
    status: str = "joined",
) -> None:
    async with get_db_conn() as db:
        now = utcnow()
        await db.execute(
            """
            INSERT INTO channel_join_requests (user_id, chat_id, chat_username, invite_link, status, requested_at, updated_at)
            VALUES (?, ?, ?, '', ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                chat_id = excluded.chat_id,
                chat_username = excluded.chat_username,
                status = excluded.status,
                updated_at = excluded.updated_at
            """,
            (user_id, chat_id, chat_username or "", status, now, now),
        )
        await db.commit()


async def get_channel_join_request(user_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM channel_join_requests WHERE user_id = ?", (user_id,)) as cursor:
            return await cursor.fetchone()


async def has_channel_join_request(user_id: int) -> bool:
    return await get_channel_join_request(user_id) is not None


async def update_channel_join_status(user_id: int, status: str) -> None:
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE channel_join_requests SET status = ?, updated_at = ? WHERE user_id = ?",
            (status, utcnow(), user_id),
        )
        await db.commit()


async def remove_channel_join_request(user_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute("DELETE FROM channel_join_requests WHERE user_id = ?", (user_id,))
        await db.commit()


async def get_app_meta(key: str) -> str | None:
    async with get_db_conn() as db:
        async with db.execute("SELECT value FROM app_meta WHERE key = ?", (key,)) as cursor:
            row = await cursor.fetchone()
            return row["value"] if row else None


async def set_app_meta(key: str, value: str) -> None:
    async with get_db_conn() as db:
        await db.execute(
            """
            INSERT INTO app_meta (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        await db.commit()


RESELL_ENABLED_META_KEY = "resell_enabled"
RESELL_BUTTON_VISIBLE_META_KEY = "resell_button_visible"
SHOP_BUTTON_VISIBLE_META_KEY = "shop_button_visible"
MARKET_BUTTON_VISIBLE_META_KEY = "market_button_visible"


async def is_shop_button_visible() -> bool:
    """Return whether the shop buy button is visible in the user menu."""
    value = await get_app_meta(SHOP_BUTTON_VISIBLE_META_KEY)
    return value != "0"


async def set_shop_button_visible(visible: bool) -> None:
    """Persist the shop buy button visibility flag."""
    await set_app_meta(SHOP_BUTTON_VISIBLE_META_KEY, "1" if visible else "0")


async def is_market_button_visible() -> bool:
    """Return whether the market button is visible in the user menu."""
    value = await get_app_meta(MARKET_BUTTON_VISIBLE_META_KEY)
    return value != "0"


async def set_market_button_visible(visible: bool) -> None:
    """Persist the market button visibility flag."""
    await set_app_meta(MARKET_BUTTON_VISIBLE_META_KEY, "1" if visible else "0")


async def is_resell_enabled() -> bool:
    """Return the global buyback availability flag (enabled by default)."""
    value = await get_app_meta(RESELL_ENABLED_META_KEY)
    return value != "0"


async def set_resell_enabled(enabled: bool) -> None:
    """Persist the global buyback availability flag."""
    await set_app_meta(RESELL_ENABLED_META_KEY, "1" if enabled else "0")


async def is_resell_button_visible() -> bool:
    """Return whether the buyback button is visible in the user menu."""
    value = await get_app_meta(RESELL_BUTTON_VISIBLE_META_KEY)
    return value != "0"


async def set_resell_button_visible(visible: bool) -> None:
    """Persist the buyback button visibility flag."""
    await set_app_meta(RESELL_BUTTON_VISIBLE_META_KEY, "1" if visible else "0")


WORKOUT_ENABLED_META_KEY = "workout_enabled"
WORKOUT_BUTTON_VISIBLE_META_KEY = "workout_button_visible"
WORKOUT_PRICE_META_KEY = "workout_price"
WORKOUT_DESCRIPTION_META_KEY = "workout_description"
WORKOUT_TITLE = "Нерег IMO, BEBE, WHOOSH"
WORKOUT_CODE_ATTEMPTS = 10
WORKOUT_CODE_TTL_HOURS = 6


async def is_workout_enabled() -> bool:
    value = await get_app_meta(WORKOUT_ENABLED_META_KEY)
    return value != "0"


async def set_workout_enabled(enabled: bool) -> None:
    await set_app_meta(WORKOUT_ENABLED_META_KEY, "1" if enabled else "0")


async def is_workout_button_visible() -> bool:
    value = await get_app_meta(WORKOUT_BUTTON_VISIBLE_META_KEY)
    return value != "0"


async def set_workout_button_visible(visible: bool) -> None:
    await set_app_meta(WORKOUT_BUTTON_VISIBLE_META_KEY, "1" if visible else "0")


async def get_workout_price() -> float:
    value = await get_app_meta(WORKOUT_PRICE_META_KEY)
    try:
        return normalize_money(float(value or 0))
    except (TypeError, ValueError):
        return 0.0


async def set_workout_price(price: float) -> None:
    await set_app_meta(WORKOUT_PRICE_META_KEY, str(normalize_money(price)))


async def get_workout_description() -> str:
    return await get_app_meta(WORKOUT_DESCRIPTION_META_KEY) or ""


async def set_workout_description(description: str) -> None:
    await set_app_meta(WORKOUT_DESCRIPTION_META_KEY, description.strip())


async def create_workout_account(*, session_path: str, phone: str = "", telegram_id: int | None = None, username: str = "", first_name: str = "", twofa_password: str = "", created_by: int) -> int:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            INSERT INTO workout_accounts (session_path, phone, telegram_id, username, first_name, twofa_password, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (session_path, phone or "", telegram_id, username or "", first_name or "", twofa_password or "", created_by, utcnow()),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def get_workout_account(account_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM workout_accounts WHERE account_id = ?", (int(account_id),)) as cursor:
            return await cursor.fetchone()


async def count_workout_accounts(status: str | None = None) -> int:
    query = "SELECT COUNT(*) AS total FROM workout_accounts WHERE status != 'removed'"
    args: list[object] = []
    if status:
        query += " AND status = ?"
        args.append(status)
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            row = await cursor.fetchone()
            return int(row["total"] or 0) if row else 0


async def list_workout_accounts(status: str | None = None, *, limit: int = 20, offset: int = 0) -> list:
    query = "SELECT * FROM workout_accounts WHERE status != 'removed'"
    args: list[object] = []
    if status:
        query += " AND status = ?"
        args.append(status)
    query += " ORDER BY account_id DESC LIMIT ? OFFSET ?"
    args.extend([int(limit), int(offset)])
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            return await cursor.fetchall()


async def add_workout_to_cart(user_id: int) -> tuple[bool, str, int | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            """
            SELECT account_id
            FROM workout_accounts a
            WHERE a.status = 'clean'
              AND NOT EXISTS (SELECT 1 FROM workout_cart_items c WHERE c.user_id = ? AND c.account_id = a.account_id)
            ORDER BY a.account_id ASC
            LIMIT 1
            """,
            (int(user_id),),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            async with db.execute("SELECT COUNT(*) AS total FROM workout_accounts WHERE status = 'clean'") as cursor:
                count_row = await cursor.fetchone()
            await db.rollback()
            return False, "already_in_cart" if count_row and int(count_row["total"] or 0) > 0 else "not_available", None
        account_id = int(row["account_id"])
        await db.execute("INSERT INTO workout_cart_items (user_id, account_id, added_at) VALUES (?, ?, ?)", (int(user_id), account_id, utcnow()))
        await db.commit()
        return True, "ok", account_id


async def count_workout_cart_items(user_id: int) -> int:
    async with get_db_conn() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM workout_cart_items WHERE user_id = ?", (int(user_id),)) as cursor:
            row = await cursor.fetchone()
            return int(row["total"] or 0) if row else 0


async def get_workout_cart_capacity(user_id: int) -> tuple[int, int, int]:
    stock = await count_workout_accounts("clean")
    in_cart = await count_workout_cart_items(user_id)
    return stock, in_cart, max(0, stock - in_cart)


async def list_workout_cart_items(user_id: int) -> list:
    price = await get_workout_price()
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT c.cart_item_id, c.added_at AS cart_added_at, a.*, ? AS title, ? AS country, ? AS price
            FROM workout_cart_items c
            JOIN workout_accounts a ON a.account_id = c.account_id
            WHERE c.user_id = ?
            ORDER BY c.cart_item_id DESC
            """,
            (WORKOUT_TITLE, "Отработки", price, int(user_id)),
        ) as cursor:
            return await cursor.fetchall()


async def remove_workout_from_cart(user_id: int, account_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute("DELETE FROM workout_cart_items WHERE user_id = ? AND account_id = ?", (int(user_id), int(account_id)))
        await db.commit()
        return bool(cursor.rowcount)

async def mark_workout_account_removed(account_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE workout_accounts SET status = 'removed' WHERE account_id = ? AND status != 'removed'",
            (int(account_id),),
        )
        await db.execute("DELETE FROM workout_cart_items WHERE account_id = ?", (int(account_id),))
        await db.commit()
        return bool(cursor.rowcount)


async def remove_workout_cart_tail(user_id: int, quantity: int) -> int:
    quantity = max(0, int(quantity))
    if quantity <= 0:
        return 0
    async with get_db_conn() as db:
        async with db.execute("SELECT cart_item_id FROM workout_cart_items WHERE user_id = ? ORDER BY cart_item_id DESC LIMIT ?", (int(user_id), quantity)) as cursor:
            ids = [int(row["cart_item_id"]) for row in await cursor.fetchall()]
        if not ids:
            return 0
        placeholders = ", ".join("?" for _ in ids)
        cursor = await db.execute(f"DELETE FROM workout_cart_items WHERE cart_item_id IN ({placeholders})", tuple(ids))
        await db.commit()
        return int(cursor.rowcount or 0)


async def purchase_workout_cart(user_id: int) -> PurchaseResult:
    async with get_db_conn() as db:
        try:
            await db.execute("PRAGMA busy_timeout=5000")
            await db.execute("BEGIN IMMEDIATE")
        except aiosqlite.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                logger.warning("Workout checkout DB busy before transaction | user=%s | error=%s", user_id, exc)
                return PurchaseResult(False, "db_busy", 0.0)
            raise
        try:
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
                user = await cursor.fetchone()
            if not user:
                await db.rollback()
                return PurchaseResult(False, "user_not_found", 0.0)
            async with db.execute(
                """
                SELECT a.*
                FROM workout_cart_items c
                JOIN workout_accounts a ON a.account_id = c.account_id
                WHERE c.user_id = ?
                ORDER BY c.cart_item_id ASC
                """,
                (int(user_id),),
            ) as cursor:
                accounts = await cursor.fetchall()
            if not accounts:
                await db.rollback()
                return PurchaseResult(False, "cart_empty", float(user["balance"]))
            unavailable = [int(account["account_id"]) for account in accounts if account["status"] != "clean"]
            if unavailable:
                await db.rollback()
                return PurchaseResult(False, "not_available", float(user["balance"]), unavailable_ids=unavailable)
            async with db.execute("SELECT value FROM app_meta WHERE key = ?", (WORKOUT_PRICE_META_KEY,)) as cursor:
                price_row = await cursor.fetchone()
            try:
                price = normalize_money(float((price_row["value"] if price_row else None) or 0))
            except (TypeError, ValueError):
                price = 0.0
            if price <= 0:
                await db.rollback()
                return PurchaseResult(False, "price_not_set", float(user["balance"]))
            total = normalize_money(price * len(accounts))
            balance = float(user["balance"])
            if balance + MONEY_EPSILON < total:
                await db.rollback()
                return PurchaseResult(False, "insufficient_funds", balance, total=total, subtotal=total)
            now = utcnow()
            expires_at = (datetime.now(timezone.utc) + timedelta(hours=WORKOUT_CODE_TTL_HOURS)).isoformat(timespec="seconds")
            batch_id = uuid.uuid4().hex
            new_balance = normalize_money(balance - total)
            await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, int(user_id)))
            account_ids = [int(account["account_id"]) for account in accounts]
            await db.execute(
                "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'purchase', ?, NULL, ?)",
                (int(user_id), -total, f"Покупка отработок: {', '.join(str(account_id) for account_id in account_ids)}", now),
            )
            delivered: list[dict[str, object]] = []
            for account in accounts:
                account_id = int(account["account_id"])
                await db.execute(
                    "UPDATE workout_accounts SET status = 'worked', sold_to = ?, sold_at = ?, sold_price = ? WHERE account_id = ? AND status = 'clean'",
                    (int(user_id), now, price, account_id),
                )
                await db.execute(
                    """
                    INSERT INTO workout_purchases (user_id, account_id, price, batch_id, created_at, expires_at, code_attempts_left)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (int(user_id), account_id, price, batch_id, now, expires_at, WORKOUT_CODE_ATTEMPTS),
                )
                item = dict(account)
                item["price"] = price
                item["title"] = WORKOUT_TITLE
                item["country"] = "Отработки"
                delivered.append(item)
            await db.execute("DELETE FROM workout_cart_items WHERE user_id = ?", (int(user_id),))
            await db.commit()
            return PurchaseResult(True, "ok", new_balance, product_ids=account_ids, products=delivered, total=total, batch_id=batch_id, subtotal=total)
        except aiosqlite.OperationalError as exc:
            await db.rollback()
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                logger.warning("Workout checkout DB busy during transaction | user=%s | error=%s", user_id, exc)
                return PurchaseResult(False, "db_busy", 0.0)
            raise
        except Exception:
            await db.rollback()
            raise
async def list_user_workout_purchase_groups(user_id: int) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            WITH grouped AS (
                SELECT *, COALESCE(NULLIF(batch_id, ''), CAST(purchase_id AS TEXT)) AS group_id
                FROM workout_purchases
                WHERE user_id = ?
            )
            SELECT group_id, COUNT(*) AS items_count, COALESCE(SUM(price), 0) AS total_price,
                   MIN(created_at) AS created_at, MAX(purchase_id) AS last_purchase_id,
                   (SELECT a.phone FROM grouped g2 JOIN workout_accounts a ON a.account_id = g2.account_id WHERE g2.group_id = grouped.group_id ORDER BY g2.purchase_id ASC LIMIT 1) AS first_phone
            FROM grouped
            GROUP BY group_id
            ORDER BY last_purchase_id DESC
            """,
            (int(user_id),),
        ) as cursor:
            return await cursor.fetchall()


async def list_user_workout_batch_purchases(user_id: int, batch_id: str) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*, a.phone, a.username, a.first_name, a.twofa_password, a.session_path, a.status, ? AS title, 'Отработки' AS country
            FROM workout_purchases p
            JOIN workout_accounts a ON a.account_id = p.account_id
            WHERE p.user_id = ? AND COALESCE(NULLIF(p.batch_id, ''), CAST(p.purchase_id AS TEXT)) = ?
            ORDER BY p.purchase_id ASC
            """,
            (WORKOUT_TITLE, int(user_id), str(batch_id)),
        ) as cursor:
            return await cursor.fetchall()


async def get_user_workout_purchase(user_id: int, purchase_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*, a.phone, a.username, a.first_name, a.twofa_password, a.session_path, a.status, ? AS title, 'Отработки' AS country
            FROM workout_purchases p
            JOIN workout_accounts a ON a.account_id = p.account_id
            WHERE p.user_id = ? AND p.purchase_id = ?
            """,
            (WORKOUT_TITLE, int(user_id), int(purchase_id)),
        ) as cursor:
            return await cursor.fetchone()


async def mark_workout_code_attempt(user_id: int, purchase_id: int) -> tuple[bool, str, int]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT code_attempts_left, expires_at FROM workout_purchases WHERE user_id = ? AND purchase_id = ?", (int(user_id), int(purchase_id))) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            return False, "not_found", 0
        expires_at = datetime.fromisoformat(str(row["expires_at"]))
        if datetime.now(timezone.utc) > expires_at:
            await db.rollback()
            return False, "expired", int(row["code_attempts_left"] or 0)
        attempts = int(row["code_attempts_left"] or 0)
        if attempts <= 0:
            await db.rollback()
            return False, "attempts_exhausted", 0
        attempts -= 1
        await db.execute("UPDATE workout_purchases SET code_attempts_left = ?, code_fetched_at = ? WHERE user_id = ? AND purchase_id = ?", (attempts, utcnow(), int(user_id), int(purchase_id)))
        await db.commit()
        return True, "ok", attempts


async def remove_workout_accounts_by_status(status: str) -> int:
    async with get_db_conn() as db:
        cursor = await db.execute("UPDATE workout_accounts SET status = 'removed' WHERE status = ?", (status,))
        await db.execute("DELETE FROM workout_cart_items WHERE account_id NOT IN (SELECT account_id FROM workout_accounts WHERE status = 'clean')")
        await db.commit()
        return int(cursor.rowcount or 0)

async def upsert_user(user_id: int, username: str | None, first_name: str | None) -> None:
    now = utcnow()
    async with get_db_conn() as db:
        await db.execute(
            """
            INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = excluded.first_name,
                last_seen_at = excluded.last_seen_at
            """,
            (user_id, username or "", first_name or "", now, now),
        )
        await db.commit()



async def get_active_mirror_by_owner(owner_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM mirror_bots WHERE owner_id = ? AND status = 'active' ORDER BY mirror_id DESC LIMIT 1",
            (int(owner_id),),
        ) as cursor:
            return await cursor.fetchone()


async def get_active_mirror_by_bot_id(bot_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM mirror_bots WHERE bot_id = ? AND status = 'active' ORDER BY mirror_id DESC LIMIT 1",
            (int(bot_id),),
        ) as cursor:
            return await cursor.fetchone()


async def register_mirror_client(mirror_id: int, user_id: int) -> bool:
    async with get_db_conn() as db:
        async with db.execute("SELECT owner_id FROM mirror_bots WHERE mirror_id = ? AND status = 'active'", (int(mirror_id),)) as cursor:
            mirror = await cursor.fetchone()
        if not mirror:
            return False
        owner_id = int(mirror["owner_id"])
        if owner_id == int(user_id):
            return False
        async with db.execute(
            "SELECT client_id FROM mirror_clients WHERE mirror_id = ? AND user_id = ?",
            (int(mirror_id), int(user_id)),
        ) as cursor:
            existing = await cursor.fetchone()
        now = utcnow()
        await db.execute(
            """
            INSERT INTO mirror_clients (mirror_id, owner_id, user_id, first_seen_at, last_seen_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, mirror_id) DO UPDATE SET last_seen_at = excluded.last_seen_at
            """,
            (int(mirror_id), owner_id, int(user_id), now, now),
        )
        await db.commit()
        return existing is None


async def get_mirror_client_link(user_id: int, owner_id: int | None = None):
    query = """
        SELECT
            mc.*,
            mb.username AS mirror_username,
            mb.bot_id AS mirror_bot_id,
            mb.status AS mirror_status
        FROM mirror_clients mc
        JOIN mirror_bots mb ON mb.mirror_id = mc.mirror_id
        WHERE mc.user_id = ?
    """
    params: list[object] = [int(user_id)]
    if owner_id is not None:
        query += " AND mc.owner_id = ?"
        params.append(int(owner_id))
    query += " ORDER BY mc.first_seen_at DESC LIMIT 1"
    async with get_db_conn() as db:
        async with db.execute(query, params) as cursor:
            return await cursor.fetchone()


async def user_has_active_mirror(owner_id: int) -> bool:
    return await get_active_mirror_by_owner(owner_id) is not None


async def create_mirror_for_owner(owner_id: int) -> int:
    existing = await get_active_mirror_by_owner(owner_id)
    if existing:
        return int(existing["mirror_id"])
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            INSERT INTO mirror_bots (owner_id, title, status, created_at)
            VALUES (?, ?, 'active', ?)
            """,
            (int(owner_id), "TAIMarket Mirror", utcnow()),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def delete_owner_mirror(owner_id: int, mirror_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE mirror_bots
            SET status = 'deleted', deleted_at = ?
            WHERE owner_id = ? AND mirror_id = ? AND status = 'active'
            """,
            (utcnow(), int(owner_id), int(mirror_id)),
        )
        await db.commit()
        return bool(cursor.rowcount)



async def list_connected_mirror_bots() -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT * FROM mirror_bots
            WHERE status = 'active' AND token IS NOT NULL AND TRIM(token) != ''
            ORDER BY mirror_id ASC
            """
        ) as cursor:
            return await cursor.fetchall()

async def attach_managed_bot_to_owner_mirror(owner_id: int, *, bot_id: int, username: str, token: str) -> int:
    mirror_id = await create_mirror_for_owner(owner_id)
    async with get_db_conn() as db:
        await db.execute(
            """
            UPDATE mirror_bots
            SET bot_id = ?, username = ?, token = ?
            WHERE mirror_id = ? AND owner_id = ? AND status = 'active'
            """,
            (int(bot_id), username.strip().lstrip("@"), token, int(mirror_id), int(owner_id)),
        )
        await db.commit()
    return int(mirror_id)


async def get_mirror_stats(mirror_id: int) -> dict[str, float | int]:
    async with get_db_conn() as db:
        async with db.execute("SELECT owner_id FROM mirror_bots WHERE mirror_id = ?", (int(mirror_id),)) as cursor:
            mirror = await cursor.fetchone()
        owner_id = int(mirror["owner_id"] or 0) if mirror else 0
        async with db.execute("SELECT COUNT(*) AS total FROM mirror_clients WHERE mirror_id = ?", (int(mirror_id),)) as cursor:
            clients = await cursor.fetchone()
        async with db.execute("SELECT COUNT(*) AS total, COALESCE(SUM(amount), 0) AS amount FROM referral_commissions WHERE referrer_id = ?", (owner_id,)) as cursor:
            commissions = await cursor.fetchone()
        async with db.execute("SELECT referral_balance FROM users WHERE user_id = ?", (owner_id,)) as cursor:
            owner = await cursor.fetchone()
    total_amount = float(commissions["amount"] or 0) if commissions else 0.0
    available_amount = float(owner["referral_balance"] or 0) if owner else 0.0
    return {
        "clients": int(clients["total"] or 0) if clients else 0,
        "orders": int(commissions["total"] or 0) if commissions else 0,
        "earned": normalize_money(total_amount),
        "paid": normalize_money(max(0.0, total_amount - available_amount)),
        "available": normalize_money(max(0.0, available_amount)),
    }


async def get_mirror_admin_stats() -> dict[str, float | int]:
    """Aggregate mirror activity for the referral-system admin panel."""
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                COUNT(*) AS created_count,
                COALESCE(SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), 0) AS active_count,
                COALESCE(SUM(CASE WHEN status = 'active' AND TRIM(COALESCE(token, '')) != '' THEN 1 ELSE 0 END), 0) AS connected_count
            FROM mirror_bots
            """
        ) as cursor:
            mirrors = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                COUNT(*) AS sold_count,
                COALESCE(SUM(order_amount), 0) AS turnover,
                COALESCE(SUM(amount), 0) AS commission
            FROM referral_commissions
            """
        ) as cursor:
            sales = await cursor.fetchone()
    return {
        "created_count": int(mirrors["created_count"] or 0) if mirrors else 0,
        "active_count": int(mirrors["active_count"] or 0) if mirrors else 0,
        "connected_count": int(mirrors["connected_count"] or 0) if mirrors else 0,
        "sold_count": int(sales["sold_count"] or 0) if sales else 0,
        "turnover": normalize_money(float(sales["turnover"] or 0.0)) if sales else 0.0,
        "commission": normalize_money(float(sales["commission"] or 0.0)) if sales else 0.0,
    }


async def list_mirror_leaderboard(*, limit: int = 10) -> list:
    limit = max(1, min(int(limit or 10), 100))
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                mb.mirror_id,
                mb.owner_id,
                mb.username AS mirror_username,
                mb.status AS mirror_status,
                u.username AS owner_username,
                u.first_name AS owner_first_name,
                (SELECT COUNT(*) FROM mirror_clients mc WHERE mc.mirror_id = mb.mirror_id) AS clients_count,
                (SELECT COUNT(*) FROM referral_commissions rc WHERE rc.referrer_id = mb.owner_id) AS sold_count,
                (SELECT COALESCE(SUM(rc.order_amount), 0) FROM referral_commissions rc WHERE rc.referrer_id = mb.owner_id) AS turnover,
                (SELECT COALESCE(SUM(rc.amount), 0) FROM referral_commissions rc WHERE rc.referrer_id = mb.owner_id) AS commission
            FROM mirror_bots mb
            LEFT JOIN users u ON u.user_id = mb.owner_id
            ORDER BY sold_count DESC, turnover DESC, clients_count DESC, mb.mirror_id ASC
            LIMIT ?
            """,
            (limit,),
        ) as cursor:
            return await cursor.fetchall()


async def list_shop_buyer_leaderboard(*, limit: int | None = 10) -> list:
    query = """
        SELECT
            p.user_id,
            u.username,
            u.first_name,
            COUNT(*) AS products_count,
            COALESCE(SUM(p.price), 0) AS total_spent,
            MIN(p.created_at) AS first_purchase_at,
            MAX(p.created_at) AS last_purchase_at
        FROM purchases p
        LEFT JOIN users u ON u.user_id = p.user_id
        GROUP BY p.user_id, u.username, u.first_name
        ORDER BY products_count DESC, total_spent DESC, last_purchase_at DESC, p.user_id ASC
    """
    params: tuple[object, ...] = ()
    if limit is not None:
        query += " LIMIT ?"
        params = (max(1, min(int(limit or 10), 100)),)
    async with get_db_conn() as db:
        async with db.execute(query, params) as cursor:
            return await cursor.fetchall()


async def get_user(user_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cursor:
            return await cursor.fetchone()


async def search_users(query: str, *, limit: int = 20):
    """Find bot users by exact Telegram ID or by username/name."""
    raw_query = (query or "").strip()
    if not raw_query:
        return []

    normalized = re.sub(r"^https?://t\.me/", "", raw_query, flags=re.IGNORECASE)
    normalized = normalized.strip().lstrip("@").split("/", 1)[0].strip()
    limit = max(1, min(int(limit or 20), 50))

    if normalized.isdigit():
        user = await get_user(int(normalized))
        return [user] if user else []

    if len(normalized) < 2:
        return []

    escaped = normalized.replace("", "\\").replace("%", "\\%").replace("_", "\\_")
    prefix = f"{escaped}%"
    contains = f"%{escaped}%"
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE LIMIT 1",
            (normalized,),
        ) as cursor:
            exact_user = await cursor.fetchone()
        if exact_user:
            return [exact_user]

        async with db.execute(
            """
            SELECT users.*,
                   CASE
                       WHEN username COLLATE NOCASE LIKE ? ESCAPE '\\' THEN 0
                       WHEN first_name COLLATE NOCASE LIKE ? ESCAPE '\\' THEN 1
                       ELSE 2
                   END AS search_rank
            FROM users
            WHERE username COLLATE NOCASE LIKE ? ESCAPE '\\'
               OR first_name COLLATE NOCASE LIKE ? ESCAPE '\\'
            ORDER BY search_rank ASC, last_seen_at DESC, user_id ASC
            LIMIT ?
            """,
            (prefix, contains, prefix, contains, limit),
        ) as cursor:
            return await cursor.fetchall()


async def get_seller_access_status(user_id: int) -> str | None:
    async with get_db_conn() as db:
        async with db.execute("SELECT status FROM seller_access_requests WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return str(row["status"]) if row else None


async def request_seller_access(user_id: int) -> bool:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT status FROM seller_access_requests WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if row and str(row["status"]) in {"pending", "approved"}:
            await db.rollback()
            return False
        now = utcnow()
        await db.execute(
            """
            INSERT INTO seller_access_requests (user_id, status, requested_at, decided_at, decided_by)
            VALUES (?, 'pending', ?, NULL, NULL)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'pending', requested_at = excluded.requested_at,
                decided_at = NULL, decided_by = NULL
            """,
            (user_id, now),
        )
        await db.commit()
        return True


async def decide_seller_access(user_id: int, approved: bool, decided_by: int) -> bool:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT status FROM seller_access_requests WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row or str(row["status"]) != "pending":
            await db.rollback()
            return False
        await db.execute(
            "UPDATE seller_access_requests SET status = ?, decided_at = ?, decided_by = ? WHERE user_id = ?",
            ("approved" if approved else "rejected", utcnow(), decided_by, user_id),
        )
        await db.commit()
        return True


async def has_user_accepted_agreement(user_id: int) -> bool:
    async with get_db_conn() as db:
        async with db.execute("SELECT agreement_accepted_at FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return bool(row and (row["agreement_accepted_at"] or "").strip())


async def has_user_captcha_passed(user_id: int) -> bool:
    async with get_db_conn() as db:
        async with db.execute("SELECT captcha_verified_at FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return bool(row and (row["captcha_verified_at"] or "").strip())


async def mark_user_captcha_passed(user_id: int) -> None:
    async with get_db_conn() as db:
        now = utcnow()
        await db.execute(
            """
            INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at, captcha_verified_at)
            VALUES (?, '', '', ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                captcha_verified_at = COALESCE(users.captcha_verified_at, excluded.captcha_verified_at)
            """,
            (user_id, now, now, now),
        )
        await db.commit()

async def has_user_accepted_market_rules_today(user_id: int, today: str) -> bool:
    async with get_db_conn() as db:
        async with db.execute("SELECT market_rules_accepted_on FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return bool(row and str(row["market_rules_accepted_on"] or "") == str(today))


async def mark_user_market_rules_accepted(user_id: int, today: str) -> None:
    async with get_db_conn() as db:
        now = utcnow()
        await db.execute(
            """
            INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at, market_rules_accepted_on)
            VALUES (?, '', '', ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                market_rules_accepted_on = excluded.market_rules_accepted_on
            """,
            (user_id, now, now, str(today)),
        )
        await db.commit()

async def accept_user_agreement(user_id: int) -> None:
    async with get_db_conn() as db:
        now = utcnow()
        await db.execute(
            """
            INSERT INTO users (user_id, username, first_name, joined_at, last_seen_at, agreement_accepted_at)
            VALUES (?, '', '', ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_seen_at = excluded.last_seen_at,
                agreement_accepted_at = COALESCE(users.agreement_accepted_at, excluded.agreement_accepted_at)
            """,
            (user_id, now, now, now),
        )
        await db.commit()


async def list_user_ids() -> list[int]:
    async with get_db_conn() as db:
        async with db.execute("SELECT user_id FROM users ORDER BY joined_at ASC") as cursor:
            rows = await cursor.fetchall()
            return [int(row["user_id"]) for row in rows]


async def list_broadcast_user_ids(audience: str) -> list[int]:
    """Return active recipients for a general or approved-sellers broadcast."""
    audience = (audience or "").strip().lower()
    if audience not in {"all", "sellers"}:
        raise ValueError("invalid_broadcast_audience")
    async with get_db_conn() as db:
        if audience == "sellers":
            query = """
                SELECT u.user_id
                FROM users AS u
                JOIN seller_access_requests AS s ON s.user_id = u.user_id
                WHERE s.status = 'approved'
                  AND COALESCE(u.bot_blocked, 0) = 0
                  AND COALESCE(u.resell_blocked, 0) = 0
                ORDER BY u.joined_at ASC
            """
        else:
            query = """
                SELECT user_id FROM users
                WHERE COALESCE(bot_blocked, 0) = 0
                ORDER BY joined_at ASC
            """
        async with db.execute(query) as cursor:
            rows = await cursor.fetchall()
    return [int(row["user_id"]) for row in rows]


async def get_user_block_status(user_id: int) -> dict[str, bool]:
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT bot_blocked, resell_blocked FROM users WHERE user_id = ?",
            (int(user_id),),
        ) as cursor:
            row = await cursor.fetchone()
    return {
        "bot_blocked": bool(row and row["bot_blocked"]),
        "resell_blocked": bool(row and row["resell_blocked"]),
    }


async def set_user_block_status(user_id: int, scope: str, blocked: bool) -> dict[str, bool]:
    scope = (scope or "").strip().lower()
    column = {"bot": "bot_blocked", "resell": "resell_blocked"}.get(scope)
    if not column:
        raise ValueError("invalid_block_scope")
    async with get_db_conn() as db:
        async with db.execute("SELECT 1 FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
            if not await cursor.fetchone():
                raise ValueError("user_not_found")
        await db.execute(
            f"UPDATE users SET {column} = ? WHERE user_id = ?",
            (1 if blocked else 0, int(user_id)),
        )
        await db.commit()
    return await get_user_block_status(user_id)


async def get_balance(user_id: int) -> float:
    row = await get_user(user_id)
    return float(row["balance"]) if row else 0.0


async def ensure_sales_balance_columns(db) -> None:
    async with db.execute("PRAGMA table_info(users)") as cursor:
        columns = {row["name"] for row in await cursor.fetchall()}
    changed = False
    if "sales_balance" not in columns:
        await db.execute("ALTER TABLE users ADD COLUMN sales_balance REAL NOT NULL DEFAULT 0")
        changed = True
    if "sales_hold" not in columns:
        await db.execute("ALTER TABLE users ADD COLUMN sales_hold REAL NOT NULL DEFAULT 0")
        changed = True
    if changed:
        await db.commit()


async def get_user_balances(user_id: int) -> dict[str, float]:
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        async with db.execute(
            "SELECT balance, sales_balance, sales_hold FROM users WHERE user_id = ?",
            (user_id,),
        ) as cursor:
            row = await cursor.fetchone()
    if not row:
        return {"purchase_balance": 0.0, "sales_balance": 0.0, "sales_hold": 0.0}
    return {
        "purchase_balance": float(row["balance"] or 0.0),
        "sales_balance": float(row["sales_balance"] or 0.0),
        "sales_hold": float(row["sales_hold"] or 0.0),
    }


async def add_sales_hold(user_id: int, amount: float, kind: str = "resell_hold", note: str = "", actor_id: int | None = None) -> tuple[float, float]:
    amount = normalize_money(amount)
    if amount <= MONEY_EPSILON:
        balances = await get_user_balances(user_id)
        return balances["sales_balance"], balances["sales_hold"]
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        now = utcnow()
        async with db.execute("SELECT sales_balance, sales_hold FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, balance, sales_balance, sales_hold, joined_at, last_seen_at) VALUES (?, '', '', 0, 0, ?, ?, ?)",
                (user_id, amount, now, now),
            )
            sales_balance = 0.0
            sales_hold = amount
        else:
            sales_balance = float(row["sales_balance"] or 0.0)
            sales_hold = normalize_money(float(row["sales_hold"] or 0.0) + amount)
            await db.execute(
                "UPDATE users SET sales_hold = ?, last_seen_at = ? WHERE user_id = ?",
                (sales_hold, now, user_id),
            )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, amount, kind, note, actor_id, now),
        )
        await db.commit()
        return sales_balance, sales_hold



async def release_sales_hold(user_id: int, amount: float, kind: str = "resell_hold_release", note: str = "", actor_id: int | None = None) -> tuple[float, float]:
    amount = normalize_money(amount)
    if amount <= MONEY_EPSILON:
        balances = await get_user_balances(user_id)
        return balances["sales_balance"], balances["sales_hold"]
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT sales_balance, sales_hold FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("seller_not_found")
        sales_balance = float(row["sales_balance"] or 0.0)
        current_hold = float(row["sales_hold"] or 0.0)
        release_amount = min(amount, current_hold)
        sales_hold = normalize_money(current_hold - release_amount)
        now = utcnow()
        await db.execute(
            "UPDATE users SET sales_hold = ?, last_seen_at = ? WHERE user_id = ?",
            (sales_hold, now, user_id),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, normalize_money(-release_amount), kind, note, actor_id, now),
        )
        await db.commit()
        return sales_balance, sales_hold
async def confirm_sales_hold(user_id: int, amount: float, kind: str = "resell_confirm", note: str = "", actor_id: int | None = None) -> tuple[float, float]:
    amount = normalize_money(amount)
    if amount <= MONEY_EPSILON:
        balances = await get_user_balances(user_id)
        return balances["sales_balance"], balances["sales_hold"]
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT sales_balance, sales_hold FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("seller_not_found")
        current_hold = float(row["sales_hold"] or 0.0)
        if current_hold + MONEY_EPSILON < amount:
            await db.rollback()
            raise ValueError("not_enough_sales_hold")
        sales_hold = normalize_money(current_hold - amount)
        sales_balance = normalize_money(float(row["sales_balance"] or 0.0) + amount)
        now = utcnow()
        await db.execute(
            "UPDATE users SET sales_balance = ?, sales_hold = ?, last_seen_at = ? WHERE user_id = ?",
            (sales_balance, sales_hold, now, user_id),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, amount, kind, note, actor_id, now),
        )
        await db.commit()
        return sales_balance, sales_hold


async def settle_sales_hold(
    user_id: int,
    hold_amount: float,
    payout_amount: float,
    kind: str = "resell_payout",
    note: str = "",
    actor_id: int | None = None,
    payout_account_count: int = 0,
    payout_source: str = "",
    payout_department_key: str = "",
) -> tuple[float, float]:
    hold_amount = normalize_money(hold_amount)
    payout_amount = normalize_money(payout_amount)
    if hold_amount < -MONEY_EPSILON or payout_amount < -MONEY_EPSILON:
        raise ValueError("invalid_amount")
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT sales_balance, sales_hold FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("seller_not_found")
        current_hold = float(row["sales_hold"] or 0.0)
        if current_hold + MONEY_EPSILON < hold_amount:
            await db.rollback()
            raise ValueError("not_enough_sales_hold")
        sales_hold = normalize_money(current_hold - hold_amount)
        sales_balance = normalize_money(float(row["sales_balance"] or 0.0) + payout_amount)
        now = utcnow()
        await db.execute(
            "UPDATE users SET sales_balance = ?, sales_hold = ?, last_seen_at = ? WHERE user_id = ?",
            (sales_balance, sales_hold, now, user_id),
        )
        payout_event = await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, payout_amount, kind, note, actor_id, now),
        )
        if kind == "resell_payout" and int(payout_account_count) > 0:
            await db.execute(
                """
                INSERT INTO resell_payout_history (
                    balance_event_id, seller_id, department_key, source,
                    account_count, hold_amount, paid_amount, admin_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(payout_event.lastrowid), int(user_id),
                    str(payout_department_key or ""), str(payout_source or ""),
                    int(payout_account_count), hold_amount, payout_amount,
                    actor_id, now,
                ),
            )
        if abs(payout_amount - hold_amount) > MONEY_EPSILON:
            await db.execute(
                "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'resell_payout_adjustment', ?, ?, ?)",
                (user_id, normalize_money(payout_amount - hold_amount), f"Adjusted payout: hold {hold_amount}, paid {payout_amount}. {note}", actor_id, now),
            )
        await db.commit()
        return sales_balance, sales_hold



async def create_withdraw_request(user_id: int, target_user_id: int, provider: str, amount: float, asset: str = "USDT") -> tuple[int, float]:
    amount = normalize_money(amount)
    provider = (provider or "").strip().lower()
    asset = (asset or "USDT").strip().upper()
    if amount < 2.0 or provider not in {"crypto", "xrocket"} or asset != "USDT" or int(target_user_id) <= 0:
        raise ValueError("invalid_withdraw_request")
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT sales_balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("user_not_found")
        sales_balance = float(row["sales_balance"] or 0.0)
        if sales_balance + MONEY_EPSILON < amount:
            await db.rollback()
            raise ValueError("not_enough_sales_balance")
        new_sales_balance = normalize_money(sales_balance - amount)
        now = utcnow()
        spend_id = f"wd_{user_id}_{uuid.uuid4().hex[:24]}"
        await db.execute(
            "UPDATE users SET sales_balance = ?, last_seen_at = ? WHERE user_id = ?",
            (new_sales_balance, now, user_id),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'withdraw_hold', ?, NULL, ?)",
            (user_id, -amount, f"Withdraw request hold via {provider} to {target_user_id}", now),
        )
        cursor = await db.execute(
            """
            INSERT INTO withdraw_requests (user_id, target_user_id, provider, asset, amount, status, spend_id, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?, ?)
            """,
            (user_id, target_user_id, provider, asset, amount, spend_id, now),
        )
        request_id = int(cursor.lastrowid)
        await db.commit()
        return request_id, new_sales_balance


async def create_referral_withdraw_request(user_id: int, target_user_id: int, provider: str, amount: float, asset: str = "USDT") -> tuple[int, float]:
    amount = normalize_money(amount)
    provider = (provider or "").strip().lower()
    asset = (asset or "USDT").strip().upper()
    if amount < 3.0 or provider not in {"crypto", "xrocket"} or asset != "USDT" or int(target_user_id) <= 0:
        raise ValueError("invalid_referral_withdraw_request")
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT referral_balance FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("user_not_found")
        balance = float(row["referral_balance"] or 0.0)
        if balance + MONEY_EPSILON < amount:
            await db.rollback()
            raise ValueError("not_enough_referral_balance")
        new_balance = normalize_money(balance - amount)
        now = utcnow()
        spend_id = f"refwd_{user_id}_{uuid.uuid4().hex[:21]}"
        await db.execute("UPDATE users SET referral_balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, int(user_id)))
        await db.execute("INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'referral_withdraw_hold', ?, NULL, ?)", (int(user_id), -amount, f"Referral withdraw via {provider} to {target_user_id}", now))
        cursor = await db.execute("INSERT INTO withdraw_requests (user_id, target_user_id, provider, asset, amount, status, spend_id, created_at, withdraw_source) VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, 'referral')", (int(user_id), int(target_user_id), provider, asset, amount, spend_id, now))
        await db.commit()
        return int(cursor.lastrowid), new_balance
async def get_withdraw_request(request_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM withdraw_requests WHERE request_id = ?", (request_id,)) as cursor:
            return await cursor.fetchone()


async def set_withdraw_request_message(request_id: int, chat_id: int, message_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE withdraw_requests SET message_chat_id = ?, message_id = ? WHERE request_id = ?",
            (int(chat_id), int(message_id), int(request_id)),
        )
        await db.commit()


async def claim_withdraw_request(request_id: int) -> bool:
    """Atomically reserve a pending request for one admin transfer attempt."""
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        cursor = await db.execute(
            "UPDATE withdraw_requests SET status = 'processing' WHERE request_id = ? AND status = 'pending'",
            (request_id,),
        )
        if cursor.rowcount != 1:
            await db.rollback()
            return False
        await db.commit()
        return True


async def reset_withdraw_request_pending(request_id: int, error_text: str = "") -> None:
    """Release a failed provider attempt without returning the reserved balance."""
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE withdraw_requests SET status = 'pending', error_text = ? WHERE request_id = ? AND status = 'processing'",
            (str(error_text or ""), request_id),
        )
        await db.commit()


async def requeue_interrupted_withdraw_requests() -> int:
    """Recover requests left in processing after an ungraceful bot restart."""
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE withdraw_requests
            SET status = 'pending',
                error_text = 'Бот был перезапущен во время выплаты. Проверьте перевод и повторите при необходимости.'
            WHERE status = 'processing'
            """
        )
        await db.commit()
        return int(cursor.rowcount or 0)


async def mark_withdraw_request_paid(request_id: int, provider_transfer_id: str, admin_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT status FROM withdraw_requests WHERE request_id = ?", (request_id,)) as cursor:
            row = await cursor.fetchone()
        if not row or row["status"] not in {"pending", "processing"}:
            await db.rollback()
            raise ValueError("withdraw_not_pending")
        await db.execute(
            "UPDATE withdraw_requests SET status = 'paid', provider_transfer_id = ?, reviewed_by = ?, reviewed_at = ? WHERE request_id = ?",
            (str(provider_transfer_id or ""), admin_id, utcnow(), request_id),
        )
        await db.commit()


async def reject_withdraw_request(request_id: int, admin_id: int, error_text: str = "") -> tuple[int, float]:
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT * FROM withdraw_requests WHERE request_id = ?", (request_id,)) as cursor:
            row = await cursor.fetchone()
        if not row or row["status"] != "pending":
            await db.rollback()
            raise ValueError("withdraw_not_pending")
        user_id = int(row["user_id"])
        amount = normalize_money(float(row["amount"] or 0.0))
        balance_column = "referral_balance" if str(row["withdraw_source"] or "sales") == "referral" else "sales_balance"
        async with db.execute(f"SELECT {balance_column} FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user_row = await cursor.fetchone()
        current_balance = float(user_row[balance_column] or 0.0) if user_row else 0.0
        returned_balance = normalize_money(current_balance + amount)
        now = utcnow()
        await db.execute(f"UPDATE users SET {balance_column} = ?, last_seen_at = ? WHERE user_id = ?", (returned_balance, now, user_id))
        await db.execute(
            "UPDATE withdraw_requests SET status = 'rejected', error_text = ?, reviewed_by = ?, reviewed_at = ? WHERE request_id = ?",
            (str(error_text or ""), admin_id, now, request_id),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'withdraw_return', ?, ?, ?)",
            (user_id, amount, f"Withdraw request #{request_id} rejected/returned", admin_id, now),
        )
        await db.commit()
        return user_id, returned_balance
async def exchange_sales_to_purchase(user_id: int, amount: float, actor_id: int | None = None) -> tuple[float, float, float]:
    amount = normalize_money(amount)
    if amount <= MONEY_EPSILON:
        raise ValueError("invalid_amount")
    async with get_db_conn() as db:
        await ensure_sales_balance_columns(db)
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT balance, sales_balance, sales_hold FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("user_not_found")
        sales_balance = float(row["sales_balance"] or 0.0)
        if sales_balance + MONEY_EPSILON < amount:
            await db.rollback()
            raise ValueError("not_enough_sales_balance")
        purchase_balance = normalize_money(float(row["balance"] or 0.0) + amount)
        new_sales_balance = normalize_money(sales_balance - amount)
        sales_hold = float(row["sales_hold"] or 0.0)
        now = utcnow()
        await db.execute(
            "UPDATE users SET balance = ?, sales_balance = ?, last_seen_at = ? WHERE user_id = ?",
            (purchase_balance, new_sales_balance, now, user_id),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'sales_exchange_out', ?, ?, ?)",
            (user_id, -amount, "Exchange sales balance to purchase balance", actor_id, now),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'purchase_exchange_in', ?, ?, ?)",
            (user_id, amount, "Exchange from sales balance", actor_id, now),
        )
        await db.commit()
        return new_sales_balance, purchase_balance, sales_hold


async def add_balance(user_id: int, amount: float, kind: str, note: str, actor_id: int | None = None) -> float:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        current = float(row["balance"]) if row else 0.0
        new_balance = normalize_money(current + amount)
        if row:
            await db.execute(
                "UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?",
                (new_balance, utcnow(), user_id),
            )
        else:
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, balance, joined_at, last_seen_at) VALUES (?, '', '', ?, ?, ?)",
                (user_id, new_balance, utcnow(), utcnow()),
            )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, amount, kind, note, actor_id, utcnow()),
        )
        await db.commit()
        return new_balance


async def adjust_user_balance(
    user_id: int,
    *,
    balance_kind: str,
    action: str,
    amount: float = 0.0,
    note: str,
    actor_id: int | None = None,
) -> dict[str, float]:
    if balance_kind not in {"purchase", "sales"}:
        raise ValueError("invalid_balance_kind")
    if action not in {"topup", "withdraw", "reset"}:
        raise ValueError("invalid_balance_action")
    column = "balance" if balance_kind == "purchase" else "sales_balance"
    event_kind = f"admin_{balance_kind}_{action}"
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        await ensure_sales_balance_columns(db)
        now = utcnow()
        async with db.execute("SELECT balance, sales_balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
        if row:
            current_purchase = float(row["balance"] or 0.0)
            current_sales = float(row["sales_balance"] or 0.0)
        else:
            current_purchase = 0.0
            current_sales = 0.0
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, balance, sales_balance, joined_at, last_seen_at) VALUES (?, '', '', 0, 0, ?, ?)",
                (user_id, now, now),
            )
        current = current_purchase if balance_kind == "purchase" else current_sales
        if action == "reset":
            delta = -current
            new_value = 0.0
        else:
            amount = normalize_money(amount)
            delta = amount if action == "topup" else -amount
            new_value = normalize_money(current + delta)
        if new_value < -MONEY_EPSILON:
            await db.rollback()
            raise ValueError("not_enough_balance")
        new_value = max(0.0, new_value)
        await db.execute(f"UPDATE users SET {column} = ?, last_seen_at = ? WHERE user_id = ?", (new_value, now, user_id))
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, delta, event_kind, note, actor_id, now),
        )
        await db.commit()
        if balance_kind == "purchase":
            return {"purchase_balance": new_value, "sales_balance": current_sales}
        return {"purchase_balance": current_purchase, "sales_balance": new_value}


async def adjust_referral_balance(
    user_id: int,
    *,
    action: str,
    amount: float = 0.0,
    note: str,
    actor_id: int | None = None,
) -> dict[str, float]:
    """Change a user's available referral balance and leave an auditable event."""
    if action not in {"set", "topup", "withdraw", "reset"}:
        raise ValueError("invalid_referral_balance_action")

    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        now = utcnow()
        async with db.execute(
            "SELECT referral_balance FROM users WHERE user_id = ?", (int(user_id),)
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            raise ValueError("user_not_found")

        current = normalize_money(float(row["referral_balance"] or 0.0))
        normalized_amount = normalize_money(amount)
        if normalized_amount < 0:
            await db.rollback()
            raise ValueError("invalid_referral_balance_amount")

        if action == "reset":
            new_value = 0.0
        elif action == "set":
            new_value = normalized_amount
        elif action == "topup":
            new_value = normalize_money(current + normalized_amount)
        else:
            if normalized_amount > current + MONEY_EPSILON:
                await db.rollback()
                raise ValueError("not_enough_referral_balance")
            new_value = normalize_money(current - normalized_amount)

        delta = normalize_money(new_value - current)
        await db.execute(
            "UPDATE users SET referral_balance = ?, last_seen_at = ? WHERE user_id = ?",
            (new_value, now, int(user_id)),
        )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(user_id),
                delta,
                f"admin_referral_{action}",
                note,
                actor_id,
                now,
            ),
        )
        await db.commit()
        return {"previous_balance": current, "referral_balance": new_value, "delta": delta}


async def create_service_order_with_charge(
    *,
    user_id: int,
    username: str | None,
    first_name: str | None,
    service_type: str,
    service_label: str,
    recipient: str,
    quantity: int,
    amount: float,
) -> tuple[bool, float, int | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user = await cursor.fetchone()
        if not user:
            await db.rollback()
            return False, 0.0, None
        balance = float(user["balance"])
        if balance + MONEY_EPSILON < amount:
            await db.rollback()
            return False, balance, None
        new_balance = normalize_money(balance - amount)
        now = utcnow()
        await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, user_id))
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'service_order', ?, NULL, ?)",
            (user_id, -amount, service_label, now),
        )
        async with db.execute(
            """
            INSERT INTO service_orders (
                user_id, username, first_name, service_type, service_label,
                recipient, quantity, amount, status, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            RETURNING order_id
            """,
            (user_id, username, first_name, service_type, service_label, recipient, quantity, amount, now),
        ) as cursor:
            row = await cursor.fetchone()
        await db.commit()
        return True, new_balance, int(row["order_id"])



async def mark_service_order_external_task(order_id: int, *, provider: str, task_id: str, status: str, error: str = "") -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE service_orders
            SET external_provider = ?, external_task_id = ?, external_status = ?, external_error = ?, external_updated_at = ?
            WHERE order_id = ?
            """,
            (provider, str(task_id), status, error[:1000], utcnow(), int(order_id)),
        )
        await db.commit()
        return bool(cursor.rowcount)

async def get_service_order(order_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM service_orders WHERE order_id = ?", (order_id,)) as cursor:
            return await cursor.fetchone()


async def approve_service_order(order_id: int, reviewer_id: int) -> tuple[bool, str, float | None, int | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT * FROM service_orders WHERE order_id = ?", (order_id,)) as cursor:
            order = await cursor.fetchone()
        if not order:
            await db.rollback()
            return False, "not_found", None, None
        if order["status"] != "pending":
            await db.rollback()
            return False, order["status"], float(order["amount"]), int(order["user_id"])

        await db.execute(
            "UPDATE service_orders SET status = 'delivered', reviewed_by = ?, reviewed_at = ? WHERE order_id = ?",
            (reviewer_id, utcnow(), order_id),
        )
        await db.commit()
        return True, "delivered", float(order["amount"]), int(order["user_id"])


async def reject_service_order(order_id: int, reviewer_id: int) -> tuple[bool, str, float | None, int | None, float | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT * FROM service_orders WHERE order_id = ?", (order_id,)) as cursor:
            order = await cursor.fetchone()
        if not order:
            await db.rollback()
            return False, "not_found", None, None, None
        if order["status"] != "pending":
            await db.rollback()
            return False, order["status"], float(order["amount"]), int(order["user_id"]), None

        amount = float(order["amount"])
        user_id = int(order["user_id"])
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user = await cursor.fetchone()
        if user:
            new_balance = float(user["balance"]) + amount
            await db.execute(
                "UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?",
                (new_balance, utcnow(), user_id),
            )
        else:
            new_balance = amount
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, balance, joined_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, order["username"] or "", order["first_name"] or "", new_balance, utcnow(), utcnow()),
            )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'service_refund', ?, ?, ?)",
            (user_id, amount, f"Возврат по заявке #{order_id}: {order['service_label']}", reviewer_id, utcnow()),
        )
        await db.execute(
            "UPDATE service_orders SET status = 'rejected', reviewed_by = ?, reviewed_at = ? WHERE order_id = ?",
            (reviewer_id, utcnow(), order_id),
        )
        await db.commit()
        return True, "rejected", amount, user_id, new_balance


async def create_product(*, title: str, country: str, price: float, description: str, extra_code: str, session_path: str, phone: str, telegram_id: int | None, username: str, first_name: str, twofa_password: str, created_by: int) -> int:
    async with get_db_conn() as db:
        await db.execute(
            "DELETE FROM removed_product_departments WHERE country = ? AND title = ? AND price = ?",
            (country, title, price),
        )
        async with db.execute(
            "SELECT country_id FROM catalog_countries WHERE name = ? AND is_active = 1",
            (country,),
        ) as cursor:
            catalog_country = await cursor.fetchone()
        if catalog_country:
            await db.execute(
                """
                INSERT INTO catalog_departments (
                    country_id, title, price, description, extra_code, is_active, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(country_id, title, price) DO UPDATE SET
                    description = COALESCE(NULLIF(excluded.description, ''), catalog_departments.description),
                    extra_code = COALESCE(NULLIF(excluded.extra_code, ''), catalog_departments.extra_code),
                    is_active = 1
                """,
                (catalog_country["country_id"], title, float(price), description or "", extra_code or "", created_by, utcnow()),
            )
        cursor = await db.execute(
            """
            INSERT INTO products (
                title, country, price, description, extra_code, session_path,
                phone, telegram_id, username, first_name, twofa_password,
                created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (title, country, price, description, extra_code, session_path, phone, telegram_id, username, first_name, twofa_password, created_by, utcnow()),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def update_product_session_path(product_id: int, session_path: str) -> None:
    async with get_db_conn() as db:
        await db.execute("UPDATE products SET session_path = ? WHERE product_id = ?", (session_path, product_id))
        await db.commit()


async def get_product(product_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM products WHERE product_id = ?", (product_id,)) as cursor:
            return await cursor.fetchone()


async def find_existing_product_identity(
    *,
    session_path: str = "",
    phone: str = "",
    telegram_id: int | None = None,
    extra_code: str = "",
):
    conditions: list[str] = []
    args: list[object] = []
    session_path = (session_path or "").strip()
    phone = (phone or "").strip()
    phone_digits = "".join(ch for ch in phone if ch.isdigit())
    extra_code = (extra_code or "").strip()
    if session_path:
        conditions.append("session_path = ?")
        args.append(session_path)
    if phone_digits:
        normalized_phone_sql = (
            "replace(replace(replace(replace(replace(replace(replace(replace("
            "replace(replace(COALESCE(phone, ''), '+', ''), ' ', ''), '-', ''), "
            "'(', ''), ')', ''), '.', ''), CHAR(9), ''), CHAR(10), ''), CHAR(13), ''), "
            "'\u00a0', '')"
        )
        conditions.append(f"{normalized_phone_sql} = ?")
        args.append(phone_digits)
    if telegram_id is not None:
        conditions.append("telegram_id = ?")
        args.append(int(telegram_id))
    if extra_code:
        conditions.append("extra_code = ?")
        args.append(extra_code)
    if not conditions:
        return None
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT *
            FROM products
            WHERE status != 'removed'
              AND ({' OR '.join(conditions)})
            ORDER BY product_id DESC
            LIMIT 1
            """,
            tuple(args),
        ) as cursor:
            return await cursor.fetchone()


async def search_products(query: str, limit: int = 20):
    value = (query or "").strip()
    if not value:
        return []
    clean_id = value[1:].strip() if value.startswith("#") else value
    product_id = int(clean_id) if clean_id.isdigit() else None
    phone_digits = "".join(ch for ch in value if ch.isdigit())
    normalized_phone_sql = (
        "replace(replace(replace(replace(replace(replace(replace(replace("
        "replace(replace(COALESCE(phone, ''), '+', ''), ' ', ''), '-', ''), "
        "'(', ''), ')', ''), '.', ''), CHAR(9), ''), CHAR(10), ''), CHAR(13), ''), "
        "'\u00a0', '')"
    )
    limit = max(1, int(limit or 20))
    async with get_db_conn() as db:
        if product_id is not None:
            async with db.execute(
                "SELECT * FROM products WHERE product_id = ? AND status != 'removed'",
                (product_id,),
            ) as cursor:
                row = await cursor.fetchone()
            if row:
                return [row]

        args: list[object] = []
        conditions: list[str] = []
        rank_cases: list[str] = []

        raw_like = f"%{value}%"
        if len(value) >= 5 and not value.isdigit():
            conditions.append("phone LIKE ?")
            args.append(raw_like)
            rank_cases.append("WHEN phone = ? THEN 10")
            rank_cases.append("WHEN phone LIKE ? THEN 40")

        rank_args: list[object] = []
        if len(value) >= 5 and not value.isdigit():
            rank_args.extend([value, raw_like])

        if phone_digits:
            conditions.append(f"{normalized_phone_sql} = ?")
            args.append(phone_digits)
            rank_cases.append(f"WHEN {normalized_phone_sql} = ? THEN 0")
            rank_args.append(phone_digits)

        if len(phone_digits) >= 7:
            digit_like = f"%{phone_digits}%"
            conditions.append(f"{normalized_phone_sql} LIKE ?")
            args.append(digit_like)
            rank_cases.append(f"WHEN {normalized_phone_sql} LIKE ? THEN 30")
            rank_args.append(digit_like)

        if not conditions:
            return []

        rank_sql = "CASE " + " ".join(rank_cases) + " ELSE 99 END"
        async with db.execute(
            f"""
            SELECT *
            FROM products
            WHERE status != 'removed'
              AND ({" OR ".join(conditions)})
            ORDER BY {rank_sql}, product_id DESC
            LIMIT ?
            """,
            tuple(args + rank_args + [limit]),
        ) as cursor:
            return await cursor.fetchall()


async def mark_product_session_cleanup_disabled(product_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute("UPDATE products SET skip_session_cleanup = 1 WHERE product_id = ?", (product_id,))
        await db.commit()


async def list_country_counts():
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                c.country_id,
                c.name AS country,
                c.icon_custom_emoji_id,
                c.icon_text,
                COUNT(p.product_id) AS total,
                MIN(p.price) AS min_price
            FROM catalog_countries c
            LEFT JOIN products p ON p.country = c.name AND p.status = 'available'
            WHERE c.is_active = 1
            GROUP BY c.country_id, c.name, c.icon_custom_emoji_id, c.icon_text, c.created_at
            ORDER BY c.created_at ASC, c.country_id ASC
            """
        ) as cursor:
            return await cursor.fetchall()


async def list_catalog_countries(*, include_inactive: bool = False):
    query = "SELECT * FROM catalog_countries"
    if not include_inactive:
        query += " WHERE is_active = 1"
    query += " ORDER BY created_at ASC, country_id ASC"
    async with get_db_conn() as db:
        async with db.execute(query) as cursor:
            return await cursor.fetchall()


async def get_catalog_country(country_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM catalog_countries WHERE country_id = ? AND is_active = 1",
            (country_id,),
        ) as cursor:
            return await cursor.fetchone()


async def create_catalog_department(*, country_id: int, title: str, price: float, description: str, extra_code: str, created_by: int) -> int:
    normalized_title = " ".join((title or "").strip().split())
    if len(normalized_title) < 3:
        raise ValueError("Название отдела слишком короткое.")
    if price < 0:
        raise ValueError("Цена не может быть отрицательной.")
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT country_id FROM catalog_countries WHERE country_id = ? AND is_active = 1",
            (country_id,),
        ) as cursor:
            country = await cursor.fetchone()
        if not country:
            raise ValueError("Страна не найдена.")
        async with db.execute(
            """
            INSERT INTO catalog_departments (
                country_id, title, price, description, extra_code, is_active, created_by, created_at
            ) VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(country_id, title, price) DO UPDATE SET
                description = excluded.description,
                extra_code = excluded.extra_code,
                is_active = 1,
                created_by = excluded.created_by
            RETURNING department_id
            """,
            (country_id, normalized_title, float(price), description or "", extra_code or "", created_by, utcnow()),
        ) as cursor:
            row = await cursor.fetchone()
            await db.commit()
            return int(row["department_id"])


async def get_catalog_department(department_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT d.*, c.name AS country
            FROM catalog_departments d
            JOIN catalog_countries c ON c.country_id = d.country_id
            WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
            """,
            (department_id,),
        ) as cursor:
            return await cursor.fetchone()


async def add_catalog_country(name: str, icon_custom_emoji_id: str | None = None, icon_text: str | None = None) -> int:
    normalized = " ".join((name or "").strip().split())
    if len(normalized) < 2:
        raise ValueError("Название страны слишком короткое.")
    icon_id = (icon_custom_emoji_id or "").strip() or None
    text_icon = (icon_text or "").strip() or None
    async with get_db_conn() as db:
        now = utcnow()
        async with db.execute(
            "SELECT country_id, is_active FROM catalog_countries WHERE name = ?",
            (normalized,),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing:
            country_id = int(existing["country_id"])
            if int(existing["is_active"] or 0):
                raise ValueError("Страна уже есть в каталоге.")
            if icon_id:
                await db.execute(
                    """
                    UPDATE catalog_countries
                    SET is_active = 1, icon_custom_emoji_id = ?, icon_text = NULL, created_at = ?
                    WHERE country_id = ?
                    """,
                    (icon_id, now, country_id),
                )
            elif text_icon:
                await db.execute(
                    """
                    UPDATE catalog_countries
                    SET is_active = 1, icon_custom_emoji_id = NULL, icon_text = ?, created_at = ?
                    WHERE country_id = ?
                    """,
                    (text_icon, now, country_id),
                )
            else:
                await db.execute(
                    """
                    UPDATE catalog_countries
                    SET is_active = 1, icon_custom_emoji_id = NULL, icon_text = NULL, created_at = ?
                    WHERE country_id = ?
                    """,
                    (now, country_id),
                )
        else:
            async with db.execute(
                """
                INSERT INTO catalog_countries (name, icon_custom_emoji_id, icon_text, is_active, created_at)
                VALUES (?, ?, ?, 1, ?)
                RETURNING country_id
                """,
                (normalized, icon_id, text_icon, now),
            ) as cursor:
                row = await cursor.fetchone()
                country_id = int(row["country_id"])
        await db.commit()
        return country_id


async def remove_catalog_country(country_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE catalog_countries SET is_active = 0 WHERE country_id = ?",
            (country_id,),
        )
        await db.commit()
        return cursor.rowcount > 0


async def rename_catalog_country(
    country_id: int,
    new_name: str,
    icon_custom_emoji_id: str | None = None,
    icon_text: str | None = None,
    *,
    keep_icon: bool = True,
) -> bool:
    normalized = " ".join((new_name or "").strip().split())
    if len(normalized) < 2:
        raise ValueError("Название страны слишком короткое.")
    icon_id = (icon_custom_emoji_id or "").strip() or None
    text_icon = (icon_text or "").strip() or None
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT name FROM catalog_countries WHERE country_id = ? AND is_active = 1",
            (country_id,),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            await db.rollback()
            return False
        old_name = row["name"]
        try:
            async with db.execute(
                "SELECT country_id, is_active FROM catalog_countries WHERE name = ? AND country_id != ?",
                (normalized, country_id),
            ) as cursor:
                name_conflict = await cursor.fetchone()
            if name_conflict:
                conflict_country_id = int(name_conflict["country_id"])
                if int(name_conflict["is_active"] or 0):
                    raise ValueError("Такая страна уже есть в каталоге.")
                now = utcnow()
                if keep_icon:
                    await db.execute(
                        """
                        UPDATE catalog_countries
                        SET is_active = 1, created_at = ?
                        WHERE country_id = ?
                        """,
                        (now, conflict_country_id),
                    )
                elif icon_id:
                    await db.execute(
                        """
                        UPDATE catalog_countries
                        SET is_active = 1, icon_custom_emoji_id = ?, icon_text = NULL, created_at = ?
                        WHERE country_id = ?
                        """,
                        (icon_id, now, conflict_country_id),
                    )
                else:
                    await db.execute(
                        """
                        UPDATE catalog_countries
                        SET is_active = 1, icon_custom_emoji_id = NULL, icon_text = ?, created_at = ?
                        WHERE country_id = ?
                        """,
                        (text_icon, now, conflict_country_id),
                    )
                await db.execute(
                    "UPDATE OR IGNORE catalog_departments SET country_id = ? WHERE country_id = ?",
                    (conflict_country_id, country_id),
                )
                await db.execute(
                    "UPDATE catalog_countries SET is_active = 0 WHERE country_id = ?",
                    (country_id,),
                )
                await db.execute("UPDATE products SET country = ? WHERE country = ?", (normalized, old_name))
                await db.commit()
                return True

            if keep_icon:
                cursor = await db.execute(
                    "UPDATE catalog_countries SET name = ? WHERE country_id = ?",
                    (normalized, country_id),
                )
            else:
                cursor = await db.execute(
                    "UPDATE catalog_countries SET name = ?, icon_custom_emoji_id = ?, icon_text = ? WHERE country_id = ?",
                    (normalized, icon_id, text_icon, country_id),
                )
            await db.execute("UPDATE products SET country = ? WHERE country = ?", (normalized, old_name))
            await db.commit()
            return cursor.rowcount > 0
        except Exception:
            await db.rollback()
            raise


async def list_products(*, country: str | None = None, status: str = "available", limit: int = 8, offset: int = 0):
    if status == "available":
        query = "SELECT * FROM products WHERE status = 'available'"
        args: list[object] = []
    else:
        query = "SELECT * FROM products WHERE status = ?"
        args: list[object] = [status]
    if country:
        query += " AND country = ?"
        args.append(country)
    if status == "sold":
        query += " ORDER BY sold_at DESC, product_id DESC LIMIT ? OFFSET ?"
    else:
        query += " ORDER BY product_id DESC LIMIT ? OFFSET ?"
    args.extend([limit, offset])
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            return await cursor.fetchall()



async def list_available_products_for_countries(countries: list[str], *, limit: int = 0):
    """Возвращает доступные товары для заданных стран одним запросом."""
    normalized = [str(country) for country in countries if str(country)]
    if not normalized:
        return []
    placeholders = ", ".join("?" for _ in normalized)
    query = f"SELECT * FROM products WHERE status = 'available' AND country IN ({placeholders}) ORDER BY product_id DESC"
    params: list[object] = list(normalized)
    if limit > 0:
        query += " LIMIT ?"
        params.append(limit)
    async with get_db_conn() as db:
        async with db.execute(query, tuple(params)) as cursor:
            return await cursor.fetchall()
async def count_products(*, country: str | None = None, status: str = "available") -> int:
    if status == "available":
        query = "SELECT COUNT(*) AS total FROM products WHERE status = 'available'"
        args: list[object] = []
    else:
        query = "SELECT COUNT(*) AS total FROM products WHERE status = ?"
        args: list[object] = [status]
    if country:
        query += " AND country = ?"
        args.append(country)
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0


async def list_product_groups(*, country: str | None = None, status: str = "available", limit: int = 8, offset: int = 0):
    query = """
        SELECT
            MIN(product_id) AS sample_product_id,
            title,
            country,
            price,
            COUNT(*) AS stock_count,
            (
                SELECT description
                FROM products p2
                WHERE p2.status = p.status
                  AND p2.country = p.country
                  AND p2.title = p.title
                  AND p2.price = p.price
                ORDER BY p2.product_id DESC
                LIMIT 1
            ) AS description,
            (
                SELECT extra_code
                FROM products p3
                WHERE p3.status = p.status
                  AND p3.country = p.country
                  AND p3.title = p.title
                  AND p3.price = p.price
                ORDER BY p3.product_id DESC
                LIMIT 1
            ) AS extra_code,
            MAX(product_id) AS last_product_id
        FROM products p
        WHERE status = ?
    """
    args: list[object] = [status]
    if country:
        query += " AND country = ?"
        args.append(country)
    query += """
        GROUP BY country, title, price
        ORDER BY last_product_id DESC
        LIMIT ? OFFSET ?
    """
    args.extend([limit, offset])
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            return await cursor.fetchall()


async def count_product_groups(*, country: str | None = None, status: str = "available") -> int:
    query = """
        SELECT COUNT(*) AS total
        FROM (
            SELECT 1
            FROM products
            WHERE status = ?
    """
    args: list[object] = [status]
    if country:
        query += " AND country = ?"
        args.append(country)
    query += " GROUP BY country, title, price)"
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0


async def get_product_group(sample_product_id: int, *, status: str = "available"):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM products WHERE product_id = ?", (sample_product_id,)) as cursor:
            sample = await cursor.fetchone()
        if not sample:
            return None
        async with db.execute(
            """
            SELECT
                MIN(product_id) AS sample_product_id,
                title,
                country,
                price,
                COUNT(product_id) AS stock_count,
                (
                    SELECT description
                    FROM products p2
                    WHERE p2.status = ?
                      AND p2.country = ?
                      AND p2.title = ?
                      AND p2.price = ?
                    ORDER BY p2.product_id DESC
                    LIMIT 1
                ) AS description,
                (
                    SELECT extra_code
                    FROM products p3
                    WHERE p3.status = ?
                      AND p3.country = ?
                      AND p3.title = ?
                      AND p3.price = ?
                    ORDER BY p3.product_id DESC
                    LIMIT 1
                ) AS extra_code
            FROM products
            WHERE status = ?
              AND country = ?
              AND title = ?
              AND price = ?
            GROUP BY country, title, price
            """,
            (
                status, sample["country"], sample["title"], sample["price"],
                status, sample["country"], sample["title"], sample["price"],
                status, sample["country"], sample["title"], sample["price"],
            ),
        ) as cursor:
            return await cursor.fetchone()


async def list_product_departments(
    *,
    country: str | None = None,
    limit: int = 50,
    offset: int = 0,
    sort_mode: str | None = None,
    only_in_stock: bool = False,
):
    query = """
        SELECT
            MIN(product_id) AS sample_product_id,
            title,
            country,
            price,
            SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS stock_count,
            COUNT(*) AS total_count,
            (
                SELECT description
                FROM products p2
                WHERE p2.status != 'removed'
                  AND p2.country = p.country
                  AND p2.title = p.title
                  AND p2.price = p.price
                ORDER BY p2.product_id DESC
                LIMIT 1
            ) AS description,
            (
                SELECT extra_code
                FROM products p3
                WHERE p3.status != 'removed'
                  AND p3.country = p.country
                  AND p3.title = p.title
                  AND p3.price = p.price
                ORDER BY p3.product_id DESC
                LIMIT 1
            ) AS extra_code,
            MAX(product_id) AS last_product_id,
            MIN(created_at) AS group_created_at
        FROM products p
        WHERE status != 'removed'
          AND NOT EXISTS (
              SELECT 1 FROM removed_product_departments r
              WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
          )
    """
    args: list[object] = []
    if country:
        query += " AND country = ?"
        args.append(country)
    query += """
        GROUP BY country, title, price
        ORDER BY last_product_id DESC
    """
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            product_rows = [dict(row) for row in await cursor.fetchall()]
        dept_query = """
            SELECT
                -d.department_id AS sample_product_id,
                d.title,
                c.name AS country,
                d.price,
                0 AS stock_count,
                0 AS total_count,
                d.description,
                d.extra_code,
                0 AS last_product_id,
                d.created_at AS group_created_at
            FROM catalog_departments d
            JOIN catalog_countries c ON c.country_id = d.country_id
            WHERE d.is_active = 1
              AND c.is_active = 1
              AND NOT EXISTS (
                  SELECT 1 FROM removed_product_departments r
                  WHERE r.country = c.name AND r.title = d.title AND r.price = d.price
              )
        """
        dept_args: list[object] = []
        if country:
            dept_query += " AND c.name = ?"
            dept_args.append(country)
        async with db.execute(dept_query, tuple(dept_args)) as cursor:
            dept_rows = [dict(row) for row in await cursor.fetchall()]

    merged: dict[tuple[str, str, float], dict] = {}
    for row in dept_rows:
        merged[(row["country"], row["title"], float(row["price"]))] = row
    for row in product_rows:
        key = (row["country"], row["title"], float(row["price"]))
        base = merged.get(key, {})
        if base.get("description") and not row.get("description"):
            row["description"] = base["description"]
        if base.get("extra_code") and not row.get("extra_code"):
            row["extra_code"] = base["extra_code"]
        if base.get("group_created_at"):
            row["group_created_at"] = base["group_created_at"]
        merged[key] = row
    rows = list(merged.values())
    if only_in_stock:
        rows = [row for row in rows if int(row.get("stock_count") or 0) > 0]
    mode = str(sort_mode or "created_asc")
    created_key = lambda row: (str(row.get("group_created_at") or ""), int(row.get("sample_product_id") or 0))
    if mode == "created_desc":
        rows.sort(key=created_key, reverse=True)
    elif mode == "qty_asc":
        rows.sort(key=lambda row: (int(row.get("stock_count") or 0), *created_key(row)))
    elif mode == "qty_desc":
        rows.sort(key=lambda row: (-int(row.get("stock_count") or 0), *created_key(row)))
    else:
        rows.sort(key=created_key)
    return rows[offset:offset + limit]


async def count_product_departments(*, country: str | None = None) -> int:
    return len(await list_product_departments(country=country, limit=100000, offset=0))


async def get_product_department(sample_product_id: int):
    async with get_db_conn() as db:
        if sample_product_id < 0:
            department_id = abs(sample_product_id)
            async with db.execute(
                """
                SELECT d.*, c.name AS country
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = c.name AND r.title = d.title AND r.price = d.price
                  )
                """,
                (department_id,),
            ) as cursor:
                department = await cursor.fetchone()
            if not department:
                return None
            async with db.execute(
                """
                SELECT
                    MIN(product_id) AS sample_product_id,
                    SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS stock_count,
                    COUNT(*) AS total_count,
                    MAX(product_id) AS last_product_id
                FROM products
                WHERE status != 'removed'
                  AND country = ?
                  AND title = ?
                  AND price = ?
                """,
                (department["country"], department["title"], department["price"]),
            ) as cursor:
                counts = await cursor.fetchone()
            real_sample_id = int(counts["sample_product_id"] or 0) if counts else 0
            return {
                "sample_product_id": real_sample_id or -department_id,
                "title": department["title"],
                "country": department["country"],
                "price": department["price"],
                "stock_count": int(counts["stock_count"] or 0) if counts else 0,
                "total_count": int(counts["total_count"] or 0) if counts else 0,
                "description": department["description"] or "",
                "extra_code": department["extra_code"] or "",
                "last_product_id": int(counts["last_product_id"] or 0) if counts else 0,
            }
        async with db.execute(
            """
            SELECT *
            FROM products p
            WHERE p.product_id = ? AND p.status != 'removed'
              AND NOT EXISTS (
                  SELECT 1 FROM removed_product_departments r
                  WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
              )
            """,
            (sample_product_id,),
        ) as cursor:
            sample = await cursor.fetchone()
        if not sample:
            return None
        async with db.execute(
            """
            SELECT d.description, d.extra_code
            FROM catalog_departments d
            JOIN catalog_countries c ON c.country_id = d.country_id
            WHERE d.is_active = 1
              AND c.is_active = 1
              AND c.name = ?
              AND d.title = ?
              AND d.price = ?
            LIMIT 1
            """,
            (sample["country"], sample["title"], sample["price"]),
        ) as cursor:
            catalog_department = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                MIN(product_id) AS sample_product_id,
                title,
                country,
                price,
                SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS stock_count,
                COUNT(*) AS total_count,
                (
                    SELECT description
                    FROM products p2
                    WHERE p2.status != 'removed'
                      AND p2.country = ?
                      AND p2.title = ?
                      AND p2.price = ?
                    ORDER BY p2.product_id DESC
                    LIMIT 1
                ) AS description,
                (
                    SELECT extra_code
                    FROM products p3
                    WHERE p3.status != 'removed'
                      AND p3.country = ?
                      AND p3.title = ?
                      AND p3.price = ?
                    ORDER BY p3.product_id DESC
                    LIMIT 1
                ) AS extra_code
            FROM products
            WHERE status != 'removed'
              AND country = ?
              AND title = ?
              AND price = ?
              AND NOT EXISTS (
                  SELECT 1 FROM removed_product_departments r
                  WHERE r.country = products.country AND r.title = products.title AND r.price = products.price
              )
            GROUP BY country, title, price
            """,
            (
                sample["country"], sample["title"], sample["price"],
                sample["country"], sample["title"], sample["price"],
                sample["country"], sample["title"], sample["price"],
            ),
        ) as cursor:
            row = await cursor.fetchone()
        if not row:
            return None
        result = dict(row)
        if catalog_department:
            result["description"] = catalog_department["description"] or result.get("description") or ""
            result["extra_code"] = catalog_department["extra_code"] or result.get("extra_code") or ""
        return result


async def list_available_products_in_department(sample_product_id: int, limit: int = 20):
    async with get_db_conn() as db:
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products p
                WHERE p.product_id = ? AND p.status != 'removed'
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
                  )
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            return []
        async with db.execute(
            """
            SELECT *
            FROM products
            WHERE status = 'available'
              AND country = ?
              AND title = ?
              AND price = ?
            ORDER BY product_id ASC
            LIMIT ?
            """,
            (sample["country"], sample["title"], sample["price"], limit),
        ) as cursor:
            return await cursor.fetchall()


async def count_available_products_in_department(sample_product_id: int, *, exclude_cart_user_id: int | None = None) -> int:
    async with get_db_conn() as db:
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products p
                WHERE p.product_id = ? AND p.status != 'removed'
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
                  )
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            return 0
        query = """
            SELECT COUNT(*) AS total
            FROM products p
            WHERE p.status = 'available'
              AND p.country = ?
              AND p.title = ?
              AND p.price = ?
        """
        args: list[object] = [sample["country"], sample["title"], sample["price"]]
        if exclude_cart_user_id is not None:
            query += """
              AND NOT EXISTS (
                  SELECT 1 FROM cart_items c
                  WHERE c.user_id = ? AND c.product_id = p.product_id
              )
            """
            args.append(exclude_cart_user_id)
        async with db.execute(query, tuple(args)) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0


async def list_products_in_department(sample_product_id: int, *, limit: int = 20, offset: int = 0):
    async with get_db_conn() as db:
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products p
                WHERE p.product_id = ? AND p.status != 'removed'
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
                  )
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            return []
        async with db.execute(
            """
            SELECT *
            FROM products
            WHERE status != 'removed'
              AND country = ?
              AND title = ?
              AND price = ?
            ORDER BY
              CASE status
                WHEN 'available' THEN 0
                WHEN 'dead' THEN 1
                WHEN 'sold' THEN 2
                ELSE 3
              END,
              product_id DESC
            LIMIT ? OFFSET ?
            """,
            (sample["country"], sample["title"], sample["price"], limit, offset),
        ) as cursor:
            return await cursor.fetchall()


async def count_products_in_department(sample_product_id: int) -> int:
    async with get_db_conn() as db:
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products p
                WHERE p.product_id = ? AND p.status != 'removed'
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
                  )
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            return 0
        async with db.execute(
            """
            SELECT COUNT(*) AS total
            FROM products
            WHERE status != 'removed'
              AND country = ?
              AND title = ?
              AND price = ?
            """,
            (sample["country"], sample["title"], sample["price"]),
        ) as cursor:
            row = await cursor.fetchone()
        return int(row["total"]) if row else 0


async def add_product_group_to_cart(user_id: int, sample_product_id: int) -> tuple[bool, str, int | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = c.name AND r.title = d.title AND r.price = d.price
                  )
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products p
                WHERE p.product_id = ?
                  AND NOT EXISTS (
                      SELECT 1 FROM removed_product_departments r
                      WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
                  )
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            await db.rollback()
            return False, "product_not_found", None
        async with db.execute(
            """
            SELECT p.product_id
            FROM products p
            WHERE p.status = 'available'
              AND p.country = ?
              AND p.title = ?
              AND p.price = ?
              AND NOT EXISTS (
                  SELECT 1 FROM cart_items c
                  WHERE c.user_id = ? AND c.product_id = p.product_id
              )
            ORDER BY p.product_id ASC
            LIMIT 1
            """,
            (sample["country"], sample["title"], sample["price"], user_id),
        ) as cursor:
            product = await cursor.fetchone()
        if not product:
            async with db.execute(
                """
                SELECT COUNT(*) AS total
                FROM products
                WHERE status = 'available' AND country = ? AND title = ? AND price = ?
                """,
                (sample["country"], sample["title"], sample["price"]),
            ) as cursor:
                row = await cursor.fetchone()
            await db.rollback()
            return False, "already_in_cart" if row and int(row["total"]) > 0 else "not_available", None
        product_id = int(product["product_id"])
        await db.execute(
            "INSERT INTO cart_items (user_id, product_id, added_at) VALUES (?, ?, ?)",
            (user_id, product_id, utcnow()),
        )
        await db.commit()
        return True, "ok", product_id


async def list_user_purchases(user_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*, pr.title, pr.country, pr.phone, pr.username, pr.first_name,
                   pr.extra_code, pr.twofa_password, pr.session_path
            FROM purchases p
            JOIN products pr ON pr.product_id = p.product_id
            WHERE p.user_id = ?
            ORDER BY p.purchase_id DESC
            """,
            (user_id,),
        ) as cursor:
            return await cursor.fetchall()


async def list_user_purchase_groups(user_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            WITH grouped_purchases AS (
                SELECT
                    p.*,
                    COALESCE(NULLIF(p.batch_id, ''), CAST(p.purchase_id AS TEXT)) AS group_id
                FROM purchases p
                WHERE p.user_id = ?
            )
            SELECT
                gp.group_id,
                COUNT(*) AS items_count,
                COALESCE(SUM(gp.price), 0) AS total_price,
                MIN(gp.created_at) AS created_at,
                MAX(gp.purchase_id) AS last_purchase_id,
                (
                    SELECT pr.title
                    FROM grouped_purchases gp2
                    JOIN products pr ON pr.product_id = gp2.product_id
                    WHERE gp2.group_id = gp.group_id
                    ORDER BY gp2.purchase_id ASC
                    LIMIT 1
                ) AS first_title,
                (
                    SELECT pr.phone
                    FROM grouped_purchases gp2
                    JOIN products pr ON pr.product_id = gp2.product_id
                    WHERE gp2.group_id = gp.group_id
                    ORDER BY gp2.purchase_id ASC
                    LIMIT 1
                ) AS first_phone
            FROM grouped_purchases gp
            GROUP BY gp.group_id
            ORDER BY last_purchase_id DESC
            """,
            (user_id,),
        ) as cursor:
            return await cursor.fetchall()


async def list_user_batch_purchases(user_id: int, batch_id: str):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*, pr.title, pr.country, pr.phone, pr.username, pr.first_name,
                   pr.extra_code, pr.twofa_password, pr.session_path, pr.status, pr.sold_to
            FROM purchases p
            JOIN products pr ON pr.product_id = p.product_id
            WHERE p.user_id = ?
              AND COALESCE(NULLIF(p.batch_id, ''), CAST(p.purchase_id AS TEXT)) = ?
            ORDER BY p.purchase_id ASC
            """,
            (user_id, batch_id),
        ) as cursor:
            return await cursor.fetchall()


async def count_user_purchases(user_id: int) -> int:
    async with get_db_conn() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM purchases WHERE user_id = ?", (user_id,)) as cursor:
            row = await cursor.fetchone()
            return int(row["total"]) if row else 0



async def count_user_all_purchases(user_id: int) -> dict[str, int]:
    async with get_db_conn() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM purchases WHERE user_id = ?", (int(user_id),)) as cursor:
            shop = int((await cursor.fetchone())["total"] or 0)
        async with db.execute("SELECT COUNT(*) AS total FROM workout_purchases WHERE user_id = ?", (int(user_id),)) as cursor:
            workout = int((await cursor.fetchone())["total"] or 0)
        async with db.execute("SELECT COUNT(*) AS total FROM market_purchases WHERE user_id = ?", (int(user_id),)) as cursor:
            market = int((await cursor.fetchone())["total"] or 0)
    return {"shop": shop, "workout": workout, "market": market, "total": shop + workout + market}


async def get_user_resell_payout_stats(user_id: int) -> dict[str, float | int]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT COUNT(*) AS batches,
                   COALESCE(SUM(account_count), 0) AS accounts,
                   COALESCE(SUM(hold_amount), 0) AS hold_amount,
                   COALESCE(SUM(paid_amount), 0) AS paid_amount,
                   MAX(created_at) AS last_at
            FROM resell_payout_history
            WHERE seller_id = ?
            """,
            (int(user_id),),
        ) as cursor:
            row = await cursor.fetchone()
    return {
        "batches": int(row["batches"] or 0) if row else 0,
        "accounts": int(row["accounts"] or 0) if row else 0,
        "hold_amount": float(row["hold_amount"] or 0.0) if row else 0.0,
        "paid_amount": float(row["paid_amount"] or 0.0) if row else 0.0,
        "last_at": str(row["last_at"] or "") if row else "",
    }


async def list_user_balance_events(user_id: int, *, kinds: set[str] | None = None, limit: int = 10, offset: int = 0) -> list:
    clauses = ["user_id = ?"]
    params: list[object] = [int(user_id)]
    if kinds:
        placeholders = ",".join("?" for _ in kinds)
        clauses.append(f"kind IN ({placeholders})")
        params.extend(sorted(kinds))
    params.extend([max(1, int(limit)), max(0, int(offset))])
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT event_id, amount, kind, note, actor_id, created_at
            FROM balance_events
            WHERE {' AND '.join(clauses)}
            ORDER BY event_id DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        ) as cursor:
            return await cursor.fetchall()


async def count_user_balance_events(user_id: int, *, kinds: set[str] | None = None) -> int:
    clauses = ["user_id = ?"]
    params: list[object] = [int(user_id)]
    if kinds:
        placeholders = ",".join("?" for _ in kinds)
        clauses.append(f"kind IN ({placeholders})")
        params.extend(sorted(kinds))
    async with get_db_conn() as db:
        async with db.execute(
            f"SELECT COUNT(*) AS total FROM balance_events WHERE {' AND '.join(clauses)}",
            tuple(params),
        ) as cursor:
            row = await cursor.fetchone()
            return int(row["total"] or 0) if row else 0

async def add_product_to_cart(user_id: int, product_id: int) -> tuple[bool, str]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT status
            FROM products p
            WHERE p.product_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM removed_product_departments r
                  WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
              )
            """,
            (product_id,),
        ) as cursor:
            product = await cursor.fetchone()
        if not product:
            return False, "product_not_found"
        if product["status"] != "available":
            return False, "not_available"
        try:
            await db.execute(
                "INSERT INTO cart_items (user_id, product_id, added_at) VALUES (?, ?, ?)",
                (user_id, product_id, utcnow()),
            )
            await db.commit()
            return True, "ok"
        except aiosqlite.IntegrityError:
            await db.rollback()
            return False, "already_in_cart"


async def remove_product_from_cart(user_id: int, product_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "DELETE FROM cart_items WHERE user_id = ? AND product_id = ?",
            (user_id, product_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def clear_cart(user_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
        await db.commit()


async def list_cart_items(user_id: int) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT c.cart_item_id, c.added_at, p.*
            FROM cart_items c
            JOIN products p ON p.product_id = c.product_id
            WHERE c.user_id = ?
            ORDER BY c.cart_item_id DESC
            """,
            (user_id,),
        ) as cursor:
            return await cursor.fetchall()


async def list_recent_products(status: str | None = None, limit: int = 20):
    query = "SELECT * FROM products"
    args: list[object] = []
    if status:
        query += " WHERE status = ?"
        args.append(status)
    query += " ORDER BY product_id DESC LIMIT ?"
    args.append(limit)
    async with get_db_conn() as db:
        async with db.execute(query, tuple(args)) as cursor:
            return await cursor.fetchall()


async def remove_product(product_id: int) -> bool:
    """Снять товар с продажи (только если в статусе available)."""
    async with get_db_conn() as db:
        async with db.execute("SELECT status FROM products WHERE product_id = ?", (product_id,)) as cursor:
            row = await cursor.fetchone()
        if not row or row["status"] != "available":
            return False
        await db.execute("UPDATE products SET status = 'removed' WHERE product_id = ?", (product_id,))
        await db.commit()
        return True


async def remove_available_products_in_department(sample_product_id: int) -> dict[str, int]:
    """Remove only available products from a department without touching session files."""
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                """
                SELECT country, title, price
                FROM products
                WHERE product_id = ? AND status != 'removed'
                """,
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            await db.rollback()
            return {"removed": 0, "cart_removed": 0}

        async with db.execute(
            """
            SELECT product_id
            FROM products
            WHERE status = 'available' AND country = ? AND title = ? AND price = ?
            """,
            (sample["country"], sample["title"], sample["price"]),
        ) as cursor:
            product_ids = [int(row["product_id"]) for row in await cursor.fetchall()]
        if not product_ids:
            await db.commit()
            return {"removed": 0, "cart_removed": 0}

        placeholders = ", ".join("?" for _ in product_ids)
        cursor = await db.execute(
            f"DELETE FROM cart_items WHERE product_id IN ({placeholders})",
            tuple(product_ids),
        )
        cart_removed = int(cursor.rowcount or 0)
        cursor = await db.execute(
            f"UPDATE products SET status = 'removed' WHERE product_id IN ({placeholders}) AND status = 'available'",
            tuple(product_ids),
        )
        removed = int(cursor.rowcount or 0)
        await db.commit()
        return {"removed": removed, "cart_removed": cart_removed}


async def force_remove_product(product_id: int) -> bool:
    """Принудительно удалить товар в любом статусе (для снятия застрявших товаров)."""
    async with get_db_conn() as db:
        async with db.execute("SELECT product_id FROM products WHERE product_id = ?", (product_id,)) as cursor:
            row = await cursor.fetchone()
        if not row:
            return False
        await db.execute("UPDATE products SET status = 'removed' WHERE product_id = ?", (product_id,))
        await db.commit()
        logger.info(f"Товар {product_id} принудительно удален")
        return True


async def return_product_to_catalog(product_id: int) -> bool:
    """Вернуть товар в каталог из статуса waiting_code/verifying (при таймауте покупки)."""
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT status, sold_to, sold_price, price FROM products WHERE product_id = ?",
            (product_id,)
        ) as cursor:
            row = await cursor.fetchone()
        if not row or row["status"] not in ("waiting_code", "verifying"):
            await db.rollback()
            return False

        buyer_id = row["sold_to"]
        refund_amount = float(
            row["sold_price"]
            if row["sold_price"] is not None
            else (row["price"] or 0)
        )
        if buyer_id and refund_amount > 0:
            await db.execute(
                "UPDATE users SET balance = balance + ?, last_seen_at = ? WHERE user_id = ?",
                (refund_amount, utcnow(), buyer_id),
            )
            await db.execute(
                "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'refund', ?, NULL, ?)",
                (buyer_id, refund_amount, f"Возврат за товар #{product_id} (таймаут входа)", utcnow()),
            )

        # Возвращаем товар в available и очищаем информацию о покупателе
        await db.execute(
            """UPDATE products 
               SET status = 'available', sold_to = NULL, sold_at = NULL, sold_price = NULL, purchase_started_at = NULL
               WHERE product_id = ?""",
            (product_id,)
        )
        await db.commit()
        logger.info(f"Товар {product_id} возвращен в каталог (таймаут покупки)")
        return True


async def process_crypto_topup(invoice_id: str, user_id: int, amount: float) -> tuple[bool, float]:
    """Atomically process a CryptoPay invoice once and return (processed, balance)."""
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE")
            now = utcnow()
            amount = normalize_money(amount)
            await db.execute(
                "INSERT INTO crypto_payments (invoice_id, user_id, amount, processed_at) VALUES (?, ?, ?, ?)",
                (str(invoice_id), user_id, amount, now),
            )
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
                row = await cursor.fetchone()
            current = float(row["balance"]) if row else 0.0
            new_balance = normalize_money(current + amount)
            if row:
                await db.execute(
                    "UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?",
                    (new_balance, now, user_id),
                )
            else:
                await db.execute(
                    "INSERT INTO users (user_id, username, first_name, balance, joined_at, last_seen_at) VALUES (?, '', '', ?, ?, ?)",
                    (user_id, new_balance, now, now),
                )
            await db.execute(
                "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'topup', ?, NULL, ?)",
                (user_id, amount, f"CryptoPay Invoice #{invoice_id}", now),
            )
            await db.execute(
                """
                UPDATE crypto_invoices
                SET status = 'paid',
                    paid_at = COALESCE(paid_at, ?),
                    processed_at = ?
                WHERE invoice_id = ?
                """,
                (now, now, str(invoice_id)),
            )
            await db.commit()
            return True, new_balance
        except aiosqlite.IntegrityError:
            await db.rollback()
            balance = await get_balance(user_id)
            return False, balance


async def record_crypto_invoice(
    *,
    invoice_id: str,
    user_id: int,
    amount: float,
    fiat: str,
    pay_url: str | None = None,
    credit_amount: float | None = None,
) -> None:
    async with get_db_conn() as db:
        payment_amount = normalize_money(amount)
        balance_amount = normalize_money(payment_amount if credit_amount is None else credit_amount)
        await db.execute(
            """
            INSERT INTO crypto_invoices (
                invoice_id, user_id, amount, credit_amount, fiat, pay_url, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'created', ?)
            """,
            (str(invoice_id), user_id, payment_amount, balance_amount, (fiat or "").upper(), pay_url or "", utcnow()),
        )
        await db.commit()


async def set_crypto_invoice_message(invoice_id: str, chat_id: int, message_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE crypto_invoices SET message_chat_id = ?, message_id = ? WHERE invoice_id = ?",
            (int(chat_id), int(message_id), str(invoice_id)),
        )
        await db.commit()

async def get_crypto_invoice(invoice_id: str):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM crypto_invoices WHERE invoice_id = ?", (str(invoice_id),)) as cursor:
            return await cursor.fetchone()


async def list_pending_crypto_invoices(limit: int = 25):
    safe_limit = max(1, min(int(limit), 100))
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT * FROM crypto_invoices
            WHERE status IN ('created', 'active')
            ORDER BY created_at ASC
            LIMIT ?
            """,
            (safe_limit,),
        ) as cursor:
            return await cursor.fetchall()


async def mark_crypto_invoice_status(invoice_id: str, status: str, paid_at: str | None = None) -> None:
    async with get_db_conn() as db:
        if paid_at:
            await db.execute(
                "UPDATE crypto_invoices SET status = ?, paid_at = COALESCE(paid_at, ?) WHERE invoice_id = ?",
                (status, paid_at, str(invoice_id)),
            )
        else:
            await db.execute(
                "UPDATE crypto_invoices SET status = ? WHERE invoice_id = ?",
                (status, str(invoice_id)),
            )
        await db.commit()



async def process_xrocket_topup(invoice_id: str, user_id: int, amount: float) -> tuple[bool, float]:
    """Atomically credit a verified xRocket invoice exactly once."""
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE")
            now = utcnow()
            amount = normalize_money(amount)
            await db.execute("INSERT INTO xrocket_payments (invoice_id, user_id, amount, processed_at) VALUES (?, ?, ?, ?)", (str(invoice_id), user_id, amount, now))
            async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
                row = await cursor.fetchone()
            current = float(row["balance"]) if row else 0.0
            new_balance = normalize_money(current + amount)
            if row:
                await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, user_id))
            else:
                await db.execute("INSERT INTO users (user_id, username, first_name, balance, joined_at, last_seen_at) VALUES (?, '', '', ?, ?, ?)", (user_id, new_balance, now, now))
            await db.execute("INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'topup', ?, NULL, ?)", (user_id, amount, f"xRocket Invoice #{invoice_id}", now))
            await db.execute("UPDATE xrocket_invoices SET status = 'paid', paid_at = COALESCE(paid_at, ?), processed_at = ? WHERE invoice_id = ?", (now, now, str(invoice_id)))
            await db.commit()
            return True, new_balance
        except aiosqlite.IntegrityError:
            await db.rollback()
            return False, await get_balance(user_id)


async def record_xrocket_invoice(*, invoice_id: str, client_invoice_id: str, user_id: int, amount: float, asset: str, pay_url: str | None = None, credit_amount: float | None = None) -> None:
    async with get_db_conn() as db:
        payment_amount = normalize_money(amount)
        balance_amount = normalize_money(payment_amount if credit_amount is None else credit_amount)
        await db.execute("""INSERT INTO xrocket_invoices (invoice_id, client_invoice_id, user_id, amount, credit_amount, asset, pay_url, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'created', ?)""", (str(invoice_id), str(client_invoice_id), user_id, payment_amount, balance_amount, (asset or "").upper(), pay_url or "", utcnow()))
        await db.commit()


async def set_xrocket_invoice_message(invoice_id: str, chat_id: int, message_id: int) -> None:
    async with get_db_conn() as db:
        await db.execute("UPDATE xrocket_invoices SET message_chat_id = ?, message_id = ? WHERE invoice_id = ?", (int(chat_id), int(message_id), str(invoice_id)))
        await db.commit()


async def list_pending_xrocket_invoices(limit: int = 25):
    safe_limit = max(1, min(int(limit), 100))
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM xrocket_invoices WHERE status IN ('created', 'active', 'pending', 'new', 'partially_paid') ORDER BY CASE WHEN client_invoice_id LIKE 'payapi-%' THEN 0 ELSE 1 END, created_at ASC LIMIT ?", (safe_limit,)) as cursor:
            return await cursor.fetchall()


async def mark_xrocket_invoice_status(invoice_id: str, status: str, paid_at: str | None = None) -> None:
    async with get_db_conn() as db:
        if paid_at:
            await db.execute("UPDATE xrocket_invoices SET status = ?, paid_at = COALESCE(paid_at, ?) WHERE invoice_id = ?", (status, paid_at, str(invoice_id)))
        else:
            await db.execute("UPDATE xrocket_invoices SET status = ? WHERE invoice_id = ?", (status, str(invoice_id)))
        await db.commit()

async def record_heleket_invoice(invoice_id, order_id, user_id, amount, currency, pay_url, credit_amount: float | None = None):
    payment_amount = normalize_money(amount)
    balance_amount = normalize_money(payment_amount if credit_amount is None else credit_amount)
    async with get_db_conn() as db:
        await db.execute(
            """
            INSERT INTO heleket_invoices (
                invoice_id, order_id, user_id, amount, credit_amount, currency, pay_url, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'check', ?)
            """,
            (str(invoice_id), str(order_id), int(user_id), payment_amount, balance_amount, str(currency or "USD").upper(), pay_url or "", utcnow()),
        )
        await db.commit()

async def list_pending_heleket_invoices():
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM heleket_invoices WHERE status IN ('check','process','confirm_check','wrong_amount_waiting') ORDER BY created_at LIMIT 25") as c: return await c.fetchall()

async def set_heleket_message(invoice_id, chat_id, message_id):
    async with get_db_conn() as db:
        await db.execute("UPDATE heleket_invoices SET message_chat_id=?, message_id=? WHERE invoice_id=?", (chat_id,message_id,invoice_id)); await db.commit()

async def mark_heleket_invoice_status(invoice_id: str, status: str) -> None:
    async with get_db_conn() as db:
        await db.execute("UPDATE heleket_invoices SET status=? WHERE invoice_id=?", (str(status), str(invoice_id)))
        await db.commit()

async def process_heleket_topup(invoice_id, user_id, amount):
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE"); now=utcnow(); amount=normalize_money(amount)
            await db.execute("INSERT INTO heleket_payments VALUES (?, ?, ?, ?)", (invoice_id,user_id,amount,now))
            async with db.execute("SELECT balance FROM users WHERE user_id=?",(user_id,)) as c: row=await c.fetchone()
            balance=normalize_money((float(row['balance']) if row else 0)+amount)
            if row: await db.execute("UPDATE users SET balance=?, last_seen_at=? WHERE user_id=?",(balance,now,user_id))
            else: await db.execute("INSERT INTO users (user_id,username,first_name,balance,joined_at,last_seen_at) VALUES (?, '', '', ?, ?, ?)",(user_id,balance,now,now))
            await db.execute("UPDATE heleket_invoices SET status='paid' WHERE invoice_id=?",(invoice_id,)); await db.commit(); return True,balance
        except aiosqlite.IntegrityError: await db.rollback(); return False,await get_balance(user_id)
async def create_topup_request(
    *,
    user_id: int,
    username: str | None,
    first_name: str | None,
    method: str,
    amount: float,
    currency: str,
    credit_amount: float,
    receipt_type: str,
    receipt_file_id: str,
) -> int:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            INSERT INTO topup_requests (
                user_id, username, first_name, method, amount, currency,
                credit_amount, receipt_type, receipt_file_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                user_id,
                username or "",
                first_name or "",
                method,
                amount,
                currency,
                credit_amount,
                receipt_type,
                receipt_file_id,
                utcnow(),
            ),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def get_topup_request(request_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM topup_requests WHERE request_id = ?", (request_id,)) as cursor:
            return await cursor.fetchone()


async def approve_topup_request(request_id: int, reviewer_id: int) -> tuple[bool, str, float | None, int | None, str | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT * FROM topup_requests WHERE request_id = ?", (request_id,)) as cursor:
            request = await cursor.fetchone()
        if not request:
            await db.rollback()
            return False, "not_found", None, None, None
        if request["status"] != "pending":
            await db.rollback()
            return False, request["status"], float(request["credit_amount"] or request["amount"]), int(request["user_id"]), request["currency"]

        user_id = int(request["user_id"])
        amount = float(request["credit_amount"] or request["amount"])
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user = await cursor.fetchone()
        if user:
            await db.execute(
                "UPDATE users SET balance = balance + ?, last_seen_at = ? WHERE user_id = ?",
                (amount, utcnow(), user_id),
            )
        else:
            await db.execute(
                "INSERT INTO users (user_id, username, first_name, balance, joined_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?)",
                (user_id, request["username"] or "", request["first_name"] or "", amount, utcnow(), utcnow()),
            )
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'manual_topup', ?, ?, ?)",
            (user_id, amount, f"Ручное пополнение по заявке #{request_id}", reviewer_id, utcnow()),
        )
        await db.execute(
            "UPDATE topup_requests SET status = 'approved', reviewed_by = ?, reviewed_at = ? WHERE request_id = ?",
            (reviewer_id, utcnow(), request_id),
        )
        await db.commit()
        return True, "approved", amount, user_id, request["currency"]


async def reject_topup_request(request_id: int, reviewer_id: int) -> tuple[bool, str, float | None, int | None, str | None]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT * FROM topup_requests WHERE request_id = ?", (request_id,)) as cursor:
            request = await cursor.fetchone()
        if not request:
            await db.rollback()
            return False, "not_found", None, None, None
        if request["status"] != "pending":
            await db.rollback()
            return False, request["status"], float(request["credit_amount"] or request["amount"]), int(request["user_id"]), request["currency"]
        await db.execute(
            "UPDATE topup_requests SET status = 'rejected', reviewed_by = ?, reviewed_at = ? WHERE request_id = ?",
            (reviewer_id, utcnow(), request_id),
        )
        await db.commit()
        return True, "rejected", float(request["credit_amount"] or request["amount"]), int(request["user_id"]), request["currency"]


async def add_topup_reviewer(user_id: int, added_by: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            INSERT INTO topup_reviewers (user_id, added_by, added_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO NOTHING
            """,
            (user_id, added_by, utcnow()),
        )
        await db.commit()
        return cursor.rowcount > 0


async def remove_topup_reviewer(user_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute("DELETE FROM topup_reviewers WHERE user_id = ?", (user_id,))
        await db.commit()
        return cursor.rowcount > 0


async def is_topup_reviewer(user_id: int) -> bool:
    async with get_db_conn() as db:
        async with db.execute("SELECT 1 FROM topup_reviewers WHERE user_id = ?", (user_id,)) as cursor:
            return await cursor.fetchone() is not None


async def list_topup_reviewers():
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT r.user_id, r.added_by, r.added_at, u.username, u.first_name
            FROM topup_reviewers r
            LEFT JOIN users u ON u.user_id = r.user_id
            ORDER BY r.added_at DESC
            """
        ) as cursor:
            return await cursor.fetchall()


async def check_purchase_timeouts(timeout_seconds: int = 900) -> list[int]:
    """Проверяет товары с истекшим таймаутом покупки (по умолчанию 15 минут).
    Возвращает список product_id которые были возвращены в каталог."""
    from datetime import datetime, timedelta
    
    async with get_db_conn() as db:
        # Находим товары с истекшим таймаутом
        cutoff_time = (datetime.utcnow() - timedelta(seconds=timeout_seconds)).isoformat(timespec="seconds")
        async with db.execute(
            """SELECT product_id FROM products
               WHERE status IN ('waiting_code', 'verifying')
               AND purchase_started_at IS NOT NULL
               AND purchase_started_at < ?""",
            (cutoff_time,)
        ) as cursor:
            expired = await cursor.fetchall()
        
        returned_products = []
        for row in expired:
            product_id = row["product_id"]
            if await return_product_to_catalog(product_id):
                returned_products.append(product_id)
        
        return returned_products


async def update_product_status(product_id: int, status: str) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE products SET status = ? WHERE product_id = ?",
            (status, product_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def update_code_fetched_at(product_id: int) -> bool:
    """Обновляет время получения кода товара."""
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE products SET code_fetched_at = ? WHERE product_id = ?",
            (utcnow(), product_id),
        )
        await db.commit()
        return cursor.rowcount > 0

async def mark_purchase_code_fetched(user_id: int, product_id: int) -> bool:
    """Mark a code delivered to the owner of this exact purchase."""
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE purchases
            SET code_fetched_at = ?
            WHERE user_id = ? AND product_id = ?
            """,
            (utcnow(), user_id, product_id),
        )
        await db.commit()
        return cursor.rowcount > 0

async def get_user_purchase_for_product(user_id: int, product_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*, pr.title, pr.country, pr.phone, pr.username, pr.first_name,
                   pr.extra_code, pr.twofa_password, pr.session_path, pr.status, pr.sold_to
            FROM purchases p
            JOIN products pr ON pr.product_id = p.product_id
            WHERE p.user_id = ? AND p.product_id = ?
            ORDER BY p.purchase_id DESC
            LIMIT 1
            """,
            (user_id, product_id),
        ) as cursor:
            return await cursor.fetchone()


async def mark_purchase_session_downloaded(user_id: int, product_id: int, kind: str) -> bool:
    column = "tdata_downloaded_at" if kind == "tdata" else "session_downloaded_at"
    async with get_db_conn() as db:
        cursor = await db.execute(
            f"""
            UPDATE purchases
            SET {column} = ?
            WHERE user_id = ? AND product_id = ?
            """,
            (utcnow(), user_id, product_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def mark_purchases_session_downloaded(user_id: int, product_ids: list[int], kind: str) -> int:
    ids = [int(product_id) for product_id in product_ids if product_id]
    if not ids:
        return 0
    column = "tdata_downloaded_at" if kind == "tdata" else "session_downloaded_at"
    placeholders = ",".join("?" for _ in ids)
    async with get_db_conn() as db:
        cursor = await db.execute(
            f"""
            UPDATE purchases
            SET {column} = ?
            WHERE user_id = ? AND product_id IN ({placeholders})
            """,
            (utcnow(), user_id, *ids),
        )
        await db.commit()
        return cursor.rowcount


async def mark_purchase_shop_session_terminated(user_id: int, product_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE purchases
            SET shop_session_terminated_at = ?
            WHERE user_id = ? AND product_id = ?
            """,
            (utcnow(), user_id, product_id),
        )
        await db.commit()
        return cursor.rowcount > 0

async def claim_product_for_admin(admin_id: int, product_id: int) -> bool:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT status FROM products WHERE product_id = ?", (product_id,)) as cursor:
            row = await cursor.fetchone()
        if not row or row["status"] not in {"available", "waiting_code"}:
            await db.rollback()
            return False
        await db.execute(
            "UPDATE products SET status = 'sold', sold_to = ?, sold_at = ?, sold_price = 0 WHERE product_id = ?",
            (admin_id, utcnow(), product_id),
        )
        await db.commit()
        return True


async def get_product_session_path(product_id: int) -> str | None:
    async with get_db_conn() as db:
        async with db.execute("SELECT session_path FROM products WHERE product_id = ?", (product_id,)) as cursor:
            row = await cursor.fetchone()
            return row["session_path"] if row else None


async def list_sold_products_for_manual_cleanup() -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT product_id, title, phone, username, first_name, session_path, sold_at
            FROM products
            WHERE status = 'sold'
              AND session_path IS NOT NULL
              AND TRIM(session_path) != ''
            ORDER BY product_id ASC
            """
        ) as cursor:
            return await cursor.fetchall()


async def list_product_session_references() -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT product_id, status, session_path
            FROM products
            WHERE session_path IS NOT NULL
              AND TRIM(session_path) != ''
              AND session_path != 'pending'
            """
        ) as cursor:
            return await cursor.fetchall()


async def delete_sold_product_with_history(
    product_id: int,
    expected_session_path: str,
    *,
    allow_session_cleared: bool = False,
) -> str:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute(
                "SELECT status, session_path FROM products WHERE product_id = ?",
                (product_id,),
            ) as cursor:
                row = await cursor.fetchone()

            if not row:
                await db.rollback()
                return "not_found"
            if row["status"] != "sold":
                await db.rollback()
                return "status_changed"
            current_session_path = (row["session_path"] or "").strip()
            expected_session_path = (expected_session_path or "").strip()
            session_matches = current_session_path == expected_session_path
            if allow_session_cleared and expected_session_path and not current_session_path:
                session_matches = True
            if not session_matches:
                await db.rollback()
                return "path_changed"

            await db.execute("DELETE FROM cart_items WHERE product_id = ?", (product_id,))
            await db.execute("DELETE FROM purchases WHERE product_id = ?", (product_id,))
            cursor = await db.execute(
                "DELETE FROM products WHERE product_id = ? AND status = 'sold'",
                (product_id,),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                return "status_changed"

            await db.commit()
            logger.info("Проданный товар %s полностью удален ручной очисткой", product_id)
            return "deleted"
        except Exception:
            await db.rollback()
            raise


async def list_product_session_paths() -> list[str]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT session_path
            FROM products
            WHERE session_path IS NOT NULL
              AND TRIM(session_path) != ''
              AND session_path != 'pending'
            """
        ) as cursor:
            rows = await cursor.fetchall()
            return [row["session_path"] for row in rows]


PROMO_CODE_PATTERN = re.compile(r"^[A-Z0-9_-]{3,32}$")


def normalize_promo_code(code: str) -> str:
    return (code or "").strip().upper()


def calculate_promo_pricing(prices: list[float], discount_percent: float = 0.0) -> dict[str, object]:
    clean_prices = [normalize_money(max(0.0, float(price))) for price in prices]
    percent = max(0.0, min(float(discount_percent or 0.0), 100.0))
    charged_prices = [
        normalize_money(price * (100.0 - percent) / 100.0)
        for price in clean_prices
    ]
    subtotal = normalize_money(sum(clean_prices))
    total = normalize_money(sum(charged_prices))
    return {
        "subtotal": subtotal,
        "total": total,
        "discount_amount": normalize_money(subtotal - total),
        "discount_percent": percent,
        "charged_prices": charged_prices,
    }


async def create_promo_code(
    code: str,
    discount_percent: float,
    activation_limit: int,
    created_by: int,
):
    normalized_code = normalize_promo_code(code)
    discount_percent = normalize_money(discount_percent)
    activation_limit = int(activation_limit)
    if not PROMO_CODE_PATTERN.fullmatch(normalized_code):
        raise ValueError("invalid_promo_code")
    if discount_percent <= 0 or discount_percent > 100:
        raise ValueError("invalid_discount_percent")
    if activation_limit <= 0:
        raise ValueError("invalid_activation_limit")
    now = utcnow()
    async with get_db_conn() as db:
        try:
            cursor = await db.execute(
                """
                INSERT INTO promo_codes (
                    code, discount_percent, activation_limit, activation_count,
                    is_active, created_by, created_at, updated_at
                ) VALUES (?, ?, ?, 0, 1, ?, ?, ?)
                """,
                (normalized_code, discount_percent, activation_limit, int(created_by), now, now),
            )
            await db.commit()
        except aiosqlite.IntegrityError as exc:
            raise ValueError("promo_code_exists") from exc
        promo_id = int(cursor.lastrowid)
        async with db.execute("SELECT * FROM promo_codes WHERE promo_id = ?", (promo_id,)) as cursor:
            return await cursor.fetchone()


async def get_promo_code(promo_id: int):
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM promo_codes WHERE promo_id = ?", (int(promo_id),)) as cursor:
            return await cursor.fetchone()


async def list_promo_codes(*, limit: int = 20, offset: int = 0):
    limit = max(1, min(int(limit or 20), 100))
    offset = max(0, int(offset or 0))
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT *
            FROM promo_codes
            ORDER BY is_active DESC, created_at DESC, promo_id DESC
            LIMIT ? OFFSET ?
            """,
            (limit, offset),
        ) as cursor:
            return await cursor.fetchall()


async def count_promo_codes() -> int:
    async with get_db_conn() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM promo_codes") as cursor:
            row = await cursor.fetchone()
    return int(row["total"] or 0)


async def set_promo_code_active(promo_id: int, active: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE promo_codes SET is_active = ?, updated_at = ? WHERE promo_id = ?",
            (1 if active else 0, utcnow(), int(promo_id)),
        )
        await db.commit()
        return cursor.rowcount == 1


async def apply_promo_code(user_id: int, code: str) -> tuple[bool, str, object | None]:
    normalized_code = normalize_promo_code(code)
    if not PROMO_CODE_PATTERN.fullmatch(normalized_code):
        return False, "invalid", None
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT 1 FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
            if not await cursor.fetchone():
                await db.rollback()
                return False, "user_not_found", None
        async with db.execute(
            "SELECT * FROM promo_codes WHERE code = ? COLLATE NOCASE",
            (normalized_code,),
        ) as cursor:
            promo = await cursor.fetchone()
        if not promo:
            await db.rollback()
            return False, "not_found", None
        if not bool(promo["is_active"]):
            await db.rollback()
            return False, "inactive", promo
        if int(promo["activation_count"] or 0) >= int(promo["activation_limit"]):
            await db.rollback()
            return False, "exhausted", promo
        async with db.execute(
            "SELECT 1 FROM promo_redemptions WHERE promo_id = ? AND user_id = ?",
            (int(promo["promo_id"]), int(user_id)),
        ) as cursor:
            if await cursor.fetchone():
                await db.rollback()
                return False, "already_used", promo
        await db.execute(
            """
            INSERT INTO user_applied_promos (user_id, promo_id, applied_at)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                promo_id = excluded.promo_id,
                applied_at = excluded.applied_at
            """,
            (int(user_id), int(promo["promo_id"]), utcnow()),
        )
        await db.commit()
        return True, "ok", promo


async def remove_applied_promo(user_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute("DELETE FROM user_applied_promos WHERE user_id = ?", (int(user_id),))
        await db.commit()
        return cursor.rowcount > 0


async def get_applied_promo(user_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT p.*
            FROM user_applied_promos a
            JOIN promo_codes p ON p.promo_id = a.promo_id
            WHERE a.user_id = ?
              AND p.is_active = 1
              AND p.activation_count < p.activation_limit
              AND NOT EXISTS (
                  SELECT 1 FROM promo_redemptions r
                  WHERE r.promo_id = p.promo_id AND r.user_id = a.user_id
              )
            """,
            (int(user_id),),
        ) as cursor:
            return await cursor.fetchone()


async def get_cart_pricing(user_id: int, prices: list[float]) -> dict[str, object]:
    promo = await get_applied_promo(user_id)
    pricing = calculate_promo_pricing(
        prices,
        float(promo["discount_percent"]) if promo else 0.0,
    )
    pricing["promo"] = promo
    pricing["promo_code"] = str(promo["code"]) if promo else ""
    return pricing

@dataclass
class PurchaseResult:
    ok: bool
    reason: str
    balance: float = 0.0
    product_id: int | None = None
    product_ids: list[int] | None = None
    products: list | None = None
    total: float = 0.0
    unavailable_ids: list[int] | None = None
    batch_id: str | None = None
    subtotal: float = 0.0
    discount_amount: float = 0.0
    promo_code: str = ""
    discount_percent: float = 0.0


async def purchase_product(user_id: int, product_id: int) -> PurchaseResult:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user = await cursor.fetchone()
        if not user:
            await db.rollback()
            return PurchaseResult(False, "user_not_found", 0.0)
        async with db.execute(
            """
            SELECT *
            FROM products p
            WHERE p.product_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM removed_product_departments r
                  WHERE r.country = p.country AND r.title = p.title AND r.price = p.price
              )
            """,
            (product_id,),
        ) as cursor:
            product = await cursor.fetchone()
        if not product:
            await db.rollback()
            return PurchaseResult(False, "product_not_found", float(user["balance"]))
        if product["status"] != "available":
            await db.rollback()
            return PurchaseResult(False, "not_available", float(user["balance"]))

        balance = float(user["balance"])
        price = float(product["price"])
        if balance + MONEY_EPSILON < price:
            await db.rollback()
            return PurchaseResult(False, "insufficient_funds", balance)

        new_balance = normalize_money(balance - price)
        await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, utcnow(), user_id))
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'purchase', ?, NULL, ?)",
            (user_id, -price, f"Покупка товара #{product_id}", utcnow()),
        )
        sold_at = utcnow()
        batch_id = uuid.uuid4().hex
        await db.execute(
            "UPDATE products SET status = 'sold', sold_to = ?, sold_at = ?, sold_price = ?, purchase_started_at = NULL WHERE product_id = ?",
            (user_id, sold_at, price, product_id),
        )
        await db.execute(
            "INSERT INTO purchases (user_id, product_id, price, batch_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (user_id, product_id, price, batch_id, utcnow()),
        )
        await db.execute("DELETE FROM cart_items WHERE product_id = ?", (product_id,))

        await db.commit()
        return PurchaseResult(True, "ok", new_balance, product_id, [product_id], [product], price, batch_id=batch_id)


async def purchase_cart(user_id: int) -> PurchaseResult:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,)) as cursor:
            user = await cursor.fetchone()
        if not user:
            await db.rollback()
            return PurchaseResult(False, "user_not_found", 0.0)

        async with db.execute(
            """
            SELECT p.*
            FROM cart_items c
            JOIN products p ON p.product_id = c.product_id
            WHERE c.user_id = ?
            ORDER BY c.cart_item_id ASC
            """,
            (user_id,),
        ) as cursor:
            products = await cursor.fetchall()

        if not products:
            await db.rollback()
            return PurchaseResult(False, "cart_empty", float(user["balance"]))

        unavailable_ids = [int(product["product_id"]) for product in products if product["status"] != "available"]
        if unavailable_ids:
            await db.rollback()
            return PurchaseResult(False, "not_available", float(user["balance"]), unavailable_ids=unavailable_ids)

        prices = [float(product["price"]) for product in products]
        subtotal = normalize_money(sum(prices))
        async with db.execute(
            """
            SELECT p.*,
                   EXISTS (
                       SELECT 1 FROM promo_redemptions r
                       WHERE r.promo_id = p.promo_id AND r.user_id = a.user_id
                   ) AS already_redeemed
            FROM user_applied_promos a
            JOIN promo_codes p ON p.promo_id = a.promo_id
            WHERE a.user_id = ?
            """,
            (int(user_id),),
        ) as cursor:
            promo = await cursor.fetchone()

        if promo and (
            not bool(promo["is_active"])
            or int(promo["activation_count"] or 0) >= int(promo["activation_limit"])
            or bool(promo["already_redeemed"])
        ):
            await db.execute("DELETE FROM user_applied_promos WHERE user_id = ?", (int(user_id),))
            await db.commit()
            return PurchaseResult(
                False,
                "promo_unavailable",
                float(user["balance"]),
                total=subtotal,
                subtotal=subtotal,
                promo_code=str(promo["code"] or ""),
            )

        promo_code = str(promo["code"] or "") if promo else ""
        discount_percent = float(promo["discount_percent"] or 0.0) if promo else 0.0
        pricing = calculate_promo_pricing(prices, discount_percent)
        charged_prices = list(pricing["charged_prices"])
        total = float(pricing["total"])
        discount_amount = float(pricing["discount_amount"])
        balance = float(user["balance"])
        if balance + MONEY_EPSILON < total:
            await db.rollback()
            return PurchaseResult(
                False,
                "insufficient_funds",
                balance,
                total=total,
                subtotal=subtotal,
                discount_amount=discount_amount,
                promo_code=promo_code,
                discount_percent=discount_percent,
            )

        new_balance = normalize_money(balance - total)
        now = utcnow()
        batch_id = uuid.uuid4().hex
        product_ids = [int(product["product_id"]) for product in products]
        await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, user_id))
        purchase_note = f"Покупка корзины: {', '.join(str(pid) for pid in product_ids)}"
        if promo:
            purchase_note += f"; промокод {promo_code} (-{discount_percent:g}%)"
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'purchase', ?, NULL, ?)",
            (user_id, -total, purchase_note, now),
        )

        delivered_products: list[dict[str, object]] = []
        for product, charged_price in zip(products, charged_prices):
            pid = int(product["product_id"])
            charged_price = float(charged_price)
            await db.execute(
                "UPDATE products SET status = 'sold', sold_to = ?, sold_at = ?, sold_price = ?, purchase_started_at = NULL WHERE product_id = ?",
                (user_id, now, charged_price, pid),
            )
            await db.execute(
                "INSERT INTO purchases (user_id, product_id, price, batch_id, created_at) VALUES (?, ?, ?, ?, ?)",
                (user_id, pid, charged_price, batch_id, now),
            )
            delivered = dict(product)
            delivered["charged_price"] = charged_price
            delivered_products.append(delivered)

        if promo:
            promo_id = int(promo["promo_id"])
            cursor = await db.execute(
                """
                UPDATE promo_codes
                SET activation_count = activation_count + 1, updated_at = ?
                WHERE promo_id = ? AND is_active = 1 AND activation_count < activation_limit
                """,
                (now, promo_id),
            )
            if cursor.rowcount != 1:
                await db.rollback()
                return PurchaseResult(
                    False,
                    "promo_unavailable",
                    balance,
                    total=subtotal,
                    subtotal=subtotal,
                    promo_code=promo_code,
                )
            try:
                await db.execute(
                    """
                    INSERT INTO promo_redemptions (
                        promo_id, user_id, batch_id, discount_percent,
                        subtotal, discount_amount, paid_total, redeemed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        promo_id, int(user_id), batch_id, discount_percent,
                        subtotal, discount_amount, total, now,
                    ),
                )
            except aiosqlite.IntegrityError:
                await db.rollback()
                return PurchaseResult(
                    False,
                    "promo_unavailable",
                    balance,
                    total=subtotal,
                    subtotal=subtotal,
                    promo_code=promo_code,
                )
            await db.execute("DELETE FROM user_applied_promos WHERE user_id = ?", (int(user_id),))

        await db.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))

        await db.commit()
        return PurchaseResult(
            True,
            "ok",
            new_balance,
            product_ids=product_ids,
            products=delivered_products,
            total=total,
            batch_id=batch_id,
            subtotal=subtotal,
            discount_amount=discount_amount,
            promo_code=promo_code,
            discount_percent=discount_percent,
        )

async def get_admin_overview_counts() -> dict[str, int]:
    async with get_db_conn() as db:
        async with db.execute("SELECT COUNT(*) AS total FROM users") as cursor:
            users = int((await cursor.fetchone())["total"] or 0)
        async with db.execute("SELECT COUNT(*) AS total FROM seller_access_requests WHERE status = 'approved'") as cursor:
            approved_sellers = int((await cursor.fetchone())["total"] or 0)
    return {"users": users, "approved_sellers": approved_sellers}


async def get_admin_period_stats(period: str = "all") -> dict[str, float | int | str]:
    """Aggregate admin statistics; audience totals are current, money metrics use the period."""
    period = (period or "all").strip().lower()
    if period not in {"today", "week", "month", "all"}:
        raise ValueError("invalid_stats_period")
    start_at = end_at = None
    if period != "all":
        start_at, end_at = _sales_period_boundaries()[period]

    def period_clause(column: str) -> tuple[str, tuple[str, ...]]:
        if start_at is None or end_at is None:
            return "", ()
        return f" AND {column} >= ? AND {column} <= ?", (start_at, end_at)

    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                COUNT(*) AS users,
                COALESCE(SUM(CASE WHEN bot_blocked = 1 THEN 1 ELSE 0 END), 0) AS bot_blocked,
                COALESCE(SUM(CASE WHEN bot_blocked = 0 AND resell_blocked = 1 THEN 1 ELSE 0 END), 0) AS resell_blocked_only
            FROM users
            """
        ) as cursor:
            audience = await cursor.fetchone()
        async with db.execute(
            "SELECT COUNT(*) AS total FROM seller_access_requests WHERE status = 'approved'"
        ) as cursor:
            approved_sellers = int((await cursor.fetchone())["total"] or 0)

        shop_filter, shop_params = period_clause("sold_at")
        async with db.execute(
            """
            SELECT COUNT(*) AS sold_count, COALESCE(SUM(sold_price), 0) AS revenue
            FROM products
            WHERE status IN ('sold', 'waiting_code')
            """ + shop_filter,
            shop_params,
        ) as cursor:
            shop = await cursor.fetchone()

        resell_filter, resell_params = period_clause("created_at")
        async with db.execute(
            """
            SELECT COALESCE(SUM(account_count), 0) AS bought_count,
                   COALESCE(SUM(paid_amount), 0) AS paid_amount
            FROM resell_payout_history
            WHERE 1 = 1
            """ + resell_filter,
            resell_params,
        ) as cursor:
            resell = await cursor.fetchone()

        service_filter, service_params = period_clause("created_at")
        async with db.execute(
            """
            SELECT service_type, COUNT(*) AS total, COALESCE(SUM(amount), 0) AS revenue
            FROM service_orders
            WHERE service_type IN ('stars', 'premium') AND status != 'rejected'
            """ + service_filter +
            " GROUP BY service_type",
            service_params,
        ) as cursor:
            fragment_rows = await cursor.fetchall()
        fragment_stats = {str(row["service_type"]): row for row in fragment_rows}
        fragment_stars = fragment_stats.get("stars")
        fragment_premium = fragment_stats.get("premium")

    return {
        "period": period,
        "users": int(audience["users"] or 0),
        "approved_sellers": approved_sellers,
        "bot_blocked": int(audience["bot_blocked"] or 0),
        "resell_blocked_only": int(audience["resell_blocked_only"] or 0),
        "shop_sold_count": int(shop["sold_count"] or 0),
        "shop_revenue": float(shop["revenue"] or 0.0),
        "resell_bought_count": int(resell["bought_count"] or 0),
        "resell_paid_amount": float(resell["paid_amount"] or 0.0),
        "fragment_stars_count": int(fragment_stars["total"] or 0) if fragment_stars else 0,
        "fragment_stars_revenue": float(fragment_stars["revenue"] or 0.0) if fragment_stars else 0.0,
        "fragment_premium_count": int(fragment_premium["total"] or 0) if fragment_premium else 0,
        "fragment_premium_revenue": float(fragment_premium["revenue"] or 0.0) if fragment_premium else 0.0,
    }


async def get_stats() -> dict:
    async with get_db_conn() as db:
        async with db.execute("SELECT value FROM app_meta WHERE key = 'revenue_reset_at'") as cursor:
            revenue_reset_row = await cursor.fetchone()
        revenue_reset_at = revenue_reset_row["value"] if revenue_reset_row else None
        async with db.execute("SELECT COUNT(*) AS total FROM users") as cursor:
            users = (await cursor.fetchone())["total"]
        async with db.execute("SELECT COUNT(*) AS total FROM products WHERE status = 'available'") as cursor:
            available = (await cursor.fetchone())["total"]
        async with db.execute("SELECT COALESCE(SUM(price), 0) AS total FROM products WHERE status = 'available'") as cursor:
            stock_value = (await cursor.fetchone())["total"]
        async with db.execute("SELECT COUNT(*) AS total FROM products WHERE status = 'waiting_code'") as cursor:
            waiting = (await cursor.fetchone())["total"]
        async with db.execute("SELECT COUNT(*) AS total FROM products WHERE status = 'sold'") as cursor:
            sold = (await cursor.fetchone())["total"]
        revenue_query = "SELECT COALESCE(SUM(sold_price), 0) AS total FROM products WHERE status IN ('sold', 'waiting_code')"
        revenue_params: tuple[str, ...] = ()
        if revenue_reset_at:
            revenue_query += " AND sold_at >= ?"
            revenue_params = (revenue_reset_at,)
        async with db.execute(revenue_query, revenue_params) as cursor:
            revenue = (await cursor.fetchone())["total"]
        return {
            "users": int(users),
            "available": int(available),
            "waiting": int(waiting),
            "sold": int(sold),
            "revenue": float(revenue or 0),
            "accounts_revenue": float(revenue or 0),
            "stock_value": float(stock_value or 0),
            "revenue_reset_at": revenue_reset_at,
        }


def _sales_period_boundaries() -> dict[str, tuple[str, str]]:
    """Границы периодов в UTC, рассчитанные по времени магазина (GMT+3)."""
    display_tz = timezone(timedelta(hours=3))
    now_local = datetime.now(display_tz)
    today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    week_start = today_start - timedelta(days=today_start.weekday())
    month_start = today_start.replace(day=1)
    previous_month_end = month_start
    previous_month_start = (month_start - timedelta(days=1)).replace(day=1)
    year_start = month_start.replace(month=1)

    def utc_iso(value: datetime) -> str:
        return value.astimezone(timezone.utc).isoformat(timespec="seconds")

    return {
        "today": (utc_iso(today_start), utc_iso(now_local)),
        "week": (utc_iso(week_start), utc_iso(now_local)),
        "month": (utc_iso(month_start), utc_iso(now_local)),
        "previous_month": (utc_iso(previous_month_start), utc_iso(previous_month_end)),
        "year": (utc_iso(year_start), utc_iso(now_local)),
    }


async def get_sales_period_stats() -> dict[str, dict[str, float | int]]:
    """Количество и сумма продаж по периодам; waiting_code учитывается как оформленная продажа."""
    periods = _sales_period_boundaries()
    result: dict[str, dict[str, float | int]] = {}
    async with get_db_conn() as db:
        for name, (start_at, end_at) in periods.items():
            async with db.execute(
                """
                SELECT COUNT(*) AS sold_count, COALESCE(SUM(sold_price), 0) AS revenue
                FROM products
                WHERE status IN ('sold', 'waiting_code')
                  AND sold_at >= ? AND sold_at < ?
                """,
                (start_at, end_at),
            ) as cursor:
                row = await cursor.fetchone()
            result[name] = {
                "sold_count": int(row["sold_count"] or 0),
                "revenue": float(row["revenue"] or 0),
            }
    return result


async def get_current_month_sales() -> list:
    """Детализация продаж за текущий месяц магазина (GMT+3)."""
    start_at, end_at = _sales_period_boundaries()["month"]
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT product_id, title, country, phone, username, sold_to, sold_price, sold_at
            FROM products
            WHERE status IN ('sold', 'waiting_code')
              AND sold_at >= ? AND sold_at < ?
            ORDER BY sold_at ASC, product_id ASC
            """,
            (start_at, end_at),
        ) as cursor:
            return await cursor.fetchall()

async def reset_revenue_stats() -> str:
    reset_at = utcnow()
    async with get_db_conn() as db:
        await db.execute(
            """
            INSERT INTO app_meta (key, value)
            VALUES ('revenue_reset_at', ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (reset_at,),
        )
        await db.commit()
    return reset_at

async def revert_expired_product(product_id: int) -> bool:
    """Возвращает товар в каталог, если он в статусе waiting_code"""
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT status, sold_to FROM products WHERE product_id = ?",
            (product_id,)
        ) as cursor:
            product = await cursor.fetchone()

        if not product or product["status"] != "waiting_code":
            await db.rollback()
            return False

        # Возвращаем товар в available
        await db.execute(
            "UPDATE products SET status = 'available', sold_to = NULL, sold_at = NULL WHERE product_id = ?",
            (product_id,)
        )

        # Возвращаем деньги покупателю
        if product["sold_to"]:
            buyer_id = product["sold_to"]
            async with db.execute("SELECT price FROM products WHERE product_id = ?", (product_id,)) as cursor:
                product_data = await cursor.fetchone()
            if product_data:
                price = float(product_data["price"])
                await db.execute(
                    "UPDATE users SET balance = balance + ? WHERE user_id = ?",
                    (price, buyer_id)
                )
                await db.execute(
                    "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'refund', ?, NULL, ?)",
                    (buyer_id, price, f"Возврат за товар #{product_id} (истекло время входа)", utcnow())
                )

        await db.commit()
        return True


async def reset_stats() -> None:
    """Сбрасывает статистику: очищает покупки и баланс пользователей (товары НЕ удаляются)"""
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE")
            # Отключаем проверку foreign key для удаления
            await db.execute("PRAGMA foreign_keys=OFF")
            
            # Удаляем только покупки и события баланса
            await db.execute("DELETE FROM purchases")  # очищаем историю покупок
            await db.execute("UPDATE users SET balance = 0")  # очищаем баланс
            await db.execute("DELETE FROM balance_events")  # очищаем события баланса
            # ❌ НЕ УДАЛЯЕМ products - товары остаются!
            
            # Включаем обратно проверку foreign key
            await db.execute("PRAGMA foreign_keys=ON")
            await db.commit()
            logger.info("Статистика сброшена (товары сохранены)")
        except Exception as e:
            await db.rollback()
            logger.error(f"Ошибка при сбросе статистики: {e}")
            raise


async def get_stuck_products() -> list:
    """Получает все товары которые застряли в статусах waiting_code/verifying"""
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT product_id, title, country, price, status, sold_to, sold_at FROM products WHERE status IN ('waiting_code', 'verifying') ORDER BY sold_at"
        ) as cursor:
            return await cursor.fetchall()


async def get_products_by_country(country: str) -> list:
    """Получает товары конкретной страны (только в наличии)"""
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT product_id, title, country, price, description FROM products WHERE country = ? AND status = 'available'",
            (country,)
        ) as cursor:
            return await cursor.fetchall()


async def update_product_info(product_id: int, **fields) -> bool:
    if not fields:
        return False
    set_clause = ", ".join([f"{k} = ?" for k in fields.keys()])
    values = list(fields.values())
    values.append(product_id)
    async with get_db_conn() as db:
        cursor = await db.execute(f"UPDATE products SET {set_clause} WHERE product_id = ?", tuple(values))
        await db.commit()
        return cursor.rowcount > 0


async def update_product_group_info(sample_product_id: int, **fields) -> int:
    allowed = {"title", "price", "description", "extra_code"}
    update_fields = {key: value for key, value in fields.items() if key in allowed}
    if not update_fields:
        return 0
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT d.department_id, c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
            if not sample:
                await db.rollback()
                return 0
            set_clause = ", ".join(f"{field} = ?" for field in update_fields)
            values = list(update_fields.values())
            values.append(abs(sample_product_id))
            await db.execute(
                f"UPDATE catalog_departments SET {set_clause} WHERE department_id = ?",
                tuple(values),
            )
            product_fields = dict(update_fields)
            if product_fields:
                set_clause = ", ".join(f"{field} = ?" for field in product_fields)
                values = list(product_fields.values())
                values.extend([sample["country"], sample["title"], sample["price"]])
                cursor = await db.execute(
                    f"""
                    UPDATE products
                    SET {set_clause}
                    WHERE status != 'removed'
                      AND country = ?
                      AND title = ?
                      AND price = ?
                    """,
                    tuple(values),
                )
                changed = int(cursor.rowcount or 0)
            else:
                changed = 0
            await db.commit()
            return max(changed, 1)
        async with db.execute("SELECT country, title, price FROM products WHERE product_id = ?", (sample_product_id,)) as cursor:
            sample = await cursor.fetchone()
        if not sample:
            await db.rollback()
            return 0
        set_clause = ", ".join(f"{field} = ?" for field in update_fields)
        values = list(update_fields.values())
        values.extend([sample["country"], sample["title"], sample["price"]])
        cursor = await db.execute(
            f"""
            UPDATE products
            SET {set_clause}
            WHERE status != 'removed'
              AND country = ?
              AND title = ?
              AND price = ?
            """,
            tuple(values),
        )
        await db.execute(
            f"""
            UPDATE catalog_departments
            SET {set_clause}
            WHERE department_id IN (
                SELECT d.department_id
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE c.name = ? AND d.title = ? AND d.price = ?
            )
            """,
            tuple(list(update_fields.values()) + [sample["country"], sample["title"], sample["price"]]),
        )
        await db.commit()
        return cursor.rowcount


async def remove_product_department(sample_product_id: int, removed_by: int) -> dict:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        if sample_product_id < 0:
            async with db.execute(
                """
                SELECT d.department_id, c.name AS country, d.title, d.price
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE d.department_id = ? AND d.is_active = 1 AND c.is_active = 1
                """,
                (abs(sample_product_id),),
            ) as cursor:
                sample = await cursor.fetchone()
        else:
            async with db.execute(
                "SELECT country, title, price FROM products WHERE product_id = ? AND status != 'removed'",
                (sample_product_id,),
            ) as cursor:
                sample = await cursor.fetchone()
        if not sample:
            await db.rollback()
            return {"ok": False, "reason": "not_found"}

        async with db.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS available_count
            FROM products
            WHERE status != 'removed' AND country = ? AND title = ? AND price = ?
            """,
            (sample["country"], sample["title"], sample["price"]),
        ) as cursor:
            counts = await cursor.fetchone()
        available_count = int(counts["available_count"] or 0) if counts else 0
        if available_count > 0:
            await db.rollback()
            return {
                "ok": False,
                "reason": "has_available",
                "country": sample["country"],
                "title": sample["title"],
                "price": float(sample["price"]),
                "available": available_count,
            }

        if sample_product_id < 0:
            await db.execute(
                "UPDATE catalog_departments SET is_active = 0 WHERE department_id = ?",
                (abs(sample_product_id),),
            )
        else:
            async with db.execute(
                """
                SELECT d.department_id
                FROM catalog_departments d
                JOIN catalog_countries c ON c.country_id = d.country_id
                WHERE c.name = ? AND d.title = ? AND d.price = ?
                """,
                (sample["country"], sample["title"], sample["price"]),
            ) as cursor:
                catalog_department = await cursor.fetchone()
            if catalog_department:
                await db.execute(
                    "UPDATE catalog_departments SET is_active = 0 WHERE department_id = ?",
                    (catalog_department["department_id"],),
                )
        await db.execute(
            """
            INSERT INTO removed_product_departments (country, title, price, removed_by, removed_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(country, title, price) DO UPDATE SET
                removed_by = excluded.removed_by,
                removed_at = excluded.removed_at
            """,
            (sample["country"], sample["title"], sample["price"], removed_by, utcnow()),
        )
        cart_cursor = await db.execute(
            """
            DELETE FROM cart_items
            WHERE product_id IN (
                SELECT product_id
                FROM products
                WHERE country = ? AND title = ? AND price = ? AND status = 'available'
            )
            """,
            (sample["country"], sample["title"], sample["price"]),
        )
        await db.commit()
        return {
            "ok": True,
            "country": sample["country"],
            "title": sample["title"],
            "price": float(sample["price"]),
            "total": int(counts["total"] or 0) if counts else 0,
            "available": available_count,
            "cart_removed": int(cart_cursor.rowcount or 0),
        }


async def get_available_countries() -> list:
    """Получает список стран которые есть в наличии (available статус)"""
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT DISTINCT country, COUNT(*) as count FROM products WHERE status = 'available' GROUP BY country ORDER BY country"
        ) as cursor:
            return await cursor.fetchall()


async def get_all_users_with_purchases() -> list:
    """Получает всех юзеров со статистикой их покупок (для экспорта в Excel)"""
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT 
                u.user_id,
                u.username,
                u.first_name,
                u.joined_at,
                u.balance,
                COUNT(p.purchase_id) as purchase_count,
                GROUP_CONCAT(p.product_id, ',') as product_ids
            FROM users u
            LEFT JOIN purchases p ON u.user_id = p.user_id
            GROUP BY u.user_id
            ORDER BY u.joined_at DESC
            """
        ) as cursor:
            return await cursor.fetchall()


async def get_purchase_details(product_id: int):
    """Получает полные детали о конкретном товаре для админа"""
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM products WHERE product_id = ?",
            (product_id,)
        ) as cursor:
            return await cursor.fetchone()

async def create_resell_department(*, title: str, requirements: str, purchase_price: float, created_by: int) -> int:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            INSERT INTO resell_departments (title, requirements, purchase_price, created_by, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (title.strip(), requirements.strip(), normalize_money(purchase_price), created_by, utcnow()),
        )
        await db.commit()
        return cursor.lastrowid


async def list_resell_departments() -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT department_id, title, requirements, purchase_price, spam_check_enabled, leomatch_check_enabled, blacklist_check_enabled, chat_count_check_enabled, contact_count_check_enabled, is_active, created_by, created_at
            FROM resell_departments
            WHERE is_active = 1
            ORDER BY department_id DESC
            """
        ) as cursor:
            return await cursor.fetchall()


async def get_resell_department(department_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT department_id, title, requirements, purchase_price, spam_check_enabled, leomatch_check_enabled, blacklist_check_enabled, chat_count_check_enabled, contact_count_check_enabled, is_active, created_by, created_at
            FROM resell_departments
            WHERE department_id = ?
            """,
            (department_id,),
        ) as cursor:
            return await cursor.fetchone()


async def update_resell_department_price(department_id: int, purchase_price: float) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET purchase_price = ? WHERE department_id = ? AND is_active = 1",
            (normalize_money(purchase_price), int(department_id)),
        )
        await db.commit()
        return cursor.rowcount > 0


async def update_resell_department_requirements(department_id: int, requirements: str) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET requirements = ? WHERE department_id = ? AND is_active = 1",
            ((requirements or "").strip(), int(department_id)),
        )
        await db.commit()
        return cursor.rowcount > 0


async def deactivate_resell_department(department_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE resell_departments
            SET is_active = 0,
                title = title || ' __deleted__#' || department_id
            WHERE department_id = ? AND is_active = 1
            """,
            (department_id,),
        )
        await db.commit()
        return cursor.rowcount > 0


async def set_resell_department_spam_check(department_id: int, enabled: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET spam_check_enabled = ? WHERE department_id = ? AND is_active = 1",
            (int(enabled), department_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def set_resell_department_leomatch_check(department_id: int, enabled: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET leomatch_check_enabled = ? WHERE department_id = ? AND is_active = 1",
            (int(enabled), department_id),
        )
        await db.commit()
        return cursor.rowcount > 0

async def set_resell_department_blacklist_check(department_id: int, enabled: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET blacklist_check_enabled = ? WHERE department_id = ? AND is_active = 1",
            (int(enabled), department_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def set_resell_department_chat_count_check(department_id: int, enabled: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET chat_count_check_enabled = ? WHERE department_id = ? AND is_active = 1",
            (int(enabled), department_id),
        )
        await db.commit()
        return cursor.rowcount > 0


async def set_resell_department_contact_count_check(department_id: int, enabled: bool) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE resell_departments SET contact_count_check_enabled = ? WHERE department_id = ? AND is_active = 1",
            (int(enabled), department_id),
        )
        await db.commit()
        return cursor.rowcount > 0

async def get_referral_settings() -> dict[str, object]:
    async with get_db_conn() as db:
        async with db.execute("SELECT * FROM referral_settings WHERE settings_id = 1") as cursor:
            row = await cursor.fetchone()
    return dict(row) if row else {"is_enabled": 1, "default_percent": 1.0, "shop_enabled": 1, "workout_enabled": 1}


async def update_referral_settings(**values: object) -> None:
    allowed = {"is_enabled", "default_percent", "shop_enabled", "workout_enabled"}
    changes = {key: value for key, value in values.items() if key in allowed}
    if not changes:
        return
    if "default_percent" in changes:
        percent = float(changes["default_percent"])
        if percent < 0 or percent > 100:
            raise ValueError("invalid_referral_percent")
    assignments = ", ".join(f"{key} = ?" for key in changes)
    async with get_db_conn() as db:
        await db.execute(f"UPDATE referral_settings SET {assignments}, updated_at = ? WHERE settings_id = 1", (*changes.values(), utcnow()))
        await db.commit()


async def set_referral_percent_override(user_id: int, percent: float | None) -> None:
    async with get_db_conn() as db:
        if percent is None:
            await db.execute("DELETE FROM referral_percent_overrides WHERE user_id = ?", (int(user_id),))
        else:
            percent = float(percent)
            if percent < 0 or percent > 100:
                raise ValueError("invalid_referral_percent")
            await db.execute(
                "INSERT INTO referral_percent_overrides (user_id, percent, updated_at) VALUES (?, ?, ?) ON CONFLICT(user_id) DO UPDATE SET percent = excluded.percent, updated_at = excluded.updated_at",
                (int(user_id), percent, utcnow()),
            )
        await db.commit()


async def attach_referrer(referred_id: int, referrer_id: int) -> bool:
    if int(referred_id) == int(referrer_id):
        return False
    async with get_db_conn() as db:
        cursor = await db.execute(
            "INSERT OR IGNORE INTO referral_links (referred_id, referrer_id, created_at) VALUES (?, ?, ?)",
            (int(referred_id), int(referrer_id), utcnow()),
        )
        await db.commit()
        return bool(cursor.rowcount)


async def get_referral_profile(user_id: int) -> dict[str, object]:
    async with get_db_conn() as db:
        async with db.execute("SELECT referral_balance FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
            user = await cursor.fetchone()
        async with db.execute("SELECT COUNT(*) AS total FROM referral_links WHERE referrer_id = ?", (int(user_id),)) as cursor:
            referrals = await cursor.fetchone()
        async with db.execute("SELECT COUNT(*) AS total, COALESCE(SUM(amount), 0) AS earned FROM referral_commissions WHERE referrer_id = ?", (int(user_id),)) as cursor:
            commissions = await cursor.fetchone()
        async with db.execute("SELECT percent FROM referral_percent_overrides WHERE user_id = ?", (int(user_id),)) as cursor:
            override = await cursor.fetchone()
    settings = await get_referral_settings()
    return {
        "balance": normalize_money(float(user["referral_balance"] or 0)) if user else 0.0,
        "referrals": int(referrals["total"] or 0) if referrals else 0,
        "orders": int(commissions["total"] or 0) if commissions else 0,
        "earned": normalize_money(float(commissions["earned"] or 0)) if commissions else 0.0,
        "percent": float(override["percent"]) if override else float(settings["default_percent"]),
        "has_override": bool(override),
    }


async def accrue_referral_commission(buyer_id: int, source_kind: str, source_id: str, order_amount: float, *, required_referrer_id: int | None = None) -> dict[str, object] | None:
    if source_kind not in {"shop", "workout"} or order_amount <= 0:
        return None
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute("SELECT * FROM referral_settings WHERE settings_id = 1") as cursor:
                settings = await cursor.fetchone()
            if not settings or not bool(settings["is_enabled"]) or not bool(settings[f"{source_kind}_enabled"]):
                await db.rollback()
                return None
            async with db.execute("SELECT referrer_id FROM referral_links WHERE referred_id = ?", (int(buyer_id),)) as cursor:
                link = await cursor.fetchone()
            if not link or int(link["referrer_id"]) == int(buyer_id):
                await db.rollback()
                return None
            referrer_id = int(link["referrer_id"])
            if required_referrer_id is not None and referrer_id != int(required_referrer_id):
                await db.rollback()
                return None
            async with db.execute("SELECT percent FROM referral_percent_overrides WHERE user_id = ?", (referrer_id,)) as cursor:
                override = await cursor.fetchone()
            percent = float(override["percent"]) if override else float(settings["default_percent"])
            amount = normalize_money(float(order_amount) * percent / 100)
            if amount <= 0:
                await db.rollback()
                return None
            cursor = await db.execute(
                "INSERT OR IGNORE INTO referral_commissions (referrer_id, buyer_id, source_kind, source_id, order_amount, percent, amount, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (referrer_id, int(buyer_id), source_kind, str(source_id), float(order_amount), percent, amount, utcnow()),
            )
            if not cursor.rowcount:
                await db.rollback()
                return None
            await db.execute("UPDATE users SET referral_balance = referral_balance + ?, last_seen_at = ? WHERE user_id = ?", (amount, utcnow(), referrer_id))
            await db.commit()
            return {"referrer_id": referrer_id, "amount": amount, "percent": percent}
        except Exception:
            await db.rollback()
            raise
async def transfer_referral_to_sales(user_id: int, amount: float) -> tuple[float, float]:
    amount = normalize_money(float(amount))
    if amount <= 0:
        raise ValueError("invalid_referral_amount")
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute("SELECT referral_balance, sales_balance FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
                row = await cursor.fetchone()
            if not row or float(row["referral_balance"] or 0) + MONEY_EPSILON < amount:
                raise ValueError("not_enough_referral_balance")
            referral_balance = normalize_money(float(row["referral_balance"] or 0) - amount)
            sales_balance = normalize_money(float(row["sales_balance"] or 0) + amount)
            now = utcnow()
            await db.execute("UPDATE users SET referral_balance = ?, sales_balance = ?, last_seen_at = ? WHERE user_id = ?", (referral_balance, sales_balance, now, int(user_id)))
            await db.execute("INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'referral_transfer', ?, ?, ?)", (int(user_id), amount, "Перевод реферального баланса в баланс продаж", int(user_id), now))
            await db.commit()
            return referral_balance, sales_balance
        except Exception:
            await db.rollback()
            raise

async def grant_market_seller(seller_id: int, granted_by: int) -> None:
    default_commission = await get_market_global_commission()
    async with get_db_conn() as db:
        async with db.execute("SELECT COALESCE(MAX(public_id), 999) + 1 AS next_id FROM market_sellers") as cursor:
            public_id_row = await cursor.fetchone()
        public_id = int(public_id_row["next_id"] or 1000)
        if public_id > 9999:
            raise RuntimeError("Закончились 4-значные ID продавцов маркета.")
        await db.execute(
            """
            INSERT INTO market_sellers (seller_id, public_id, is_active, commission_percent, granted_by, granted_at, revoked_at)
            VALUES (?, ?, 1, ?, ?, ?, NULL)
            ON CONFLICT(seller_id) DO UPDATE SET
                is_active = 1,
                public_id = COALESCE(market_sellers.public_id, excluded.public_id),
                commission_percent = excluded.commission_percent,
                granted_by = excluded.granted_by,
                granted_at = excluded.granted_at,
                revoked_at = NULL,
                deleted_at = NULL
            """,
            (int(seller_id), public_id, default_commission, int(granted_by), utcnow()),
        )
        await db.commit()


async def set_market_seller_active(seller_id: int, is_active: bool) -> None:
    async with get_db_conn() as db:
        await db.execute(
            """
            UPDATE market_sellers
            SET is_active = ?, revoked_at = CASE WHEN ? = 1 THEN NULL ELSE ? END
            WHERE seller_id = ? AND deleted_at IS NULL
            """,
            (1 if is_active else 0, 1 if is_active else 0, utcnow(), int(seller_id)),
        )
        await db.commit()

async def delete_market_seller_full(seller_id: int) -> dict[str, int]:
    seller_id = int(seller_id)
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE")
            async with db.execute("SELECT 1 FROM market_sellers WHERE seller_id = ? AND deleted_at IS NULL", (seller_id,)) as cursor:
                exists = await cursor.fetchone()
            if not exists:
                await db.rollback()
                return {"deleted": 0, "withdrawn_products": 0, "cart_items_removed": 0, "requests_removed": 0}
            withdrawn_cursor = await db.execute(
                "UPDATE market_products SET status = 'withdrawn' WHERE seller_id = ? AND status = 'available'",
                (seller_id,),
            )
            cart_cursor = await db.execute(
                "DELETE FROM market_cart_items WHERE product_id IN (SELECT product_id FROM market_products WHERE seller_id = ?)",
                (seller_id,),
            )
            request_cursor = await db.execute("DELETE FROM market_seller_requests WHERE user_id = ?", (seller_id,))
            now = utcnow()
            await db.execute(
                "UPDATE market_sellers SET is_active = 0, revoked_at = ?, deleted_at = ? WHERE seller_id = ?",
                (now, now, seller_id),
            )
            await db.commit()
            return {
                "deleted": 1,
                "withdrawn_products": max(0, int(withdrawn_cursor.rowcount or 0)),
                "cart_items_removed": max(0, int(cart_cursor.rowcount or 0)),
                "requests_removed": max(0, int(request_cursor.rowcount or 0)),
            }
        except Exception:
            await db.rollback()
            raise

async def update_market_seller_profile(seller_id: int, display_name: str, profile_note: str = "") -> None:
    name = " ".join(str(display_name or "").strip().split())
    note = " ".join(str(profile_note or "").strip().split())
    if len(name) < 2 or len(name) > 48:
        raise ValueError("invalid_display_name")
    if len(note) > 240:
        note = note[:240].rstrip()
    async with get_db_conn() as db:
        await db.execute(
            """
            UPDATE market_sellers
            SET display_name = ?, profile_note = ?, profile_configured_at = ?
            WHERE seller_id = ?
            """,
            (name, note, utcnow(), int(seller_id)),
        )
        await db.commit()


async def update_market_seller_name(seller_id: int, seller_name: str) -> None:
    name = " ".join(str(seller_name or "").strip().split())
    if len(name) < 2 or len(name) > 48:
        raise ValueError("invalid_seller_name")
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE market_sellers SET seller_name = ? WHERE seller_id = ?",
            (name, int(seller_id)),
        )
        await db.commit()


MARKET_DEPARTMENT_LIMIT = 6


def _plain_market_department_title(value: str) -> str:
    text = re.sub(r'<tg-emoji\b[^>]*>(.*?)</tg-emoji>', r'\1', str(value or ""), flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return " ".join(text.strip().split())


def _normalize_market_department_title(value: str) -> str:
    title = " ".join(str(value or "").strip().split())
    plain_title = _plain_market_department_title(title)
    if len(plain_title) < 2 or len(plain_title) > 48:
        raise ValueError("invalid_department_title")
    return title


def _normalize_market_department_price(value: float) -> float:
    price = normalize_money(float(value))
    if price <= 0:
        raise ValueError("invalid_market_price")
    return price


async def count_market_departments(seller_id: int, *, active_only: bool = True) -> int:
    clauses = ["seller_id = ?"]
    params: list[object] = [int(seller_id)]
    if active_only:
        clauses.append("is_active = 1")
    async with get_db_conn() as db:
        async with db.execute(f"SELECT COUNT(*) AS total FROM market_departments WHERE {' AND '.join(clauses)}", tuple(params)) as cursor:
            row = await cursor.fetchone()
            return int(row["total"] or 0) if row else 0


async def list_market_departments(seller_id: int, *, include_inactive: bool = False):
    clauses = ["md.seller_id = ?"]
    params: list[object] = [int(seller_id)]
    if not include_inactive:
        clauses.append("md.is_active = 1")
    where = " AND ".join(clauses)
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT md.*, mc.name AS country_name,
                   COALESCE(SUM(CASE WHEN mp.status = 'available' THEN 1 ELSE 0 END), 0) AS available_count,
                   COALESCE(SUM(CASE WHEN mp.status = 'sold' THEN 1 ELSE 0 END), 0) AS sold_count,
                   COALESCE(COUNT(mp.product_id), 0) AS total_products,
                   COALESCE(SUM(CASE WHEN mp.status = 'available' THEN mp.price ELSE 0 END), 0) AS available_value
            FROM market_departments md
            JOIN market_countries mc ON mc.country_id = md.country_id
            LEFT JOIN market_products mp ON mp.department_id = md.department_id
            WHERE {where}
            GROUP BY md.department_id
            ORDER BY md.department_id DESC
            """,
            tuple(params),
        ) as cursor:
            return await cursor.fetchall()


async def get_market_department(department_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT md.*, mc.name AS country_name, mc.icon_text AS country_icon_text, mc.icon_custom_emoji_id AS country_icon_custom_emoji_id,
                   ms.public_id AS seller_public_id, ms.seller_name AS seller_custom_name, ms.commission_percent,
                   u.username AS seller_username, u.first_name AS seller_first_name,
                   COALESCE(SUM(CASE WHEN mp.status = 'available' THEN 1 ELSE 0 END), 0) AS available_count,
                   COALESCE(SUM(CASE WHEN mp.status = 'sold' THEN 1 ELSE 0 END), 0) AS sold_count,
                   COALESCE(COUNT(mp.product_id), 0) AS total_products,
                   COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = md.seller_id AND mr.review_id IN (SELECT MAX(review_id) FROM market_reviews WHERE seller_id = md.seller_id GROUP BY user_id, seller_id, batch_id)), 0) AS rating_avg,
                   COALESCE((SELECT COUNT(DISTINCT CAST(mr.user_id AS TEXT) || ':' || CAST(mr.seller_id AS TEXT) || ':' || mr.batch_id) FROM market_reviews mr WHERE mr.seller_id = md.seller_id), 0) AS review_count
            FROM market_departments md
            JOIN market_countries mc ON mc.country_id = md.country_id
            JOIN market_sellers ms ON ms.seller_id = md.seller_id
            LEFT JOIN users u ON u.user_id = md.seller_id
            LEFT JOIN market_products mp ON mp.department_id = md.department_id
            WHERE md.department_id = ?
            GROUP BY md.department_id
            """,
            (int(department_id),),
        ) as cursor:
            return await cursor.fetchone()


async def create_market_department(*, seller_id: int, country_id: int, title: str, description: str = "", price: float) -> int:
    title = _normalize_market_department_title(title)
    price = _normalize_market_department_price(price)
    note = str(description or "").strip()
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT 1 FROM market_sellers WHERE seller_id = ? AND is_active = 1", (int(seller_id),)) as cursor:
            if await cursor.fetchone() is None:
                await db.rollback()
                raise ValueError("Нет доступа селлера к маркету.")
        async with db.execute("SELECT 1 FROM market_countries WHERE country_id = ? AND is_active = 1", (int(country_id),)) as cursor:
            if await cursor.fetchone() is None:
                await db.rollback()
                raise ValueError("Страна маркета не найдена.")
        async with db.execute("SELECT COUNT(*) AS total FROM market_departments WHERE seller_id = ? AND is_active = 1", (int(seller_id),)) as cursor:
            row = await cursor.fetchone()
            if int(row["total"] or 0) >= MARKET_DEPARTMENT_LIMIT:
                await db.rollback()
                raise ValueError("department_limit")
        now = utcnow()
        cursor = await db.execute(
            """
            INSERT INTO market_departments (seller_id, country_id, title, description, price, is_active, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (int(seller_id), int(country_id), title, note, price, now, now),
        )
        await db.commit()
        return int(cursor.lastrowid)


async def update_market_department(department_id: int, seller_id: int, **fields) -> int:
    allowed: dict[str, object] = {}
    if "title" in fields:
        allowed["title"] = _normalize_market_department_title(str(fields["title"] or ""))
    if "description" in fields:
        allowed["description"] = str(fields["description"] or "").strip()
    if "price" in fields:
        allowed["price"] = _normalize_market_department_price(float(fields["price"] or 0))
    if not allowed:
        return 0
    allowed["updated_at"] = utcnow()
    set_clause = ", ".join(f"{key} = ?" for key in allowed)
    params = list(allowed.values()) + [int(department_id), int(seller_id)]
    async with get_db_conn() as db:
        cursor = await db.execute(
            f"UPDATE market_departments SET {set_clause} WHERE department_id = ? AND seller_id = ? AND is_active = 1",
            tuple(params),
        )
        changed = int(cursor.rowcount or 0)
        if changed and "price" in allowed:
            await db.execute(
                "UPDATE market_products SET price = ? WHERE department_id = ? AND seller_id = ? AND status = 'available'",
                (float(allowed["price"]), int(department_id), int(seller_id)),
            )
        await db.commit()
        return changed


async def deactivate_market_department(department_id: int, seller_id: int) -> tuple[bool, str]:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            "SELECT COUNT(*) AS total FROM market_products WHERE department_id = ? AND seller_id = ? AND status = 'available'",
            (int(department_id), int(seller_id)),
        ) as cursor:
            row = await cursor.fetchone()
            if int(row["total"] or 0) > 0:
                await db.rollback()
                return False, "has_products"
        cursor = await db.execute(
            "UPDATE market_departments SET is_active = 0, updated_at = ? WHERE department_id = ? AND seller_id = ? AND is_active = 1",
            (utcnow(), int(department_id), int(seller_id)),
        )
        await db.commit()
        return bool(cursor.rowcount), "ok" if cursor.rowcount else "not_found"

MARKET_GLOBAL_COMMISSION_META_KEY = "market_global_commission_percent"
DEFAULT_MARKET_GLOBAL_COMMISSION = 15.0


async def get_market_global_commission() -> float:
    async with get_db_conn() as db:
        async with db.execute("SELECT value FROM app_meta WHERE key = ?", (MARKET_GLOBAL_COMMISSION_META_KEY,)) as cursor:
            row = await cursor.fetchone()
    try:
        return float(row["value"]) if row and row["value"] is not None else DEFAULT_MARKET_GLOBAL_COMMISSION
    except (TypeError, ValueError):
        return DEFAULT_MARKET_GLOBAL_COMMISSION

async def set_market_global_commission(percent: float) -> None:
    value = float(percent)
    if value < 0 or value > 100:
        raise ValueError("invalid_market_commission")
    await set_app_meta(MARKET_GLOBAL_COMMISSION_META_KEY, str(normalize_money(value)))
    async with get_db_conn() as db:
        await db.execute("UPDATE market_sellers SET commission_percent = ?", (normalize_money(value),))
        await db.commit()

async def set_market_seller_commission(seller_id: int, percent: float) -> None:
    value = normalize_money(float(percent or 0.0))
    if value < 0 or value > 100:
        raise ValueError("invalid_market_commission")
    async with get_db_conn() as db:
        await db.execute(
            "UPDATE market_sellers SET commission_percent = ? WHERE seller_id = ?",
            (value, int(seller_id)),
        )
        await db.commit()


async def is_market_seller(seller_id: int) -> bool:
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT 1 FROM market_sellers WHERE seller_id = ? AND is_active = 1",
            (int(seller_id),),
        ) as cursor:
            return await cursor.fetchone() is not None



async def get_market_seller_request_status(user_id: int) -> str | None:
    async with get_db_conn() as db:
        async with db.execute("SELECT status FROM market_seller_requests WHERE user_id = ?", (int(user_id),)) as cursor:
            row = await cursor.fetchone()
            return str(row["status"]) if row else None


async def request_market_seller_access(user_id: int, application_text: str) -> bool:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT 1 FROM market_sellers WHERE seller_id = ? AND is_active = 1", (int(user_id),)) as cursor:
            active_seller = await cursor.fetchone()
        if active_seller:
            await db.rollback()
            return False
        async with db.execute("SELECT status FROM market_seller_requests WHERE user_id = ?", (int(user_id),)) as cursor:
            row = await cursor.fetchone()
        if row and str(row["status"]) in {"pending", "approved"}:
            await db.rollback()
            return False
        now = utcnow()
        await db.execute(
            """
            INSERT INTO market_seller_requests (user_id, status, application_text, requested_at, decided_at, decided_by)
            VALUES (?, 'pending', ?, ?, NULL, NULL)
            ON CONFLICT(user_id) DO UPDATE SET
                status = 'pending', application_text = excluded.application_text,
                requested_at = excluded.requested_at, decided_at = NULL, decided_by = NULL
            """,
            (int(user_id), str(application_text or "").strip(), now),
        )
        await db.commit()
        return True


async def decide_market_seller_access(user_id: int, approved: bool, decided_by: int) -> bool:
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute("SELECT status FROM market_seller_requests WHERE user_id = ?", (int(user_id),)) as cursor:
            row = await cursor.fetchone()
        if not row or str(row["status"]) != "pending":
            await db.rollback()
            return False
        await db.execute(
            "UPDATE market_seller_requests SET status = ?, decided_at = ?, decided_by = ? WHERE user_id = ?",
            ("approved" if approved else "rejected", utcnow(), int(decided_by), int(user_id)),
        )
        await db.commit()
        return True

async def get_market_seller(seller_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT ms.*, u.username, u.first_name,
                   COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id AND mr.review_id IN (SELECT MAX(review_id) FROM market_reviews WHERE seller_id = ms.seller_id GROUP BY user_id, seller_id, batch_id)), 0) AS rating_avg,
                   COALESCE((SELECT COUNT(DISTINCT CAST(mr.user_id AS TEXT) || ':' || CAST(mr.seller_id AS TEXT) || ':' || mr.batch_id) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id), 0) AS review_count
            FROM market_sellers ms
            LEFT JOIN users u ON u.user_id = ms.seller_id
            WHERE ms.seller_id = ?
            """,
            (int(seller_id),),
        ) as cursor:
            return await cursor.fetchone()

async def get_market_seller_by_public_id(public_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT ms.*, u.username, u.first_name,
                   COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id AND mr.review_id IN (SELECT MAX(review_id) FROM market_reviews WHERE seller_id = ms.seller_id GROUP BY user_id, seller_id, batch_id)), 0) AS rating_avg,
                   COALESCE((SELECT COUNT(DISTINCT CAST(mr.user_id AS TEXT) || ':' || CAST(mr.seller_id AS TEXT) || ':' || mr.batch_id) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id), 0) AS review_count
            FROM market_sellers ms
            LEFT JOIN users u ON u.user_id = ms.seller_id
            WHERE ms.public_id = ? AND ms.deleted_at IS NULL
            """,
            (int(public_id),),
        ) as cursor:
            return await cursor.fetchone()


async def list_market_sellers(*, include_inactive: bool = True):
    query = """
        SELECT ms.*, u.username, u.first_name,
               COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id AND mr.review_id IN (SELECT MAX(review_id) FROM market_reviews WHERE seller_id = ms.seller_id GROUP BY user_id, seller_id, batch_id)), 0) AS rating_avg,
               COALESCE((SELECT COUNT(DISTINCT CAST(mr.user_id AS TEXT) || ':' || CAST(mr.seller_id AS TEXT) || ':' || mr.batch_id) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id), 0) AS review_count
        FROM market_sellers ms
        LEFT JOIN users u ON u.user_id = ms.seller_id
    """
    clauses = ["ms.deleted_at IS NULL"]
    if not include_inactive:
        clauses.append("ms.is_active = 1")
    query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY ms.is_active DESC, rating_avg DESC, review_count DESC, ms.granted_at DESC, ms.seller_id DESC"
    async with get_db_conn() as db:
        async with db.execute(query) as cursor:
            return await cursor.fetchall()


async def add_market_country(name: str, created_by: int, phone_country_code: str = "", icon_custom_emoji_id: str | None = None, icon_text: str | None = None) -> int:
    normalized = " ".join((name or "").strip().split())
    if len(normalized) < 2:
        raise ValueError("Название страны слишком короткое.")
    phone_code = str(phone_country_code or "").strip().casefold()
    async with get_db_conn() as db:
        now = utcnow()
        async with db.execute(
            "SELECT country_id, is_active FROM market_countries WHERE name = ?",
            (normalized,),
        ) as cursor:
            existing = await cursor.fetchone()
        if existing:
            country_id = int(existing["country_id"])
            if int(existing["is_active"] or 0):
                raise ValueError("Страна уже есть в маркете.")
            await db.execute(
                """
                UPDATE market_countries
                SET is_active = 1, created_by = ?, created_at = ?, icon_custom_emoji_id = ?, icon_text = ?, phone_country_code = ?
                WHERE country_id = ?
                """,
                (int(created_by), now, str(icon_custom_emoji_id or "") or None, str(icon_text or "") or None, phone_code, country_id),
            )
        else:
            async with db.execute(
                """
                INSERT INTO market_countries (name, icon_custom_emoji_id, icon_text, phone_country_code, is_active, created_by, created_at)
                VALUES (?, ?, ?, ?, 1, ?, ?)
                RETURNING country_id
                """,
                (normalized, str(icon_custom_emoji_id or "") or None, str(icon_text or "") or None, phone_code, int(created_by), now),
            ) as cursor:
                row = await cursor.fetchone()
                country_id = int(row["country_id"])
        await db.commit()
        return country_id


async def update_market_country(country_id: int, name: str, icon_custom_emoji_id: str | None, icon_text: str | None, phone_country_code: str | None = None) -> bool:
    normalized = " ".join((name or "").strip().split())
    if len(normalized) < 2:
        raise ValueError("Название страны слишком короткое.")
    async with get_db_conn() as db:
        try:
            if phone_country_code is None:
                cursor = await db.execute(
                    "UPDATE market_countries SET name = ?, icon_custom_emoji_id = ?, icon_text = ? WHERE country_id = ? AND is_active = 1",
                    (normalized, str(icon_custom_emoji_id or "") or None, str(icon_text or "") or None, int(country_id)),
                )
            else:
                cursor = await db.execute(
                    "UPDATE market_countries SET name = ?, icon_custom_emoji_id = ?, icon_text = ?, phone_country_code = ? WHERE country_id = ? AND is_active = 1",
                    (normalized, str(icon_custom_emoji_id or "") or None, str(icon_text or "") or None, str(phone_country_code or "").strip().casefold(), int(country_id)),
                )
        except aiosqlite.IntegrityError as exc:
            raise ValueError("Страна с таким названием уже есть в маркете.") from exc
        await db.commit()
        return cursor.rowcount > 0

async def list_market_countries(*, include_inactive: bool = False):
    query = "SELECT * FROM market_countries"
    if not include_inactive:
        query += " WHERE is_active = 1"
    query += " ORDER BY created_at ASC, country_id ASC"
    async with get_db_conn() as db:
        async with db.execute(query) as cursor:
            return await cursor.fetchall()


async def get_market_country(country_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT * FROM market_countries WHERE country_id = ? AND is_active = 1",
            (int(country_id),),
        ) as cursor:
            return await cursor.fetchone()


async def search_market_sellers(query: str, *, limit: int = 20):
    raw = " ".join(str(query or "").strip().split())
    if not raw:
        return []
    needle = raw.lstrip("@")
    like = f"%{needle.casefold()}%"
    public_id = None
    seller_id = None
    if needle.isdigit():
        value = int(needle)
        if 1000 <= value <= 9999:
            public_id = value
        seller_id = value
    clauses = [
        "LOWER(COALESCE(ms.seller_name, '')) LIKE ?",
        "LOWER(COALESCE(ms.display_name, '')) LIKE ?",
        "LOWER(COALESCE(u.username, '')) LIKE ?",
        "LOWER(COALESCE(u.first_name, '')) LIKE ?",
    ]
    params: list[object] = [like, like, like, like]
    if public_id is not None:
        clauses.append("ms.public_id = ?")
        params.append(public_id)
    if seller_id is not None:
        clauses.append("ms.seller_id = ?")
        params.append(seller_id)
    params.append(max(1, int(limit)))
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT ms.*, u.username, u.first_name,
                   COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id), 0) AS rating_avg,
                   COALESCE((SELECT COUNT(*) FROM market_reviews mr WHERE mr.seller_id = ms.seller_id), 0) AS review_count
            FROM market_sellers ms
            LEFT JOIN users u ON u.user_id = ms.seller_id
            WHERE ms.deleted_at IS NULL AND ({' OR '.join(clauses)})
            ORDER BY ms.is_active DESC, ms.public_id ASC, ms.seller_id ASC
            LIMIT ?
            """,
            tuple(params),
        ) as cursor:
            return await cursor.fetchall()

async def get_market_seller_stats(seller_id: int) -> dict[str, object]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                COUNT(*) AS total_products,
                SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS available_count,
                SUM(CASE WHEN status = 'sold' THEN 1 ELSE 0 END) AS sold_count,
                COALESCE(SUM(CASE WHEN status = 'available' THEN price ELSE 0 END), 0) AS available_value,
                COALESCE(SUM(CASE WHEN status = 'sold' THEN COALESCE(sold_price, price) ELSE 0 END), 0) AS sold_value,
                COALESCE(AVG(CASE WHEN status = 'available' THEN price END), 0) AS average_available_price,
                COUNT(DISTINCT CASE WHEN status = 'available' THEN country_id END) AS active_country_count,
                MAX(sold_at) AS last_sold_at
            FROM market_products
            WHERE seller_id = ?
            """,
            (int(seller_id),),
        ) as cursor:
            product_row = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                COUNT(*) AS hold_count,
                COALESCE(SUM(CASE WHEN released_at IS NULL THEN MAX(0, COALESCE(seller_amount, price) - COALESCE(seller_released_amount, 0)) ELSE 0 END), 0) AS hold_value,
                COALESCE(SUM(COALESCE(seller_released_amount, 0)), 0) AS released_value
            FROM market_purchases
            WHERE seller_id = ?
            """,
            (int(seller_id),),
        ) as cursor:
            purchase_row = await cursor.fetchone()
    return {
        "total_products": int(product_row["total_products"] or 0) if product_row else 0,
        "available_count": int(product_row["available_count"] or 0) if product_row else 0,
        "sold_count": int(product_row["sold_count"] or 0) if product_row else 0,
        "available_value": float(product_row["available_value"] or 0.0) if product_row else 0.0,
        "sold_value": float(product_row["sold_value"] or 0.0) if product_row else 0.0,
        "average_available_price": float(product_row["average_available_price"] or 0.0) if product_row else 0.0,
        "active_country_count": int(product_row["active_country_count"] or 0) if product_row else 0,
        "last_sold_at": str(product_row["last_sold_at"] or "") if product_row else "",
        "hold_count": int(purchase_row["hold_count"] or 0) if purchase_row else 0,
        "hold_value": float(purchase_row["hold_value"] or 0.0) if purchase_row else 0.0,
        "released_value": float(purchase_row["released_value"] or 0.0) if purchase_row else 0.0,
    }

async def get_market_admin_stats(period: str = "all") -> dict[str, object]:
    """Return marketplace dashboard figures for a selected sales period."""
    period = (period or "all").strip().lower()
    if period not in {"today", "week", "month", "all"}:
        raise ValueError("invalid_stats_period")
    start_at = end_at = None
    if period != "all":
        start_at, end_at = _sales_period_boundaries()[period]
    purchase_filter = ""
    purchase_params: tuple[str, ...] = ()
    if start_at is not None and end_at is not None:
        purchase_filter = " WHERE created_at >= ? AND created_at <= ?"
        purchase_params = (start_at, end_at)

    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                COUNT(*) AS sellers_total,
                SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS sellers_active
            FROM market_sellers
            WHERE deleted_at IS NULL
            """
        ) as cursor:
            seller_row = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                COUNT(*) AS countries_total,
                SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) AS countries_active
            FROM market_countries
            """
        ) as cursor:
            country_row = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                COUNT(*) AS products_total,
                SUM(CASE WHEN status = 'available' THEN 1 ELSE 0 END) AS available_count,
                SUM(CASE WHEN status = 'withdrawn' THEN 1 ELSE 0 END) AS withdrawn_count,
                COALESCE(SUM(CASE WHEN status = 'available' THEN price ELSE 0 END), 0) AS available_value
            FROM market_products
            """
        ) as cursor:
            product_row = await cursor.fetchone()
        async with db.execute(
            """
            SELECT
                COUNT(*) AS purchases_total,
                COUNT(DISTINCT user_id) AS buyers_total,
                COALESCE(SUM(price), 0) AS sold_value,
                COALESCE(SUM(owner_fee), 0) AS owner_fee_total,
                COALESCE(SUM(CASE WHEN released_at IS NULL THEN owner_fee ELSE 0 END), 0) AS owner_fee_hold,
                COALESCE(SUM(CASE WHEN released_at IS NOT NULL THEN owner_fee ELSE 0 END), 0) AS owner_fee_released,
                COALESCE(SUM(CASE WHEN released_at IS NULL THEN MAX(0, COALESCE(seller_amount, price) - COALESCE(seller_released_amount, 0)) ELSE 0 END), 0) AS seller_hold_value
            FROM market_purchases
            """ + purchase_filter,
            purchase_params,
        ) as cursor:
            purchase_row = await cursor.fetchone()
        async with db.execute("SELECT COUNT(*) AS total FROM market_cart_items") as cursor:
            cart_row = await cursor.fetchone()
    return {
        "period": period,
        "sellers_total": int(seller_row["sellers_total"] or 0) if seller_row else 0,
        "sellers_active": int(seller_row["sellers_active"] or 0) if seller_row else 0,
        "countries_total": int(country_row["countries_total"] or 0) if country_row else 0,
        "countries_active": int(country_row["countries_active"] or 0) if country_row else 0,
        "products_total": int(product_row["products_total"] or 0) if product_row else 0,
        "available_count": int(product_row["available_count"] or 0) if product_row else 0,
        "withdrawn_count": int(product_row["withdrawn_count"] or 0) if product_row else 0,
        "available_value": float(product_row["available_value"] or 0.0) if product_row else 0.0,
        "purchases_total": int(purchase_row["purchases_total"] or 0) if purchase_row else 0,
        "buyers_total": int(purchase_row["buyers_total"] or 0) if purchase_row else 0,
        "sold_value": float(purchase_row["sold_value"] or 0.0) if purchase_row else 0.0,
        "owner_fee_total": float(purchase_row["owner_fee_total"] or 0.0) if purchase_row else 0.0,
        "owner_fee_hold": float(purchase_row["owner_fee_hold"] or 0.0) if purchase_row else 0.0,
        "owner_fee_released": float(purchase_row["owner_fee_released"] or 0.0) if purchase_row else 0.0,
        "seller_hold_value": float(purchase_row["seller_hold_value"] or 0.0) if purchase_row else 0.0,
        "cart_count": int(cart_row["total"] or 0) if cart_row else 0,
    }


async def create_market_product(
    *,
    seller_id: int,
    country_id: int,
    department_id: int | None = None,
    session_path: str,
    json_path: str,
    phone: str = "",
    price: float = 0.0,
    telegram_id: int | None = None,
    username: str = "",
    first_name: str = "",
    twofa_password: str = "",
) -> int:
    async with get_db_conn() as db:
        async with db.execute(
            "SELECT 1 FROM market_sellers WHERE seller_id = ? AND is_active = 1",
            (int(seller_id),),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise ValueError("Нет доступа селлера к маркету.")
        if department_id is not None:
            async with db.execute(
                """
                SELECT country_id, price
                FROM market_departments
                WHERE department_id = ? AND seller_id = ? AND is_active = 1
                """,
                (int(department_id), int(seller_id)),
            ) as cursor:
                department = await cursor.fetchone()
            if department is None:
                raise ValueError("Отдел маркета не найден.")
            country_id = int(department["country_id"])
            if float(price or 0) <= 0:
                price = float(department["price"] or 0)
        async with db.execute(
            "SELECT 1 FROM market_countries WHERE country_id = ? AND is_active = 1",
            (int(country_id),),
        ) as cursor:
            if await cursor.fetchone() is None:
                raise ValueError("Страна маркета не найдена.")
        if department_id is None:
            async with db.execute(
                """
                SELECT department_id, price
                FROM market_departments
                WHERE seller_id = ? AND country_id = ? AND is_active = 1
                ORDER BY department_id ASC
                LIMIT 1
                """,
                (int(seller_id), int(country_id)),
            ) as cursor:
                department = await cursor.fetchone()
            if department is None:
                now = utcnow()
                cursor = await db.execute(
                    """
                    INSERT INTO market_departments (seller_id, country_id, title, description, price, is_active, created_at, updated_at)
                    VALUES (?, ?, 'Отдел маркета', '', ?, 1, ?, ?)
                    """,
                    (int(seller_id), int(country_id), float(price or 0), now, now),
                )
                department_id = int(cursor.lastrowid)
            else:
                department_id = int(department["department_id"])
                if float(price or 0) <= 0:
                    price = float(department["price"] or 0)
        async with db.execute(
            """
            INSERT INTO market_products (
                seller_id, country_id, department_id, session_path, json_path, phone,
                price, telegram_id, username, first_name, twofa_password, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'available', ?)
            RETURNING product_id
            """,
            (
                int(seller_id), int(country_id), int(department_id), str(session_path), str(json_path), str(phone or ""),
                float(price), int(telegram_id) if telegram_id else None, str(username or ""), str(first_name or ""), str(twofa_password or ""), utcnow(),
            ),
        ) as cursor:
            row = await cursor.fetchone()
            await db.commit()
            return int(row["product_id"])
async def update_market_product_info(
    product_id: int,
    *,
    phone: str,
    telegram_id: int | None,
    username: str,
    first_name: str,
) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute(
            """
            UPDATE market_products
            SET phone = ?, telegram_id = ?, username = ?, first_name = ?
            WHERE product_id = ? AND status = 'available'
            """,
            (str(phone or ""), int(telegram_id) if telegram_id else None, str(username or ""), str(first_name or ""), int(product_id)),
        )
        await db.commit()
        return bool(cursor.rowcount)

async def update_market_seller_available_prices(seller_id: int, price: float) -> int:
    value = float(price)
    if value <= 0:
        raise ValueError("invalid_market_price")
    async with get_db_conn() as db:
        cursor = await db.execute(
            "UPDATE market_products SET price = ? WHERE seller_id = ? AND status = 'available' AND department_id IS NULL",
            (value, int(seller_id)),
        )
        updated = int(cursor.rowcount or 0)
        await db.execute(
            "UPDATE market_sellers SET listing_price = ? WHERE seller_id = ?",
            (value, int(seller_id)),
        )
        await db.commit()
        return updated

async def count_market_products(*, seller_id: int | None = None, country_id: int | None = None, department_id: int | None = None, status: str = "available") -> int:
    clauses = ["status = ?"]
    params: list[object] = [str(status)]
    if seller_id is not None:
        clauses.append("seller_id = ?")
        params.append(int(seller_id))
    if country_id is not None:
        clauses.append("country_id = ?")
        params.append(int(country_id))
    if department_id is not None:
        clauses.append("department_id = ?")
        params.append(int(department_id))
    async with get_db_conn() as db:
        async with db.execute(f"SELECT COUNT(*) AS total FROM market_products WHERE {' AND '.join(clauses)}", tuple(params)) as cursor:
            row = await cursor.fetchone()
            return int(row["total"] or 0)

async def list_market_products(
    *,
    seller_id: int | None = None,
    country_id: int | None = None,
    department_id: int | None = None,
    status: str | None = "available",
    limit: int = 10,
    offset: int = 0,
):
    clauses: list[str] = []
    params: list[object] = []
    if status is not None:
        clauses.append("mp.status = ?")
        params.append(str(status))
    if seller_id is not None:
        clauses.append("mp.seller_id = ?")
        params.append(int(seller_id))
    if country_id is not None:
        clauses.append("mp.country_id = ?")
        params.append(int(country_id))
    if department_id is not None:
        clauses.append("mp.department_id = ?")
        params.append(int(department_id))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.extend((max(1, int(limit)), max(0, int(offset))))
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT mp.*, mc.name AS country_name, md.title AS department_title
            FROM market_products mp
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_departments md ON md.department_id = mp.department_id
            {where}
            ORDER BY mp.product_id DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params),
        ) as cursor:
            return await cursor.fetchall()


async def withdraw_market_products(seller_id: int, product_id: int | None = None, department_id: int | None = None) -> list[dict[str, object]]:
    clauses = ["seller_id = ?", "status = 'available'"]
    params: list[object] = [int(seller_id)]
    if product_id is not None:
        clauses.append("product_id = ?")
        params.append(int(product_id))
    if department_id is not None:
        clauses.append("department_id = ?")
        params.append(int(department_id))
    where = " AND ".join(clauses)
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        async with db.execute(
            f"""
            SELECT mp.*, mc.name AS country_name, md.title AS department_title
            FROM market_products mp
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_departments md ON md.department_id = mp.department_id
            WHERE {where}
            ORDER BY mp.product_id ASC
            """,
            tuple(params),
        ) as cursor:
            rows = await cursor.fetchall()
        if not rows:
            return []
        product_ids = [int(row["product_id"]) for row in rows]
        placeholders = ", ".join("?" for _ in product_ids)
        await db.execute(
            f"UPDATE market_products SET status = 'withdrawn' WHERE product_id IN ({placeholders}) AND status = 'available'",
            tuple(product_ids),
        )
        await db.execute(
            f"DELETE FROM market_cart_items WHERE product_id IN ({placeholders})",
            tuple(product_ids),
        )
        await db.commit()
        return [dict(row) for row in rows]


async def restore_withdrawn_market_products(seller_id: int, product_ids: list[int]) -> None:
    ids = [int(product_id) for product_id in product_ids]
    if not ids:
        return
    placeholders = ", ".join("?" for _ in ids)
    async with get_db_conn() as db:
        await db.execute(
            f"UPDATE market_products SET status = 'available' WHERE seller_id = ? AND status = 'withdrawn' AND product_id IN ({placeholders})",
            (int(seller_id), *ids),
        )
        await db.commit()
async def list_market_country_counts(*, seller_id: int | None = None):
    params: list[object] = []
    seller_clause = ""
    if seller_id is not None:
        seller_clause = "AND mp.seller_id = ?"
        params.append(int(seller_id))
    async with get_db_conn() as db:
        async with db.execute(
            f"""
            SELECT mc.*, COUNT(mp.product_id) AS available_count
            FROM market_countries mc
            LEFT JOIN market_products mp
                ON mp.country_id = mc.country_id
               AND mp.status = 'available'
               {seller_clause}
            WHERE mc.is_active = 1
            GROUP BY mc.country_id
            ORDER BY mc.created_at ASC, mc.country_id ASC
            """,
            tuple(params),
        ) as cursor:
            return await cursor.fetchall()

async def list_market_sellers_for_country(country_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT md.department_id, md.seller_id, md.country_id,
                   md.title AS display_name, md.title AS department_title,
                   md.description AS profile_note, md.price AS listing_price,
                   ms.public_id, ms.seller_name AS seller_custom_name, ms.commission_percent,
                   u.username, u.first_name,
                   COUNT(mp.product_id) AS available_count,
                   COALESCE(MIN(mp.price), md.price, 0) AS min_price,
                   COALESCE(AVG(mp.price), md.price, 0) AS average_price,
                   COALESCE(MAX(mp.price), md.price, 0) AS max_price,
                   COALESCE((SELECT AVG(mr.rating) FROM market_reviews mr WHERE mr.seller_id = md.seller_id AND mr.review_id IN (SELECT MAX(review_id) FROM market_reviews WHERE seller_id = md.seller_id GROUP BY user_id, seller_id, batch_id)), 0) AS rating_avg,
                   COALESCE((SELECT COUNT(DISTINCT CAST(mr.user_id AS TEXT) || ':' || CAST(mr.seller_id AS TEXT) || ':' || mr.batch_id) FROM market_reviews mr WHERE mr.seller_id = md.seller_id), 0) AS review_count
            FROM market_departments md
            JOIN market_sellers ms ON ms.seller_id = md.seller_id
            LEFT JOIN users u ON u.user_id = md.seller_id
            JOIN market_products mp
              ON mp.department_id = md.department_id
             AND mp.status = 'available'
            WHERE md.country_id = ?
              AND md.is_active = 1
              AND ms.is_active = 1
              AND ms.deleted_at IS NULL
            GROUP BY md.department_id
            ORDER BY rating_avg DESC, review_count DESC, available_count DESC, md.department_id DESC
            """,
            (int(country_id),),
        ) as cursor:
            return await cursor.fetchall()
async def get_market_department_cart_capacity(user_id: int, department_id: int, country_id: int | None = None) -> dict[str, float | int]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT
                COUNT(mp.product_id) AS stock_count,
                COALESCE(SUM(CASE WHEN mp.product_id IS NOT NULL AND user_cart.cart_item_id IS NOT NULL THEN 1 ELSE 0 END), 0) AS in_cart_count,
                COALESCE(SUM(CASE WHEN mp.product_id IS NOT NULL AND user_cart.cart_item_id IS NULL THEN 1 ELSE 0 END), 0) AS free_count,
                COALESCE(MIN(mp.price), md.price, 0) AS min_price,
                COALESCE(AVG(mp.price), md.price, 0) AS average_price
            FROM market_departments md
            JOIN market_sellers ms ON ms.seller_id = md.seller_id
            JOIN market_countries mc ON mc.country_id = md.country_id
            LEFT JOIN market_products mp ON mp.department_id = md.department_id AND mp.status = 'available'
            LEFT JOIN market_cart_items user_cart ON user_cart.product_id = mp.product_id AND user_cart.user_id = ?
            WHERE md.department_id = ?
              AND md.is_active = 1
              AND ms.is_active = 1
              AND ms.deleted_at IS NULL
              AND mc.is_active = 1
            """,
            (int(user_id), int(department_id)),
        ) as cursor:
            row = await cursor.fetchone()
    return {
        "stock_count": int(row["stock_count"] or 0) if row else 0,
        "in_cart_count": int(row["in_cart_count"] or 0) if row else 0,
        "free_count": int(row["free_count"] or 0) if row else 0,
        "min_price": float(row["min_price"] or 0.0) if row else 0.0,
        "average_price": float(row["average_price"] or 0.0) if row else 0.0,
    }

async def get_available_market_department_product(user_id: int, department_id: int, country_id: int | None = None):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT mp.*
            FROM market_products mp
            JOIN market_departments md ON md.department_id = mp.department_id
            JOIN market_sellers ms ON ms.seller_id = mp.seller_id
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_cart_items c ON c.product_id = mp.product_id AND c.user_id = ?
            WHERE mp.department_id = ?
              AND mp.status = 'available'
              AND c.product_id IS NULL
              AND md.is_active = 1
              AND ms.is_active = 1
              AND ms.deleted_at IS NULL
              AND mc.is_active = 1
            ORDER BY mp.product_id DESC
            LIMIT 1
            """,
            (int(user_id), int(department_id)),
        ) as cursor:
            return await cursor.fetchone()
async def get_market_product(product_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT mp.*, mc.name AS country_name, md.title AS department_title, md.description AS department_description, md.price AS department_price, ms.seller_name AS seller_custom_name, COALESCE(ms.commission_percent, 0) AS seller_commission_percent, u.username AS seller_username, u.first_name AS seller_first_name
            FROM market_products mp
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_departments md ON md.department_id = mp.department_id
            LEFT JOIN market_sellers ms ON ms.seller_id = mp.seller_id
            LEFT JOIN users u ON u.user_id = mp.seller_id
            WHERE mp.product_id = ?
            """,
            (int(product_id),),
        ) as cursor:
            return await cursor.fetchone()


async def add_market_product_to_cart(user_id: int, product_id: int) -> tuple[bool, str]:
    async with get_db_conn() as db:
        async with db.execute("SELECT status FROM market_products WHERE product_id = ?", (int(product_id),)) as cursor:
            product = await cursor.fetchone()
        if not product:
            return False, "not_found"
        if product["status"] != "available":
            return False, "not_available"
        try:
            await db.execute(
                "INSERT INTO market_cart_items (user_id, product_id, added_at) VALUES (?, ?, ?)",
                (int(user_id), int(product_id), utcnow()),
            )
            await db.commit()
            return True, "ok"
        except aiosqlite.IntegrityError:
            return False, "already_in_cart"


async def list_market_cart_items(user_id: int) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT c.cart_item_id, c.added_at AS cart_added_at, mp.*, mc.name AS country_name, COALESCE(ms.commission_percent, 0) AS seller_commission_percent
            FROM market_cart_items c
            JOIN market_products mp ON mp.product_id = c.product_id
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_sellers ms ON ms.seller_id = mp.seller_id
            WHERE c.user_id = ?
            ORDER BY c.cart_item_id DESC
            """,
            (int(user_id),),
        ) as cursor:
            return await cursor.fetchall()


async def remove_market_product_from_cart(user_id: int, product_id: int) -> bool:
    async with get_db_conn() as db:
        cursor = await db.execute("DELETE FROM market_cart_items WHERE user_id = ? AND product_id = ?", (int(user_id), int(product_id)))
        await db.commit()
        return bool(cursor.rowcount)


async def purchase_market_cart(user_id: int, *, owner_id: int = 0) -> PurchaseResult:
    async with get_db_conn() as db:
        try:
            await db.execute("BEGIN IMMEDIATE")
        except aiosqlite.OperationalError as exc:
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                logger.warning("Market checkout DB busy before transaction | user=%s | error=%s", user_id, exc)
                return PurchaseResult(False, "db_busy", 0.0)
            raise
        async with db.execute("SELECT balance FROM users WHERE user_id = ?", (int(user_id),)) as cursor:
            user = await cursor.fetchone()
        if not user:
            await db.rollback()
            return PurchaseResult(False, "user_not_found", 0.0)
        async with db.execute(
            """
            SELECT mp.*, mc.name AS country_name, COALESCE(ms.commission_percent, 0) AS seller_commission_percent,
                   ms.is_active AS seller_is_active
            FROM market_cart_items c
            JOIN market_products mp ON mp.product_id = c.product_id
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN market_sellers ms ON ms.seller_id = mp.seller_id
            WHERE c.user_id = ?
            ORDER BY c.cart_item_id ASC
            """,
            (int(user_id),),
        ) as cursor:
            products = await cursor.fetchall()
        if not products:
            await db.rollback()
            return PurchaseResult(False, "cart_empty", float(user["balance"]))
        unavailable_ids = [
            int(product["product_id"])
            for product in products
            if product["status"] != "available" or not bool(product["seller_is_active"])
        ]
        if unavailable_ids:
            placeholders = ", ".join("?" for _ in unavailable_ids)
            await db.execute(
                f"DELETE FROM market_cart_items WHERE user_id = ? AND product_id IN ({placeholders})",
                (int(user_id), *unavailable_ids),
            )
            await db.commit()
            return PurchaseResult(False, "not_available", float(user["balance"]), unavailable_ids=unavailable_ids)
        buyer_prices = []
        for product in products:
            seller_price = normalize_money(float(product["price"] or 0.0))
            commission_percent = max(0.0, min(float(product["seller_commission_percent"] or 0.0), 100.0))
            owner_fee = normalize_money(seller_price * commission_percent / 100.0)
            buyer_prices.append(normalize_money(seller_price + owner_fee))
        total = normalize_money(sum(buyer_prices))
        balance = float(user["balance"])
        if balance + MONEY_EPSILON < total:
            await db.rollback()
            return PurchaseResult(False, "insufficient_funds", balance, total=total, subtotal=total)
        now = utcnow()
        hold_until = (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat(timespec="seconds")
        batch_id = uuid.uuid4().hex
        new_balance = normalize_money(balance - total)
        await db.execute("UPDATE users SET balance = ?, last_seen_at = ? WHERE user_id = ?", (new_balance, now, int(user_id)))
        await db.execute(
            "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'market_purchase', ?, NULL, ?)",
            (int(user_id), -total, f"Покупка маркета: {', '.join(str(int(p['product_id'])) for p in products)}", now),
        )
        delivered: list[dict[str, object]] = []
        for product in products:
            product_id = int(product["product_id"])
            seller_id = int(product["seller_id"])
            seller_price = normalize_money(float(product["price"] or 0.0))
            commission_percent = max(0.0, min(float(product["seller_commission_percent"] or 0.0), 100.0))
            owner_fee = normalize_money(seller_price * commission_percent / 100.0)
            price = normalize_money(seller_price + owner_fee)
            seller_amount = seller_price
            await db.execute(
                "UPDATE market_products SET status = 'sold', sold_to = ?, sold_at = ?, sold_price = ? WHERE product_id = ? AND status = 'available'",
                (int(user_id), now, price, product_id),
            )
            await db.execute(
                "INSERT INTO market_purchases (user_id, seller_id, product_id, price, seller_amount, owner_fee, commission_percent, batch_id, hold_until, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (int(user_id), seller_id, product_id, price, seller_amount, owner_fee, commission_percent, batch_id, hold_until, now),
            )
            async with db.execute("SELECT sales_hold FROM users WHERE user_id = ?", (seller_id,)) as cursor:
                seller = await cursor.fetchone()
            if seller is None:
                await db.execute("INSERT INTO users (user_id, username, first_name, balance, sales_balance, sales_hold, joined_at, last_seen_at) VALUES (?, '', '', 0, 0, ?, ?, ?)", (seller_id, seller_amount, now, now))
            else:
                new_hold = normalize_money(float(seller["sales_hold"] or 0.0) + seller_amount)
                await db.execute("UPDATE users SET sales_hold = ?, last_seen_at = ? WHERE user_id = ?", (new_hold, now, seller_id))
            await db.execute("INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'market_sales_hold', ?, ?, ?)", (seller_id, seller_amount, f"Market sale #{product_id}; hold until {hold_until}; fee on top {owner_fee:g} ({commission_percent:g}%)", int(user_id), now))
            delivered.append(dict(product))
        # Keep stale copies in other buyers' carts until they try to pay.  This
        # lets that buyer receive the same clear "already bought" result as in
        # the regular shop, then removes only the unavailable positions.
        await db.execute("DELETE FROM market_cart_items WHERE user_id = ?", (int(user_id),))
        await db.commit()
        return PurchaseResult(True, "ok", new_balance, product_ids=[int(p["product_id"]) for p in products], products=delivered, total=total, batch_id=batch_id, subtotal=total)


async def list_user_market_purchase_groups(user_id: int) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            WITH grouped AS (
                SELECT *, COALESCE(NULLIF(batch_id, ''), CAST(purchase_id AS TEXT)) AS group_id
                FROM market_purchases
                WHERE user_id = ?
            )
            SELECT
                grouped.group_id,
                COUNT(*) AS items_count,
                COALESCE(SUM(grouped.price), 0) AS total_price,
                MIN(grouped.created_at) AS created_at,
                MAX(grouped.purchase_id) AS last_purchase_id,
                (
                    SELECT mp.phone
                    FROM grouped g2
                    JOIN market_products mp ON mp.product_id = g2.product_id
                    WHERE g2.group_id = grouped.group_id
                    ORDER BY g2.purchase_id ASC
                    LIMIT 1
                ) AS first_phone,
                (
                    SELECT mc.name
                    FROM grouped g2
                    JOIN market_products mp ON mp.product_id = g2.product_id
                    JOIN market_countries mc ON mc.country_id = mp.country_id
                    WHERE g2.group_id = grouped.group_id
                    ORDER BY g2.purchase_id ASC
                    LIMIT 1
                ) AS first_country
            FROM grouped
            GROUP BY grouped.group_id
            ORDER BY last_purchase_id DESC
            """,
            (int(user_id),),
        ) as cursor:
            return await cursor.fetchall()


async def list_user_market_batch_purchases(user_id: int, batch_id: str) -> list:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT mpur.*, mp.session_path, mp.json_path, mp.phone, mp.telegram_id, mp.username,
                   mp.first_name, mp.twofa_password, mp.status, mc.name AS country_name,
                   ms.public_id AS seller_public_id, ms.display_name AS seller_display_name, ms.seller_name AS seller_custom_name,
                   ms.profile_note AS seller_profile_note,
                   su.username AS seller_username, su.first_name AS seller_first_name,
                   mr.rating AS review_rating, mr.created_at AS review_created_at
            FROM market_purchases mpur
            JOIN market_products mp ON mp.product_id = mpur.product_id
            JOIN market_countries mc ON mc.country_id = mp.country_id
            LEFT JOIN users su ON su.user_id = mpur.seller_id
            LEFT JOIN market_sellers ms ON ms.seller_id = mpur.seller_id
            LEFT JOIN market_reviews mr ON mr.user_id = mpur.user_id AND mr.seller_id = mpur.seller_id AND mr.batch_id = COALESCE(NULLIF(mpur.batch_id, ''), CAST(mpur.purchase_id AS TEXT))
            WHERE mpur.user_id = ?
              AND COALESCE(NULLIF(mpur.batch_id, ''), CAST(mpur.purchase_id AS TEXT)) = ?
            ORDER BY mpur.purchase_id ASC
            """,
            (int(user_id), str(batch_id)),
        ) as cursor:
            return await cursor.fetchall()


async def get_user_market_purchase(user_id: int, purchase_id: int):
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT mpur.*, mp.session_path, mp.json_path, mp.phone, mp.telegram_id, mp.username,
                   mp.first_name, mp.twofa_password, mp.status, mp.price AS product_price, mc.name AS country_name,
                   ms.public_id AS seller_public_id, ms.display_name AS seller_display_name, ms.seller_name AS seller_custom_name,
                   ms.profile_note AS seller_profile_note, su.username AS seller_username,
                   su.first_name AS seller_first_name, mr.rating AS review_rating
            FROM market_purchases mpur
            JOIN market_products mp ON mp.product_id = mpur.product_id
            JOIN market_countries mc ON mc.country_id = mp.country_id
            JOIN market_sellers ms ON ms.seller_id = mpur.seller_id
            LEFT JOIN users su ON su.user_id = mpur.seller_id
            LEFT JOIN market_reviews mr ON mr.user_id = mpur.user_id AND mr.seller_id = mpur.seller_id AND mr.batch_id = COALESCE(NULLIF(mpur.batch_id, ''), CAST(mpur.purchase_id AS TEXT))
            WHERE mpur.user_id = ? AND mpur.purchase_id = ?
            """,
            (int(user_id), int(purchase_id)),
        ) as cursor:
            return await cursor.fetchone()


async def mark_market_purchase_event(user_id: int, purchase_id: int, event: str) -> bool:
    columns = {
        "code": "code_fetched_at",
        "session": "session_downloaded_at",
        "tdata": "tdata_downloaded_at",
        "terminated": "session_terminated_at",
    }
    column = columns.get(str(event))
    if not column:
        raise ValueError("invalid_market_purchase_event")
    async with get_db_conn() as db:
        cursor = await db.execute(
            f"UPDATE market_purchases SET {column} = ? WHERE user_id = ? AND purchase_id = ?",
            (utcnow(), int(user_id), int(purchase_id)),
        )
        await db.commit()
        return cursor.rowcount > 0

async def get_market_seller_rating(seller_id: int) -> dict[str, float | int]:
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT COUNT(*) AS review_count, COALESCE(AVG(rating), 0) AS rating_avg
            FROM (
                SELECT mr.rating
                FROM market_reviews mr
                JOIN (
                    SELECT MAX(review_id) AS review_id
                    FROM market_reviews
                    WHERE seller_id = ?
                    GROUP BY user_id, seller_id, batch_id
                ) latest ON latest.review_id = mr.review_id
            )
            """,
            (int(seller_id),),
        ) as cursor:
            row = await cursor.fetchone()
    return {
        "review_count": int(row["review_count"] or 0) if row else 0,
        "rating_avg": float(row["rating_avg"] or 0.0) if row else 0.0,
    }


async def set_market_batch_seller_review(user_id: int, batch_id: str, seller_id: int, rating: int) -> dict[str, int | bool]:
    rating = int(rating)
    if rating < 1 or rating > 5:
        raise ValueError("invalid_rating")
    batch_id = str(batch_id)
    now = utcnow()
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute(
                """
                SELECT review_id
                FROM market_reviews
                WHERE user_id = ? AND seller_id = ? AND batch_id = ?
                LIMIT 1
                """,
                (int(user_id), int(seller_id), batch_id),
            ) as cursor:
                existing = await cursor.fetchone()
            if existing:
                await db.execute(
                    """
                    UPDATE market_reviews
                    SET rating = ?, created_at = ?
                    WHERE user_id = ? AND seller_id = ? AND batch_id = ?
                    """,
                    (rating, now, int(user_id), int(seller_id), batch_id),
                )
                await db.commit()
                return {"ok": True, "created": 0, "updated": 1, "already": 0}
            async with db.execute(
                """
                SELECT purchase_id
                FROM market_purchases
                WHERE user_id = ? AND seller_id = ?
                  AND COALESCE(NULLIF(batch_id, ''), CAST(purchase_id AS TEXT)) = ?
                ORDER BY purchase_id ASC
                LIMIT 1
                """,
                (int(user_id), int(seller_id), batch_id),
            ) as cursor:
                purchase = await cursor.fetchone()
            if not purchase:
                await db.rollback()
                return {"ok": False, "created": 0, "already": 0}
            try:
                await db.execute(
                    "INSERT INTO market_reviews (purchase_id, user_id, seller_id, batch_id, rating, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (int(purchase["purchase_id"]), int(user_id), int(seller_id), batch_id, rating, now),
                )
            except aiosqlite.IntegrityError:
                await db.rollback()
                return {"ok": False, "created": 0, "already": 1}
            await db.commit()
            return {"ok": True, "created": 1, "updated": 0, "already": 0}
        except Exception:
            await db.rollback()
            raise


async def list_due_market_review_reminders(*, limit: int = 30) -> list:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(timespec="seconds")
    async with get_db_conn() as db:
        async with db.execute(
            """
            SELECT mpur.user_id, mpur.seller_id, mpur.batch_id,
                   COUNT(*) AS items_count, MIN(mpur.created_at) AS created_at,
                   COALESCE(ms.seller_name, '') AS seller_custom_name,
                   COALESCE(u.first_name, '') AS seller_first_name,
                   COALESCE(u.username, '') AS seller_username
            FROM market_purchases mpur
            LEFT JOIN market_sellers ms ON ms.seller_id = mpur.seller_id
            LEFT JOIN users u ON u.user_id = mpur.seller_id
            LEFT JOIN market_reviews mr ON mr.user_id = mpur.user_id AND mr.seller_id = mpur.seller_id AND mr.batch_id = COALESCE(NULLIF(mpur.batch_id, ''), CAST(mpur.purchase_id AS TEXT))
            WHERE mpur.review_reminded_at IS NULL
              AND mpur.created_at <= ?
              AND mr.review_id IS NULL
            GROUP BY mpur.user_id, mpur.seller_id, mpur.batch_id
            ORDER BY MIN(mpur.created_at) ASC
            LIMIT ?
            """,
            (cutoff, max(1, int(limit))),
        ) as cursor:
            return await cursor.fetchall()


async def mark_market_review_reminder_sent(user_id: int, seller_id: int, batch_id: str) -> None:
    async with get_db_conn() as db:
        await db.execute(
            """
            UPDATE market_purchases
            SET review_reminded_at = ?
            WHERE user_id = ? AND seller_id = ?
              AND COALESCE(NULLIF(batch_id, ''), CAST(purchase_id AS TEXT)) = ?
              AND review_reminded_at IS NULL
            """,
            (utcnow(), int(user_id), int(seller_id), str(batch_id)),
        )
        await db.commit()


async def release_market_seller_hold_manual(seller_id: int, amount: float | None, *, actor_id: int | None = None) -> dict[str, float | int]:
    now = utcnow()
    requested = None if amount is None else normalize_money(float(amount or 0.0))
    if requested is not None and requested <= MONEY_EPSILON:
        raise ValueError("invalid_amount")
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute(
                "SELECT sales_hold, sales_balance FROM users WHERE user_id = ?",
                (int(seller_id),),
            ) as cursor:
                seller = await cursor.fetchone()
            if seller is None:
                raise ValueError("seller_not_found")
            current_hold = normalize_money(float(seller["sales_hold"] or 0.0))
            current_sales = normalize_money(float(seller["sales_balance"] or 0.0))
            async with db.execute(
                """
                SELECT purchase_id, product_id, COALESCE(seller_amount, price) AS seller_amount,
                       COALESCE(seller_released_amount, 0) AS seller_released_amount
                FROM market_purchases
                WHERE seller_id = ? AND released_at IS NULL
                  AND MAX(0, COALESCE(seller_amount, price) - COALESCE(seller_released_amount, 0)) > 0
                ORDER BY hold_until ASC, purchase_id ASC
                """,
                (int(seller_id),),
            ) as cursor:
                rows = await cursor.fetchall()
            market_hold = normalize_money(sum(max(0.0, float(row["seller_amount"] or 0.0) - float(row["seller_released_amount"] or 0.0)) for row in rows))
            target = market_hold if requested is None else min(requested, market_hold)
            if target <= MONEY_EPSILON:
                await db.rollback()
                return {"released": 0, "total": 0.0, "sales_balance": current_sales, "sales_hold": current_hold}
            remaining = target
            total = 0.0
            released_rows = 0
            for row in rows:
                if remaining <= MONEY_EPSILON:
                    break
                seller_amount = normalize_money(float(row["seller_amount"] or 0.0))
                already = normalize_money(float(row["seller_released_amount"] or 0.0))
                due = normalize_money(max(0.0, seller_amount - already))
                if due <= MONEY_EPSILON:
                    continue
                part = normalize_money(min(due, remaining))
                new_released = normalize_money(already + part)
                done = new_released + MONEY_EPSILON >= seller_amount
                await db.execute(
                    "UPDATE market_purchases SET seller_released_amount = ?, released_at = CASE WHEN ? THEN ? ELSE released_at END WHERE purchase_id = ?",
                    (new_released, 1 if done else 0, now, int(row["purchase_id"])),
                )
                await db.execute(
                    "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'market_sales_release_manual', ?, ?, ?)",
                    (int(seller_id), part, f"Manual market hold release for product #{int(row['product_id'])}", int(actor_id) if actor_id else None, now),
                )
                total = normalize_money(total + part)
                remaining = normalize_money(remaining - part)
                released_rows += 1
            if total <= MONEY_EPSILON:
                await db.rollback()
                return {"released": 0, "total": 0.0, "sales_balance": current_sales, "sales_hold": current_hold}
            new_hold = normalize_money(max(0.0, current_hold - total))
            new_sales = normalize_money(current_sales + total)
            await db.execute(
                "UPDATE users SET sales_hold = ?, sales_balance = ?, last_seen_at = ? WHERE user_id = ?",
                (new_hold, new_sales, now, int(seller_id)),
            )
            await db.commit()
            return {"released": released_rows, "total": total, "sales_balance": new_sales, "sales_hold": new_hold}
        except Exception:
            await db.rollback()
            raise
async def release_due_market_holds(*, limit: int = 500) -> dict[str, object]:
    now = utcnow()
    async with get_db_conn() as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            async with db.execute(
                """
                SELECT purchase_id, seller_id, product_id, COALESCE(seller_amount, price) AS seller_amount,
                       COALESCE(seller_released_amount, 0) AS seller_released_amount
                FROM market_purchases
                WHERE released_at IS NULL AND hold_until <= ?
                  AND MAX(0, COALESCE(seller_amount, price) - COALESCE(seller_released_amount, 0)) > 0
                ORDER BY hold_until ASC, purchase_id ASC
                LIMIT ?
                """,
                (now, max(1, int(limit))),
            ) as cursor:
                rows = await cursor.fetchall()
            total = 0.0
            released = 0
            sellers: dict[int, dict[str, float | int]] = {}
            for row in rows:
                purchase_id = int(row["purchase_id"])
                seller_id = int(row["seller_id"])
                seller_amount = normalize_money(float(row["seller_amount"] or 0.0))
                already = normalize_money(float(row["seller_released_amount"] or 0.0))
                price = normalize_money(max(0.0, seller_amount - already))
                if price <= MONEY_EPSILON:
                    continue
                async with db.execute(
                    "SELECT sales_hold, sales_balance FROM users WHERE user_id = ?",
                    (seller_id,),
                ) as cursor:
                    seller = await cursor.fetchone()
                if seller is None:
                    continue
                current_hold = float(seller["sales_hold"] or 0.0)
                current_sales = float(seller["sales_balance"] or 0.0)
                new_hold = normalize_money(max(0.0, current_hold - price))
                new_sales = normalize_money(current_sales + price)
                await db.execute(
                    "UPDATE users SET sales_hold = ?, sales_balance = ?, last_seen_at = ? WHERE user_id = ?",
                    (new_hold, new_sales, now, seller_id),
                )
                await db.execute(
                    "UPDATE market_purchases SET seller_released_amount = ?, released_at = ? WHERE purchase_id = ? AND released_at IS NULL",
                    (seller_amount, now, purchase_id),
                )
                await db.execute(
                    "INSERT INTO balance_events (user_id, amount, kind, note, actor_id, created_at) VALUES (?, ?, 'market_sales_release', ?, NULL, ?)",
                    (seller_id, price, f"Market hold released for product #{int(row['product_id'])}", now),
                )
                total = normalize_money(total + price)
                released += 1
                seller_group = sellers.setdefault(seller_id, {"amount": 0.0, "count": 0, "sales_balance": new_sales, "sales_hold": new_hold})
                seller_group["amount"] = normalize_money(float(seller_group["amount"] or 0.0) + price)
                seller_group["count"] = int(seller_group["count"] or 0) + 1
                seller_group["sales_balance"] = new_sales
                seller_group["sales_hold"] = new_hold
            await db.commit()
            return {"released": released, "total": total, "sellers": sellers}
        except Exception:
            await db.rollback()
            raise
