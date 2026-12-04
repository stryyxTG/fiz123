from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from .config import load_settings


settings = load_settings()

BTN_ICON_ADMIN = "5870982283724328568"
BTN_ICON_BALANCE = "5904462880941545555"
BTN_ICON_CATALOG = "5920332557466997677"
BTN_ICON_CART = "5453980026305274747"
BTN_ICON_HOME = "6042137469204303531"
BTN_ICON_PURCHASES = "5890727932011223292"
BTN_ICON_REVIEW = "5872863028428410654"
BTN_ICON_SUPPORT = "5904248647972820334"
BTN_ICON_TOPUP = "6042098561095570207"
BTN_ICON_CRYPTO = "5361914370068613491"
BTN_ICON_XROCKET = "5379612946747921985"
BTN_ICON_RU = "5424670808700114602"
BTN_ICON_CANCEL = "5774077015388852135"
BTN_ICON_BACK = None
BTN_ICON_BUY = "5870633910337015697"
BTN_ICON_PAY = "5361543877599724417"
BTN_ICON_CHECK = "5938252440926163756"
BTN_ICON_REVIEWS = "5870772616305839506"
BTN_ICON_TG_ACCOUNTS = "6028346797368283073"
BTN_ICON_TG_PREMIUM = "6028338546736107668"
BTN_ICON_TG_STARS = "5463289097336405244"
BTN_ICON_PERIOD = "5983150113483134607"
BTN_ICON_CODE_RECEIVED = "5262677325333416635"
AGREEMENT_URL = "https://telegra.ph/Politika-konfidencialnosti-06-30-45"
RECOMMENDATIONS_URL = "https://telegra.ph/Rekomendacii-07-22"
FAQ_URL = "https://telegra.ph/FAQ-07-22-20"


def main_menu_kb(is_admin: bool, *, has_mirror: bool = False, has_market_panel: bool = False, has_market_apply: bool = False, show_shop_button: bool = True, show_market_button: bool = True, show_resell_button: bool = True, show_workout_button: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="\u0411\u0430\u043b\u0430\u043d\u0441", callback_data="menu_balance", icon_custom_emoji_id=BTN_ICON_BALANCE, style="danger"),
            InlineKeyboardButton(text="\u041c\u043e\u0438 \u043f\u043e\u043a\u0443\u043f\u043a\u0438", callback_data="menu_purchases", icon_custom_emoji_id=BTN_ICON_PURCHASES, style="danger"),
        ],
        [InlineKeyboardButton(text="\u041a\u043e\u0440\u0437\u0438\u043d\u0430", callback_data="menu_cart", icon_custom_emoji_id=BTN_ICON_CART, style="danger")],
        [InlineKeyboardButton(text="\u041f\u043e\u0434\u0434\u0435\u0440\u0436\u043a\u0430", url=settings.support_url, icon_custom_emoji_id=BTN_ICON_SUPPORT, style="primary")],
    ]
    if show_shop_button:
        rows.insert(0, [InlineKeyboardButton(text="Открыть каталог", callback_data="menu_buy", icon_custom_emoji_id=BTN_ICON_BUY, style="success")])
    if is_admin:
        rows.append([InlineKeyboardButton(text="Админка", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_ADMIN)])
    return InlineKeyboardMarkup(inline_keyboard=rows)






def balance_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="\u041f\u043e\u043f\u043e\u043b\u043d\u0438\u0442\u044c \u0431\u0430\u043b\u0430\u043d\u0441", callback_data="user_topup_start", icon_custom_emoji_id=BTN_ICON_TOPUP)],
        [InlineKeyboardButton(text="\u041e\u0431\u043c\u0435\u043d\u044f\u0442\u044c", callback_data="balance_exchange", icon_custom_emoji_id=BTN_ICON_BALANCE)],
        [InlineKeyboardButton(text="\u0412\u044b\u0432\u0435\u0441\u0442\u0438", callback_data="balance_withdraw")],
        [InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])


def purchase_success_kb(is_admin: bool) -> InlineKeyboardMarkup:
    rows = []
    if settings.reviews_url:
        rows.append([InlineKeyboardButton(text="Оставить отзыв", url=settings.reviews_url, icon_custom_emoji_id=BTN_ICON_REVIEW)])
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_to_main_kb(is_admin: bool, *, preserve_receipt: bool = False) -> InlineKeyboardMarkup:
    menu_callback = "payment_receipt_menu" if preserve_receipt else "menu_home"
    rows = [
        [InlineKeyboardButton(text="Пополнить баланс", callback_data="user_topup_start", icon_custom_emoji_id=BTN_ICON_TOPUP)],
        [InlineKeyboardButton(text="В меню", callback_data=menu_callback, icon_custom_emoji_id=BTN_ICON_HOME)]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def menu_only_kb(is_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)]]
    return InlineKeyboardMarkup(inline_keyboard=rows)



def mirror_intro_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Создать зеркало", callback_data="mirror_create", style="success")],
        [InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])


def mirror_dashboard_kb(mirror_id: int, *, create_url: str = "", connected: bool = False, bot_username: str = "") -> InlineKeyboardMarkup:
    rows = []
    if create_url and not connected:
        rows.append([InlineKeyboardButton(text="Создать бота в Telegram", url=create_url, style="success")])
    if connected and bot_username:
        clean_username = bot_username.strip().lstrip("@")
        rows.append([InlineKeyboardButton(text="Посмотреть зеркало", url=f"https://t.me/{clean_username}", style="success")])
    rows.extend([
        [InlineKeyboardButton(text="Обновить статистику", callback_data="menu_mirrors")],
        [InlineKeyboardButton(text="Запросить вывод", callback_data=f"mirror_withdraw:{mirror_id}")],
        [InlineKeyboardButton(text="Удалить зеркало", callback_data=f"mirror_delete_ask:{mirror_id}", icon_custom_emoji_id=BTN_ICON_CANCEL, style="danger")],
        [InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def mirror_delete_confirm_kb(mirror_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, удалить", callback_data=f"mirror_delete_go:{mirror_id}", icon_custom_emoji_id=BTN_ICON_CHECK, style="danger")],
        [InlineKeyboardButton(text="Назад", callback_data="menu_mirrors", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])

def purchases_nav_kb(*, purchase_rows: list[list[InlineKeyboardButton]] | None = None, page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = list(purchase_rows or [])
    nav = []
    if total_pages > 1:
        if page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=f"menu_purchases:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=f"menu_purchases:{page + 1}"))
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def purchase_history_detail_kb(
    page: int,
    product_id: int | None = None,
    batch_id: str | None = None,
    *,
    batch_page: int = 0,
    can_download_tdata: bool = True,
    previous_callback: str | None = None,
    next_callback: str | None = None,
    position: int = 0,
    total: int = 0,
) -> InlineKeyboardMarkup:
    rows = []
    if product_id is not None:
        code_callback = f"request_code:{product_id}:{batch_id}:{page}:{batch_page}" if batch_id else f"request_code:{product_id}"
        rows.append([InlineKeyboardButton(text='Получить код', callback_data=code_callback, icon_custom_emoji_id=BTN_ICON_CHECK)])
        download_row = [InlineKeyboardButton(text="session+json", callback_data=f"user_download_session:{product_id}")]
        if can_download_tdata:
            download_row.append(InlineKeyboardButton(text="tdata", callback_data=f"user_download_tdata:{product_id}"))
        rows.append(download_row)
        terminate_callback = f"ssa:{product_id}:{batch_id or ''}:{page}:{batch_page}"
        rows.append([InlineKeyboardButton(text="Завершить сессию", callback_data=terminate_callback, icon_custom_emoji_id=BTN_ICON_CANCEL)])
    if total > 1:
        navigation = []
        if previous_callback:
            navigation.append(InlineKeyboardButton(text="<", callback_data=previous_callback))
        navigation.append(InlineKeyboardButton(text=f"{position}/{total}", callback_data="noop"))
        if next_callback:
            navigation.append(InlineKeyboardButton(text=">", callback_data=next_callback))
        rows.append(navigation)
    back_callback = f"purchase_batch:{batch_id}:{page}:{batch_page}" if batch_id else f"menu_purchases:{page}"
    rows.extend([
        [InlineKeyboardButton(text='Назад', callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        [InlineKeyboardButton(text='В меню', callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_purchase_detail_kb(
    purchase_id: int,
    batch_id: str,
    page: int,
    batch_page: int,
    *,
    can_download_tdata: bool,
    terminated: bool = False,
    previous_callback: str | None = None,
    next_callback: str | None = None,
    position: int = 0,
    total: int = 0,
) -> InlineKeyboardMarkup:
    market_batch_id = batch_id[len("market_"):] if batch_id.startswith("market_") else batch_id
    rows = []
    if not terminated:
        rows.append([InlineKeyboardButton(text="Получить код", callback_data=f"mrc:{purchase_id}:{market_batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CHECK)])
        download_row = [InlineKeyboardButton(text="session+json", callback_data=f"mds:{purchase_id}:{market_batch_id}:{page}:{batch_page}")]
        if can_download_tdata:
            download_row.append(InlineKeyboardButton(text="tdata", callback_data=f"mdt:{purchase_id}:{market_batch_id}:{page}:{batch_page}"))
        rows.append(download_row)
        rows.append([InlineKeyboardButton(text="Завершить сессию", callback_data=f"msa:{purchase_id}:{market_batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    else:
        rows.append([InlineKeyboardButton(text="Сессия завершена", callback_data="noop")])
    if total > 1:
        navigation = []
        if previous_callback:
            navigation.append(InlineKeyboardButton(text="<", callback_data=previous_callback))
        navigation.append(InlineKeyboardButton(text=f"{position}/{total}", callback_data="noop"))
        if next_callback:
            navigation.append(InlineKeyboardButton(text=">", callback_data=next_callback))
        rows.append(navigation)
    rows.extend([
        [InlineKeyboardButton(text="Назад", callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        [InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_session_end_confirm_kb(purchase_id: int, batch_id: str, page: int, batch_page: int) -> InlineKeyboardMarkup:
    market_batch_id = batch_id[len("market_"):] if batch_id.startswith("market_") else batch_id
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, я уверен", callback_data=f"msd:{purchase_id}:{market_batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CHECK)],
        [InlineKeyboardButton(text="Нет", callback_data=f"mpi:{purchase_id}:{market_batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])

def shop_session_end_step1_kb(product_id: int, batch_id: str | None, page: int, batch_page: int) -> InlineKeyboardMarkup:
    batch_text = batch_id or ""
    back_callback = f"mpb:{product_id}:{page}:{batch_text}:{batch_page}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, продолжить", callback_data=f"ssc:{product_id}:{batch_text}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CHECK)],
        [InlineKeyboardButton(text="Нет", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])


def shop_session_end_confirm_kb(product_id: int, batch_id: str | None, page: int, batch_page: int) -> InlineKeyboardMarkup:
    batch_text = batch_id or ""
    back_callback = f"mpb:{product_id}:{page}:{batch_text}:{batch_page}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, завершить сессию", callback_data=f"ssd:{product_id}:{batch_text}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CHECK)],
        [InlineKeyboardButton(text="Нет", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])

def purchase_batch_kb(
    *,
    batch_id: str,
    page: int,
    account_rows: list[list[InlineKeyboardButton]] | None = None,
    can_bulk_download: bool,
    can_bulk_tdata: bool = True,
    can_download_numbers: bool = True,
    batch_page: int = 0,
    batch_total_pages: int = 1,
) -> InlineKeyboardMarkup:
    rows = list(account_rows or [])
    if batch_total_pages > 1:
        nav = []
        if batch_page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{batch_page + 1}/{batch_total_pages}", callback_data="noop"))
        if batch_page + 1 < batch_total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page + 1}"))
        rows.append(nav)
    if can_download_numbers:
        rows.append([InlineKeyboardButton(text='Скачать номера TXT', callback_data=f"purchase_numbers:{batch_id}:{page}")])
    if can_bulk_download:
        if can_bulk_tdata:
            rows.append([InlineKeyboardButton(text='Скачать tdata ZIP', callback_data=f"bda:tdata:{batch_id}:{page}:{batch_page}")])
        rows.append([InlineKeyboardButton(text='Скачать session+json ZIP', callback_data=f"bda:session:{batch_id}:{page}:{batch_page}")])
    rows.append([InlineKeyboardButton(text='Назад', callback_data=f"menu_purchases:{page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    rows.append([InlineKeyboardButton(text='В меню', callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def batch_download_confirm_kb(batch_id: str, page: int, file_type: str, batch_page: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, скачать", callback_data=f"bd:{file_type}:{batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_CHECK)],
            [InlineKeyboardButton(text="Нет", callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )


def cart_kb(
    *,
    item_rows: list[list[InlineKeyboardButton]] | None = None,
    can_checkout: bool,
    promo_applied: bool = False,
) -> InlineKeyboardMarkup:
    rows = list(item_rows or [])
    if can_checkout:
        rows.append([InlineKeyboardButton(text="Изменить корзину", callback_data="cart_edit_list:0")])
        if promo_applied:
            rows.append([InlineKeyboardButton(text="Убрать промокод", callback_data="cart_promo_remove")])
        else:
            rows.append([InlineKeyboardButton(text="Ввести промокод", callback_data="cart_promo_apply")])
        rows.append([InlineKeyboardButton(text="Очистить корзину", callback_data="cart_clear", icon_custom_emoji_id=BTN_ICON_CANCEL)])
        rows.append([InlineKeyboardButton(text="Оплатить всё", callback_data="cart_checkout", icon_custom_emoji_id=BTN_ICON_PAY, style="success")])
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def cart_edit_list_kb(
    item_rows: list[list[InlineKeyboardButton]],
    *,
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    rows = list(item_rows)
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=f"cart_edit_list:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=f"cart_edit_list:{page + 1}"))
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434 \u043a \u043a\u043e\u0440\u0437\u0438\u043d\u0435", callback_data="menu_cart", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cart_edit_group_kb(
    sample_product_id: int,
    *,
    quantity: int,
    max_quantity: int,
    page: int,
    editable: bool,
) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if editable:
        rows.append([
            InlineKeyboardButton(text="-", callback_data=f"cart_edit_qty:{sample_product_id}:{page}:{max(1, quantity - 1)}"),
            InlineKeyboardButton(text=str(quantity), callback_data="noop"),
            InlineKeyboardButton(text="+", callback_data=f"cart_edit_qty:{sample_product_id}:{page}:{min(max_quantity, quantity + 1)}"),
        ])
        rows.append([InlineKeyboardButton(text="\u0412\u0432\u0435\u0441\u0442\u0438 \u043a\u043e\u043b\u0438\u0447\u0435\u0441\u0442\u0432\u043e", callback_data=f"cart_edit_manual:{sample_product_id}:{page}")])
    rows.append([InlineKeyboardButton(text="\u0423\u0431\u0440\u0430\u0442\u044c \u0438\u0437 \u043a\u043e\u0440\u0437\u0438\u043d\u044b", callback_data=f"cart_edit_remove:{sample_product_id}:{page}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    rows.append([InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434 \u043a \u043f\u043e\u0437\u0438\u0446\u0438\u044f\u043c", callback_data=f"cart_edit_list:{page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def open_cart_kb(continue_callback: str | None = None) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if continue_callback:
        rows.append([InlineKeyboardButton(text="Продолжить покупки", callback_data=continue_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    rows.append([InlineKeyboardButton(text="Открыть корзину", callback_data="menu_cart", style="success")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_sold_history_kb(*, product_rows: list[list[InlineKeyboardButton]] | None = None, page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = list(product_rows or [])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_stock_sold_list:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_stock_sold_list:{page + 1}"))
    rows.append(nav)
    rows.append([InlineKeyboardButton(text="В админку", callback_data="admin_home", icon_custom_emoji_id=BTN_ICON_ADMIN)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def topup_methods_kb(
    crypto_enabled: bool,
    *,
    xrocket_enabled: bool = False,
    heleket_enabled: bool = False,
    other_enabled: bool = True,
) -> InlineKeyboardMarkup:
    rows = []
    if crypto_enabled:
        rows.append([InlineKeyboardButton(text="Crypto Bot +3%", callback_data="topup_method:crypto", icon_custom_emoji_id=BTN_ICON_CRYPTO, style="success")])
    if xrocket_enabled:
        rows.append([InlineKeyboardButton(text="xRocket +1.5%", callback_data="topup_method:rocket", icon_custom_emoji_id=BTN_ICON_XROCKET, style="success")])
    if heleket_enabled:
        rows.append([InlineKeyboardButton(text="Криптовалютой +2%", callback_data="topup_method:heleket", icon_custom_emoji_id="6037083366438737901", style="success")])
    if other_enabled:
        rows.append([InlineKeyboardButton(text="Другие способы", callback_data="topup_other", icon_custom_emoji_id=BTN_ICON_TOPUP, style="success")])
    if not rows:
        rows.append([InlineKeyboardButton(text="Пополнение временно недоступно", callback_data="noop")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)










def support_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Связаться с поддержкой", url=settings.support_url, icon_custom_emoji_id=BTN_ICON_SUPPORT)]]
    )






def catalog_home_kb(
    country_rows: list[list[InlineKeyboardButton]],
    *,
    page: int = 0,
    total_pages: int = 1,
    page_prefix: str = "catalog_accounts",
) -> InlineKeyboardMarkup:
    rows = list(country_rows)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"{page_prefix}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"{page_prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Поиск", callback_data="catalog_country_search")])
    rows.append([InlineKeyboardButton(text="Сортировка", callback_data="catalog_filter:all")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)



def fragment_services_kb(*, stars_enabled: bool, premium_enabled: bool) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    if stars_enabled:
        rows.append([InlineKeyboardButton(text="Stars", callback_data="catalog_stars", icon_custom_emoji_id=BTN_ICON_TG_STARS, style="success")])
    if premium_enabled:
        rows.append([InlineKeyboardButton(text="Premium", callback_data="catalog_premium", icon_custom_emoji_id=BTN_ICON_TG_PREMIUM, style="success")])
    if not rows:
        rows.append([InlineKeyboardButton(text="Временно недоступно", callback_data="noop")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_fragment_services_kb(settings_row: dict[str, object]) -> InlineKeyboardMarkup:
    enabled = bool(settings_row.get("enabled"))
    stars_enabled = bool(settings_row.get("stars_enabled"))
    premium_enabled = bool(settings_row.get("premium_enabled"))
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Раздел: {'ВКЛ' if enabled else 'ВЫКЛ'}", callback_data="admin_fragment_toggle:enabled")],
        [InlineKeyboardButton(text=f"Stars: {'ВКЛ' if stars_enabled else 'ВЫКЛ'}", callback_data="admin_fragment_toggle:stars_enabled")],
        [InlineKeyboardButton(text=f"Premium: {'ВКЛ' if premium_enabled else 'ВЫКЛ'}", callback_data="admin_fragment_toggle:premium_enabled")],
        [InlineKeyboardButton(text="Цена Stars", callback_data="admin_fragment_stars_rate")],
        [InlineKeyboardButton(text="Цена Premium 3 мес", callback_data="admin_fragment_premium_price:3")],
        [InlineKeyboardButton(text="Цена Premium 6 мес", callback_data="admin_fragment_premium_price:6")],
        [InlineKeyboardButton(text="Цена Premium 12 мес", callback_data="admin_fragment_premium_price:12")],
        [InlineKeyboardButton(text="Описание", callback_data="admin_fragment_description")],
        [InlineKeyboardButton(text="Назад", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])
def catalog_sections_kb(*, premium_enabled: bool = True, stars_enabled: bool = True) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="ТГ", callback_data="catalog_accounts", icon_custom_emoji_id=BTN_ICON_TG_ACCOUNTS)],
    ]
    if premium_enabled:
        rows.append([InlineKeyboardButton(text="Premium", callback_data="catalog_premium", icon_custom_emoji_id=BTN_ICON_TG_PREMIUM)])
    if stars_enabled:
        rows.append([InlineKeyboardButton(text="Stars", callback_data="catalog_stars", icon_custom_emoji_id=BTN_ICON_TG_STARS)])
    rows.append([InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    return InlineKeyboardMarkup(
        inline_keyboard=rows
    )


def premium_periods_kb(back_callback: str = "menu_fragment_services") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="3 месяца", callback_data="premium_period:3", icon_custom_emoji_id=BTN_ICON_PERIOD)],
            [InlineKeyboardButton(text="6 месяцев", callback_data="premium_period:6", icon_custom_emoji_id=BTN_ICON_PERIOD)],
            [InlineKeyboardButton(text="1 год", callback_data="premium_period:12", icon_custom_emoji_id=BTN_ICON_PERIOD)],
            [InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def stars_packages_kb(packages: list[int], back_callback: str = "menu_fragment_services") -> InlineKeyboardMarkup:
    rows = []
    for i in range(0, len(packages), 3):
        rows.append([
            InlineKeyboardButton(text=str(amount), callback_data=f"stars_package:{amount}")
            for amount in packages[i:i + 3]
        ])
    rows.append([InlineKeyboardButton(text="Своё количество", callback_data="stars_custom_quantity", icon_custom_emoji_id=BTN_ICON_BUY, style="success")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def service_detail_kb(buy_callback: str, back_callback: str, *, can_buy: bool = True) -> InlineKeyboardMarkup:
    rows = []
    if can_buy:
        rows.append([InlineKeyboardButton(text="Купить", callback_data=buy_callback, icon_custom_emoji_id=BTN_ICON_BUY, style="success")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def service_recipient_cancel_kb(back_callback: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отменить", callback_data="service_order_cancel", icon_custom_emoji_id=BTN_ICON_CANCEL)]]
    )



def service_order_user_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Подтвердить заказ", callback_data="service_order_confirm_buy", icon_custom_emoji_id=BTN_ICON_CHECK, style="success")],
        [InlineKeyboardButton(text="Отменить", callback_data="service_order_cancel", icon_custom_emoji_id=BTN_ICON_CANCEL, style="danger")],
    ])
def service_order_review_kb(order_id: int, username: str | None = None) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton(text="Выдано", callback_data=f"service_done:{order_id}", icon_custom_emoji_id=BTN_ICON_CHECK),
        InlineKeyboardButton(text="Отказано", callback_data=f"service_reject:{order_id}", icon_custom_emoji_id=BTN_ICON_CANCEL),
    ]]
    if username:
        rows.append([InlineKeyboardButton(text="Профиль клиента", url=f"https://t.me/{username}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def service_order_confirm_kb(action: str, order_id: int, username: str | None = None) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton(text="Да", callback_data=f"service_confirm:{action}:{order_id}", icon_custom_emoji_id=BTN_ICON_CHECK),
        InlineKeyboardButton(text="Нет", callback_data=f"service_review_cancel:{order_id}", icon_custom_emoji_id=BTN_ICON_BACK),
    ]]
    if username:
        rows.append([InlineKeyboardButton(text="Профиль клиента", url=f"https://t.me/{username}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_list_kb(
    *,
    prefix: str,
    product_rows: list[list[InlineKeyboardButton]],
    page: int,
    total_pages: int,
    back_callback: str,
    filter_callback: str | None = None,
    clear_filter_callback: str | None = None,
) -> InlineKeyboardMarkup:
    rows = list(product_rows)
    nav = []
    def page_callback(next_page: int) -> str:
        return f"{prefix}{next_page}" if prefix.endswith(":") else f"{prefix}_{next_page}"

    if total_pages > 1:
        if page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=page_callback(page - 1)))
        nav.append(InlineKeyboardButton(text=f"{page+1}/{max(total_pages, 1)}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=page_callback(page + 1)))
        rows.append(nav)
    if filter_callback:
        rows.append([InlineKeyboardButton(text="Сортировка", callback_data=filter_callback)])
    if clear_filter_callback:
        rows.append([InlineKeyboardButton(text="Сбросить сортировку", callback_data=clear_filter_callback)])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_detail_kb(product_id: int, *, can_buy: bool, back_callback: str, can_claim: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if can_buy:
        rows.append([InlineKeyboardButton(text="Купить", callback_data=f"buy_{product_id}", style="success")])
        rows.append([InlineKeyboardButton(text="Добавить в корзину", callback_data=f"cart_add:{product_id}", style="success")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_group_detail_kb(sample_product_id: int, *, can_buy: bool, back_callback: str, picker_callback: str | None = None) -> InlineKeyboardMarkup:
    rows = []
    if can_buy:
        rows.append([InlineKeyboardButton(text="Добавить в корзину", callback_data=picker_callback or f"cart_picker_open:{sample_product_id}:1", style="success")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_group_cart_kb(
    sample_product_id: int,
    *,
    selected_qty: int,
    max_qty: int,
    back_callback: str,
) -> InlineKeyboardMarkup:
    qty = max(1, min(int(selected_qty or 1), int(max_qty or 1)))
    rows = [
        [
            InlineKeyboardButton(text="-", callback_data=f"cart_picker:{sample_product_id}:{max(1, qty - 1)}"),
            InlineKeyboardButton(text=str(qty), callback_data="noop"),
            InlineKeyboardButton(text="+", callback_data=f"cart_picker:{sample_product_id}:{min(int(max_qty or qty), qty + 1)}"),
        ],
        [InlineKeyboardButton(text="Ввести вручную", callback_data=f"cart_add_group_manual:{sample_product_id}")],
        [InlineKeyboardButton(text=f"Добавить в корзину ({qty})", callback_data=f"cart_add_group_qty:{sample_product_id}:{qty}", style="success")],
        [InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)



def admin_resell_kb(resell_enabled: bool = True, *, button_visible: bool = True) -> InlineKeyboardMarkup:
    status_text = "Скуп: ✅ Включён" if resell_enabled else "Скуп: ❌ Выключен"
    button_text = "Скрыть кнопку" if button_visible else "Отображать кнопку"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=status_text, callback_data="admin_resell_toggle")],
            [InlineKeyboardButton(text=button_text, callback_data="admin_resell_button_toggle")],
            [InlineKeyboardButton(text="Отделы скупа", callback_data="admin_resell_departments")],
            [InlineKeyboardButton(text="\u0417\u0430\u043b\u0438\u0442\u044b\u0435 \u0430\u043a\u043a\u0430\u0443\u043d\u0442\u044b", callback_data="admin_resell_storage")],
            [InlineKeyboardButton(text="\u041d\u0430\u0441\u0442\u0440\u043e\u0439\u043a\u0438 \u043f\u0435\u0440\u0435\u0430\u0432\u0442\u043e\u0440\u0438\u0437\u0430\u0446\u0438\u0438", callback_data="admin_resell_reauth_settings")],
            [InlineKeyboardButton(text="Прокси скупа", callback_data="admin_resell_proxy")],
            [InlineKeyboardButton(text="\u0420\u0430\u0437\u0434\u0435\u043b\u044b \u0430\u0434\u043c\u0438\u043d\u043a\u0438", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )

def admin_root_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Управление шопом", callback_data="admin_shop_home")],
            [InlineKeyboardButton(text="Управление балансами", callback_data="admin_balance")],
            [InlineKeyboardButton(text="Поиск пользователя", callback_data="admin_user_search")],
            [InlineKeyboardButton(text="Промокоды", callback_data="admin_promos")],
            [InlineKeyboardButton(text="Статистика", callback_data="admin_stats")],
            [InlineKeyboardButton(text="Блокировка пользователя", callback_data="admin_user_block")],
            [InlineKeyboardButton(text="Рассылка", callback_data="admin_broadcast")],
            [InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
        ]
    )


def admin_promos_kb(
    promo_rows: list[list[InlineKeyboardButton]] | None = None,
    *,
    page: int = 0,
    total_pages: int = 1,
) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Создать промокод", callback_data="admin_promo_create")]]
    rows.extend(promo_rows or [])
    if total_pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_promos:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_promos:{page + 1}"))
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_promo_detail_kb(promo_id: int, *, active: bool, page: int = 0) -> InlineKeyboardMarkup:
    toggle_text = "Выключить промокод" if active else "Включить промокод"
    toggle_style = "danger" if active else "success"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text=toggle_text,
                callback_data=f"admin_promo_toggle:{int(promo_id)}:{max(0, int(page))}",
                style=toggle_style,
            )],
            [InlineKeyboardButton(
                text="Назад",
                callback_data=f"admin_promos:{max(0, int(page))}",
                icon_custom_emoji_id=BTN_ICON_BACK,
                style="primary",
            )],
        ]
    )

def admin_shop_kb(*, button_visible: bool = True) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Добавить товары", callback_data="admin_add")],
            [
                InlineKeyboardButton(text="Товары", callback_data="admin_stock"),
                InlineKeyboardButton(text="Статистика", callback_data="admin_stats"),
            ],
            [InlineKeyboardButton(text="Топ покупателей", callback_data="admin_shop_buyers_top")],
            [InlineKeyboardButton(text="\u041f\u0440\u043e\u043a\u0441\u0438 \u0448\u043e\u043f\u0430", callback_data="admin_proxy")],

            [InlineKeyboardButton(text="Поиск товара", callback_data="admin_product_search")],
            [InlineKeyboardButton(text="Страны каталога", callback_data="admin_catalog")],
            [InlineKeyboardButton(text="Застрявшие товары", callback_data="admin_stuck_products")],
            [InlineKeyboardButton(text="История продаж", callback_data="admin_stock_sold_list")],
            [InlineKeyboardButton(text="\u0421\u043a\u0430\u043d \u0442\u043e\u0432\u0430\u0440\u043e\u0432", callback_data="admin_scan_accounts")],
            [InlineKeyboardButton(text="\u0421\u043a\u0430\u0447\u0430\u0442\u044c \u0430\u043a\u0442\u0438\u0432\u043d\u044b\u0435 \u0442\u043e\u0432\u0430\u0440\u044b", callback_data="admin_active_export")],
            [InlineKeyboardButton(text="\u0420\u0430\u0441\u0441\u044b\u043b\u043a\u0430", callback_data="admin_broadcast")],
            [InlineKeyboardButton(text="\u0420\u0430\u0437\u0434\u0435\u043b\u044b \u0430\u0434\u043c\u0438\u043d\u043a\u0438", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )




def workout_public_kb(*, selected_qty: int, max_qty: int, can_buy: bool) -> InlineKeyboardMarkup:
    qty = max(1, min(int(selected_qty or 1), int(max_qty or 1)))
    rows: list[list[InlineKeyboardButton]] = []
    if can_buy:
        rows.extend([
            [
                InlineKeyboardButton(text="-", callback_data=f"workout_cart_picker:{max(1, qty - 1)}"),
                InlineKeyboardButton(text=str(qty), callback_data="noop"),
                InlineKeyboardButton(text="+", callback_data=f"workout_cart_picker:{min(int(max_qty or qty), qty + 1)}"),
            ],
            [InlineKeyboardButton(text="Ввести вручную", callback_data="workout_cart_manual")],
            [InlineKeyboardButton(text=f"Добавить в корзину ({qty})", callback_data=f"workout_cart_add_qty:{qty}", style="danger")],
        ])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def workout_purchase_detail_kb(purchase_id: int, *, page: int, batch_id: str, batch_page: int, retry_code: bool = False) -> InlineKeyboardMarkup:
    code_callback = f"wc:{purchase_id}:{page}:{batch_page}"
    retry_callback = f"wcr:{purchase_id}:{page}:{batch_page}"
    if retry_code:
        rows = [[InlineKeyboardButton(text="Запросить код заново", callback_data=retry_callback, style="danger")]]
    else:
        rows = [[InlineKeyboardButton(text="Получить код", callback_data=code_callback, style="danger")]]
    rows.extend([
        [InlineKeyboardButton(text="Назад", callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        [InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def admin_workout_kb(enabled: bool, *, button_visible: bool = True) -> InlineKeyboardMarkup:
    status_text = "Отработки: ✅ Включены" if enabled else "Отработки: ❌ Выключены"
    button_text = "Скрыть кнопку" if button_visible else "Отображать кнопку"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=status_text, callback_data="admin_workout_toggle")],
        [InlineKeyboardButton(text=button_text, callback_data="admin_workout_button_toggle")],
        [InlineKeyboardButton(text="Добавить аккаунты", callback_data="admin_workout_add")],
        [InlineKeyboardButton(text="Хранилище", callback_data="admin_workout_storage")],
        [InlineKeyboardButton(text="Установить цену", callback_data="admin_workout_price")],
        [InlineKeyboardButton(text="Описание", callback_data="admin_workout_description")],
        [InlineKeyboardButton(text="Прокси отработок", callback_data="admin_workout_proxy")],
        [InlineKeyboardButton(text="Разделы админки", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK)],
    ])


def admin_workout_storage_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Чистые", callback_data="admin_workout_storage:clean:0")],
        [InlineKeyboardButton(text="Отработанные", callback_data="admin_workout_storage:worked:0")],
        [InlineKeyboardButton(text="Назад", callback_data="admin_workout_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])


def admin_workout_storage_list_kb(account_rows: list[list[InlineKeyboardButton]], *, status: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = list(account_rows)
    nav: list[InlineKeyboardButton] = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_workout_storage:{status}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_workout_storage:{status}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Скачать все", callback_data=f"admin_workout_download_all:{status}")])
    rows.append([InlineKeyboardButton(text="Удалить все", callback_data=f"admin_workout_delete_all_ask:{status}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_workout_storage", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_workout_delete_confirm_kb(status: str, *, step: int) -> InlineKeyboardMarkup:
    callback = f"admin_workout_delete_all_step2:{status}" if step == 1 else f"admin_workout_delete_all_go:{status}"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Да, удалить все", callback_data=callback, icon_custom_emoji_id=BTN_ICON_CANCEL)],
        [InlineKeyboardButton(text="Нет", callback_data=f"admin_workout_storage:{status}:0", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])

def admin_balance_kind_kb(target_user_id: int) -> InlineKeyboardMarkup:
    return admin_balance_action_kb(target_user_id, "purchase")


def admin_balance_action_kb(target_user_id: int, balance_kind: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="\u041f\u043e\u043f\u043e\u043b\u043d\u0438\u0442\u044c", callback_data=f"admin_balance_action:{target_user_id}:{balance_kind}:topup")],
            [InlineKeyboardButton(text="\u0423\u043c\u0435\u043d\u044c\u0448\u0438\u0442\u044c", callback_data=f"admin_balance_action:{target_user_id}:{balance_kind}:withdraw")],
            [InlineKeyboardButton(text="\u041e\u0431\u043d\u0443\u043b\u0438\u0442\u044c", callback_data=f"admin_balance_action:{target_user_id}:{balance_kind}:reset")],
            [InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434", callback_data="admin_balance", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_clean_kb(flow_id: str, can_clean: bool) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="Обновить список", callback_data=f"clean_refresh:{flow_id}")],
    ]
    if can_clean:
        rows.append([
            InlineKeyboardButton(
                text="Очистить проданные сессии",
                callback_data=f"clean_confirm:{flow_id}",
            )
        ])
    rows.append([
        InlineKeyboardButton(
            text="В админку",
            callback_data="cancel_flow:admin_home",
            icon_custom_emoji_id=BTN_ICON_ADMIN,
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_clean_confirm_kb(flow_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Да, очистить",
                    callback_data=f"clean_execute:{flow_id}",
                    style="danger",
                )
            ],
            [InlineKeyboardButton(text="Назад", callback_data=f"clean_back:{flow_id}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_stats_kb(period: str = "all") -> InlineKeyboardMarkup:
    period = period if period in {"today", "week", "month", "all"} else "all"

    def label(value: str, title: str) -> str:
        return f"✓ {title}" if period == value else title

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("today", "За сегодня"), callback_data="admin_stats:today"),
                InlineKeyboardButton(text=label("week", "За неделю"), callback_data="admin_stats:week"),
            ],
            [
                InlineKeyboardButton(text=label("month", "За месяц"), callback_data="admin_stats:month"),
                InlineKeyboardButton(text=label("all", "За всё время"), callback_data="admin_stats:all"),
            ],
            [InlineKeyboardButton(text="\u041d\u0430\u0437\u0430\u0434", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_broadcast_audience_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Всем пользователям", callback_data="admin_broadcast_audience:all")],
            [InlineKeyboardButton(text="Назад", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_user_block_kb(
    user_id: int,
    *,
    bot_blocked: bool,
    resell_blocked: bool,
    back_callback: str = "admin_root",
) -> InlineKeyboardMarkup:
    bot_text = "Разблокировать в боте" if bot_blocked else "Заблокировать полностью"
    resell_text = "Разблокировать в скупе" if resell_blocked else "Заблокировать только в скупе"
    context_suffix = ":card" if back_callback.startswith("admin_user_card:") else ""
    choose_callback = "admin_user_search" if context_suffix else "admin_user_block"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=bot_text, callback_data=f"admin_user_block_toggle:bot:{int(user_id)}{context_suffix}")],
            [InlineKeyboardButton(text="Выбрать другого", callback_data=choose_callback)],
            [InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_scan_limit_label(limit: int | None) -> str:
    return "Все" if not limit or int(limit) <= 0 else str(int(limit))


def admin_scan_settings_kb(interval: int, limit: int | None, country_label: str = "Все страны") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="5 сек", callback_data="admin_scan_interval:5"),
                InlineKeyboardButton(text="30 сек", callback_data="admin_scan_interval:30"),
                InlineKeyboardButton(text="60 сек", callback_data="admin_scan_interval:60"),
            ],
            [InlineKeyboardButton(text=f"Свой интервал: {interval} сек", callback_data="admin_scan_interval_custom")],
            [
                InlineKeyboardButton(text="10 товаров", callback_data="admin_scan_limit:10"),
                InlineKeyboardButton(text="50 товаров", callback_data="admin_scan_limit:50"),
                InlineKeyboardButton(text="100 товаров", callback_data="admin_scan_limit:100"),
            ],
            [InlineKeyboardButton(text="Все товары", callback_data="admin_scan_limit:0")],
            [InlineKeyboardButton(text=f"Свой лимит: {admin_scan_limit_label(limit)}", callback_data="admin_scan_limit_custom")],
            [InlineKeyboardButton(text=f"Страны: {country_label}", callback_data="admin_scan_countries")],
            [InlineKeyboardButton(text="Начать глубокую проверку", callback_data="admin_scan_confirm")],
            [InlineKeyboardButton(text="Назад", callback_data="admin_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_scan_confirm_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, начать", callback_data="admin_scan_start", icon_custom_emoji_id=BTN_ICON_CHECK)],
            [InlineKeyboardButton(text="Нет", callback_data="admin_scan_accounts", icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )


def admin_catalog_kb(
    country_rows: list[list[InlineKeyboardButton]],
    *,
    page: int = 0,
    total_pages: int = 1,
    page_prefix: str = "admin_catalog",
    back_callback: str = "admin_home",
) -> InlineKeyboardMarkup:
    rows = list(country_rows)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"{page_prefix}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"{page_prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Поиск", callback_data="admin_catalog_search")])
    rows.append([InlineKeyboardButton(text="Сортировка", callback_data="admin_catalog_sort")])
    rows.append([InlineKeyboardButton(text="Добавить регион", callback_data="admin_country_add")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_country_kb(
    country_id: int,
    group_rows: list[list[InlineKeyboardButton]] | None = None,
    *,
    page: int = 0,
    total_pages: int = 1,
    sort_callback: str | None = None,
    clear_sort_callback: str | None = None,
    catalog_page: int = 0,
) -> InlineKeyboardMarkup:
    rows = list(group_rows or [])
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_country:{country_id}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page + 1 < total_pages:
            nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_country:{country_id}:{page + 1}"))
        rows.append(nav)
    if sort_callback:
        rows.append([InlineKeyboardButton(text="\u0421\u043e\u0440\u0442\u0438\u0440\u043e\u0432\u043a\u0430", callback_data=sort_callback)])
    if clear_sort_callback:
        rows.append([InlineKeyboardButton(text="\u0421\u0431\u0440\u043e\u0441\u0438\u0442\u044c \u0441\u043e\u0440\u0442\u0438\u0440\u043e\u0432\u043a\u0443", callback_data=clear_sort_callback)])
    rows.extend(
        [
            [InlineKeyboardButton(text="Создать отдел", callback_data=f"admin_department_create:{country_id}")],
            [InlineKeyboardButton(text="Переименовать", callback_data=f"admin_country_rename:{country_id}")],
            [InlineKeyboardButton(text="Удалить регион", callback_data=f"admin_country_remove_ask:{country_id}", icon_custom_emoji_id=BTN_ICON_CANCEL)],
            [InlineKeyboardButton(text="Назад", callback_data=f"admin_catalog:{catalog_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_group_kb(
    sample_product_id: int,
    country_id: int,
    *,
    account_rows: list[list[InlineKeyboardButton]] | None = None,
    page: int = 0,
    total_pages: int = 1,
    country_page: int = 0,
) -> InlineKeyboardMarkup:
    rows = list(account_rows or [])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_product_group:{sample_product_id}:{country_id}:{page-1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page+1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_product_group:{sample_product_id}:{country_id}:{page+1}"))
    if nav:
        rows.append(nav)
    rows.extend([
        [InlineKeyboardButton(text="Скачать товары", callback_data=f"admin_group_download:{sample_product_id}:{country_id}")],
        [InlineKeyboardButton(text="Удалить товары", callback_data=f"admin_group_remove_products_ask:{sample_product_id}:{country_id}", icon_custom_emoji_id=BTN_ICON_CANCEL)],
        [InlineKeyboardButton(text="Редачить", callback_data=f"admin_edit_group:{sample_product_id}:{country_id}")],
        [InlineKeyboardButton(text="Удалить отдел", callback_data=f"admin_remove_group_ask:{sample_product_id}:{country_id}", icon_custom_emoji_id=BTN_ICON_CANCEL)],
        [InlineKeyboardButton(text="Назад", callback_data=f"admin_country:{country_id}:{country_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_group_remove_confirm_kb(sample_product_id: int, country_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, удалить", callback_data=f"admin_remove_group_step2:{sample_product_id}:{country_id}", icon_custom_emoji_id=BTN_ICON_CANCEL),
                InlineKeyboardButton(text="Нет", callback_data=f"admin_product_group:{sample_product_id}:{country_id}", icon_custom_emoji_id=BTN_ICON_BACK),
            ],
        ]
    )


def admin_country_remove_confirm_kb(country_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="Да, удалить", callback_data=f"admin_country_remove_step2:{country_id}", icon_custom_emoji_id=BTN_ICON_CANCEL),
                InlineKeyboardButton(text="Нет", callback_data=f"admin_country:{country_id}", icon_custom_emoji_id=BTN_ICON_BACK),
            ],
        ]
    )


def country_select_kb(
    country_rows: list[list[InlineKeyboardButton]],
    *,
    page: int = 0,
    total_pages: int = 1,
    flow_id: str | None = None,
    search_active: bool = False,
) -> InlineKeyboardMarkup:
    rows = list(country_rows)
    nav = []
    page_prefix = f"add_country_page:{flow_id}" if flow_id else "add_country_page"
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"{page_prefix}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"{page_prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Поиск", callback_data=f"add_country_search:{flow_id}" if flow_id else "add_country_search")])
    if search_active:
        rows.append([InlineKeyboardButton(text="Сбросить поиск", callback_data=f"add_country_search_clear:{flow_id}" if flow_id else "add_country_search_clear")])
    rows.append([InlineKeyboardButton(text="Отменить", callback_data="cancel_flow:admin_home", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_stock_list_kb(product_rows: list[list[InlineKeyboardButton]], *, page: int, total_pages: int, status: str) -> InlineKeyboardMarkup:
    prefix = f"admin_stock_{status}"
    rows = list(product_rows)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"{prefix}_{page-1}"))
    nav.append(InlineKeyboardButton(text=f"{page+1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"{prefix}_{page+1}"))
    rows.append(nav)
    if status == "available":
        rows.append([InlineKeyboardButton(text="Проданные", callback_data="admin_stock_sold_list")])
    else:
        rows.append([InlineKeyboardButton(text="Доступные", callback_data="admin_stock_catalog")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_kb(product_id: int, *, removable: bool, back_callback: str) -> InlineKeyboardMarkup:
    rows = []
    if removable:
        rows.append([InlineKeyboardButton(text="Удалить товар", callback_data=f"admin_remove_{product_id}")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def cancel_flow_kb(back_callback: str = "admin_home") -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отменить", callback_data=f"cancel_flow:{back_callback}", icon_custom_emoji_id=BTN_ICON_CANCEL)]]
    )



def resell_proxy_menu_kb(has_proxy: bool, count: int = 0) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Добавить прокси", callback_data="admin_resell_proxy_set")]]
    if has_proxy:
        rows.append([InlineKeyboardButton(text="Проверить все", callback_data="admin_resell_proxy_ping")])
        for index in range(1, max(0, int(count or 0)) + 1):
            rows.append([
                InlineKeyboardButton(text=f"Проверить #{index}", callback_data=f"admin_resell_proxy_ping:{index - 1}"),
                InlineKeyboardButton(text=f"Удалить #{index}", callback_data=f"admin_resell_proxy_delete:{index - 1}"),
            ])
        rows.append([InlineKeyboardButton(text="Очистить все", callback_data="admin_resell_proxy_clear")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_resell_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def proxy_menu_kb(has_proxy: bool, *, prefix: str = "admin_proxy", back_callback: str = "admin_home") -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="Установить / Заменить", callback_data=f"{prefix}_set")]]
    if has_proxy:
        rows.append([InlineKeyboardButton(text="Проверить пинг", callback_data=f"{prefix}_ping")])
        rows.append([InlineKeyboardButton(text="Удалить прокси", callback_data=f"{prefix}_clear")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def code_keypad_kb(can_submit: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="1", callback_data="code_digit:1"),
            InlineKeyboardButton(text="2", callback_data="code_digit:2"),
            InlineKeyboardButton(text="3", callback_data="code_digit:3"),
        ],
        [
            InlineKeyboardButton(text="4", callback_data="code_digit:4"),
            InlineKeyboardButton(text="5", callback_data="code_digit:5"),
            InlineKeyboardButton(text="6", callback_data="code_digit:6"),
        ],
        [
            InlineKeyboardButton(text="7", callback_data="code_digit:7"),
            InlineKeyboardButton(text="8", callback_data="code_digit:8"),
            InlineKeyboardButton(text="9", callback_data="code_digit:9"),
        ],
        [InlineKeyboardButton(text="0", callback_data="code_digit:0")],
        [
            InlineKeyboardButton(text="Стереть", callback_data="code_backspace"),
            InlineKeyboardButton(text="Очистить", callback_data="code_clear"),
        ],
    ]
    if can_submit:
        rows.append([InlineKeyboardButton(text="Отправить", callback_data="code_submit")])
    rows.append([InlineKeyboardButton(text="Отменить", callback_data="cancel_flow:admin_home", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def purchase_waiting_kb(product_id: int, back_callback: str, *, can_download_tdata: bool = True) -> InlineKeyboardMarkup:
    download_row = [InlineKeyboardButton(text="session+json", callback_data=f"user_download_session:{product_id}")]
    if can_download_tdata:
        download_row.append(InlineKeyboardButton(text="tdata", callback_data=f"user_download_tdata:{product_id}"))
    rows = [
        [InlineKeyboardButton(text='Получить код', callback_data=f"request_code:{product_id}")],
        download_row,
    ]
    if back_callback:
        rows.append([InlineKeyboardButton(text='Назад', callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    rows.append([InlineKeyboardButton(text='В меню', callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def code_received_kb(
    product_id: int,
    *,
    batch_id: str | None = None,
    page: int = 0,
    batch_page: int = 0,
    can_download_tdata: bool = True,
    previous_callback: str | None = None,
    next_callback: str | None = None,
    position: int = 0,
    total: int = 0,
) -> InlineKeyboardMarkup:
    code_callback = f"request_code:{product_id}:{batch_id}:{page}:{batch_page}" if batch_id else f"request_code:{product_id}"
    download_row = [InlineKeyboardButton(text="session+json", callback_data=f"user_download_session:{product_id}")]
    if can_download_tdata:
        download_row.append(InlineKeyboardButton(text="tdata", callback_data=f"user_download_tdata:{product_id}"))
    rows = [
        [InlineKeyboardButton(text='Запросить код снова', callback_data=code_callback)],
        download_row,
    ]
    if total > 1:
        navigation = []
        if previous_callback:
            navigation.append(InlineKeyboardButton(text="<", callback_data=previous_callback))
        navigation.append(InlineKeyboardButton(text=f"{position}/{total}", callback_data="noop"))
        if next_callback:
            navigation.append(InlineKeyboardButton(text=">", callback_data=next_callback))
        rows.append(navigation)
    if batch_id:
        rows.append([InlineKeyboardButton(text='Назад', callback_data=f"purchase_batch:{batch_id}:{page}:{batch_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    else:
        rows.append([InlineKeyboardButton(text='В меню', callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)])
    rows.append([InlineKeyboardButton(text='Связаться с поддержкой', url=settings.support_url, icon_custom_emoji_id=BTN_ICON_SUPPORT)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def stuck_products_kb(stuck_rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    rows = list(stuck_rows)
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def subscription_kb(channel_url: str) -> InlineKeyboardMarkup:
    url = channel_url if channel_url.startswith("http") else f"https://t.me/{channel_url.lstrip('@')}"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Подписаться", url=url)],
            [InlineKeyboardButton(text="Проверить", callback_data="check_sub")],
        ]
    )


def admin_countries_available_kb(
    country_rows: list[list[InlineKeyboardButton]],
    *,
    page: int = 0,
    total_pages: int = 1,
    page_prefix: str = "admin_stock_catalog",
    back_callback: str = "admin_home",
) -> InlineKeyboardMarkup:
    rows = list(country_rows)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"{page_prefix}:{page - 1}"))
    if total_pages > 1:
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"{page_prefix}:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Поиск", callback_data="admin_stock_search")])
    rows.append([InlineKeyboardButton(text="Сортировка", callback_data="admin_stock_sort")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_products_by_country_kb(
    product_rows: list[list[InlineKeyboardButton]],
    *,
    country_id: int,
    page: int,
    total_pages: int,
    catalog_page: int = 0,
) -> InlineKeyboardMarkup:
    rows = list(product_rows)
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="<", callback_data=f"admin_stock_country:{country_id}:{page - 1}:{catalog_page}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{max(total_pages, 1)}", callback_data="noop"))
    if page + 1 < total_pages:
        nav.append(InlineKeyboardButton(text=">", callback_data=f"admin_stock_country:{country_id}:{page + 1}:{catalog_page}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="Назад", callback_data=f"admin_stock_catalog:{catalog_page}", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_detail_kb(
    product_id: int,
    back_callback: str = "admin_stock_catalog",
    *,
    action_back_callback: str | None = None,
    can_terminate_sessions: bool = False,
    can_fetch_code: bool = False,
    can_claim: bool = True,
    can_download_tdata: bool = False,
) -> InlineKeyboardMarkup:
    verify_back_token = admin_product_back_token(action_back_callback or back_callback)
    download_row = [InlineKeyboardButton(text="session+json", callback_data=f"admin_download_session:{product_id}")]
    if can_download_tdata:
        download_row.append(InlineKeyboardButton(text="tdata", callback_data=f"admin_download_tdata:{product_id}"))
    rows = [
        [InlineKeyboardButton(text='Проверить товар', callback_data=f"admin_verify_account:{product_id}:{verify_back_token}")],
        download_row,
    ]
    if can_fetch_code:
        rows.append([InlineKeyboardButton(text='Получить код', callback_data=f"admin_get_code:{product_id}:{verify_back_token}", icon_custom_emoji_id=BTN_ICON_CHECK)])
    if can_terminate_sessions:
        rows.append([InlineKeyboardButton(text='Завершить с3ccuu', callback_data=f"ats_ask:{product_id}:{verify_back_token}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    rows.append([InlineKeyboardButton(text='Удалить товар', callback_data=f"ard1:{product_id}:{verify_back_token}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    rows.append([InlineKeyboardButton(text='Назад', callback_data=back_callback, icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def admin_product_back_token(back_callback: str) -> str:
    if back_callback == "admin_product_search":
        return "s"
    if back_callback.startswith("admin_stock_sold_list:"):
        return "h:" + back_callback.split(":", 1)[1]
    if back_callback.startswith("admin_product_group:"):
        return "g:" + back_callback.split(":", 1)[1]
    if back_callback.startswith("admin_stock_country:"):
        return "c:" + back_callback.split(":", 1)[1]
    if back_callback.startswith("catalog_all_"):
        return "a:" + back_callback.rsplit("_", 1)[1]
    if back_callback.startswith("catalog_country:"):
        return "u:" + back_callback.split(":", 1)[1]
    if back_callback == "catalog_accounts":
        return "u"
    return "x"


def admin_product_search_results_kb(product_rows: list[list[InlineKeyboardButton]]) -> InlineKeyboardMarkup:
    rows = list(product_rows)
    rows.append([InlineKeyboardButton(text="Новый поиск", callback_data="admin_product_search")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_product_detail_callback_for_token(product_id: int, token: str) -> str:
    if token in {"s", "search"}:
        return f"ap:{product_id}:s"
    if token.startswith(("g:", "group:")):
        payload = token.split(":", 1)[1]
        return f"ap:{product_id}:g:{payload}"
    if token.startswith(("c:", "country:")):
        payload = token.split(":", 1)[1]
        return f"ap:{product_id}:c:{payload}"
    if token.startswith(("h:", "sold:")):
        payload = token.split(":", 1)[1]
        return f"ap:{product_id}:h:{payload}"
    if token.startswith(("a:", "public_all:")):
        return f"product_{product_id}:all:{token.split(':', 1)[1]}"
    if token.startswith(("u:", "public_country:")):
        parts = token.split(":")
        if len(parts) == 3:
            return f"product_{product_id}:c{parts[1]}:{parts[2]}"
    if token in {"u", "public_catalog"}:
        return "catalog_accounts"
    if token == "scan":
        return f"scan_err_det:{product_id}"
    return f"admin_stock_product:{product_id}"


def admin_terminate_sessions_step1_kb(product_id: int, back_token: str) -> InlineKeyboardMarkup:
    detail_callback = admin_product_detail_callback_for_token(product_id, back_token)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, завершить", callback_data=f"ats_step2:{product_id}:{back_token}", icon_custom_emoji_id=BTN_ICON_CANCEL)],
            [InlineKeyboardButton(text="Нет", callback_data=detail_callback, icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )


def admin_terminate_sessions_step2_kb(product_id: int, back_token: str) -> InlineKeyboardMarkup:
    detail_callback = admin_product_detail_callback_for_token(product_id, back_token)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, завершить", callback_data=f"ats_go:{product_id}:{back_token}", icon_custom_emoji_id=BTN_ICON_CANCEL)],
            [InlineKeyboardButton(text="Нет", callback_data=detail_callback, icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )


def admin_claim_confirm_kb(product_id: int, back_token: str) -> InlineKeyboardMarkup:
    detail_callback = admin_product_detail_callback_for_token(product_id, back_token)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Да, забрать", callback_data=f"admin_claim:{product_id}:{back_token}", icon_custom_emoji_id=BTN_ICON_CHECK)],
            [InlineKeyboardButton(text="Нет", callback_data=detail_callback, icon_custom_emoji_id=BTN_ICON_BACK)],
        ]
    )


def admin_user_manage_kb(target_user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыть профиль", url=f"tg://user?id={int(target_user_id)}")],
            [InlineKeyboardButton(text="Покупки", callback_data=f"admin_user_purchases:{target_user_id}")],
            [InlineKeyboardButton(text="Управление балансами", callback_data=f"admin_balance_user:{target_user_id}")],
            [InlineKeyboardButton(text="Управление доступом", callback_data=f"admin_user_access:{target_user_id}")],
            [InlineKeyboardButton(text="Новый поиск", callback_data="admin_user_search")],
            [InlineKeyboardButton(text="Назад", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )


def admin_user_search_results_kb(results: list[tuple[int, str, str]]) -> InlineKeyboardMarkup:
    rows = []
    for user_id, username, first_name in results:
        identity = (f"@{username}" if username else (first_name or "Без имени"))[:40]
        rows.append([
            InlineKeyboardButton(
                text=f"{identity} · {int(user_id)}",
                callback_data=f"admin_user_card:{int(user_id)}",
            )
        ])
    rows.append([InlineKeyboardButton(text="Новый поиск", callback_data="admin_user_search")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_market_kb(*, button_visible: bool = True) -> InlineKeyboardMarkup:
    button_text = "\u0421\u043a\u0440\u044b\u0442\u044c \u043a\u043d\u043e\u043f\u043a\u0443 \u041c\u0430\u0440\u043a\u0435\u0442" if button_visible else "\u041e\u0442\u043e\u0431\u0440\u0430\u0436\u0430\u0442\u044c \u043a\u043d\u043e\u043f\u043a\u0443 \u041c\u0430\u0440\u043a\u0435\u0442"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=button_text, callback_data="admin_market_button_toggle")],
        [InlineKeyboardButton(text="Выдать доступ селлеру", callback_data="admin_market_seller_add")],
        [InlineKeyboardButton(text="Селлеры маркета", callback_data="admin_market_sellers")],
        [InlineKeyboardButton(text="Общая комиссия селлеров", callback_data="admin_market_global_commission")],
        [InlineKeyboardButton(text="2FA переавторизации", callback_data="admin_market_2fa")],
        [InlineKeyboardButton(text="Правила для покупателей", callback_data="admin_market_rules")],
        [InlineKeyboardButton(text="Правила для продавцов", callback_data="admin_market_seller_rules")],
        [InlineKeyboardButton(text="Создать страну", callback_data="admin_market_country_add")],
        [InlineKeyboardButton(text="Страны маркета", callback_data="admin_market_countries")],
        [InlineKeyboardButton(text="Статистика маркета", callback_data="admin_market_stats")],
        [InlineKeyboardButton(text="Разделы админки", callback_data="admin_root", icon_custom_emoji_id=BTN_ICON_BACK)],
    ])


def admin_market_stats_kb(period: str = "all") -> InlineKeyboardMarkup:
    period = period if period in {"today", "week", "month", "all"} else "all"

    def label(value: str, title: str) -> str:
        return f"✓ {title}" if period == value else title

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=label("today", "За сегодня"), callback_data="admin_market_stats:today"),
                InlineKeyboardButton(text=label("week", "За неделю"), callback_data="admin_market_stats:week"),
            ],
            [
                InlineKeyboardButton(text=label("month", "За месяц"), callback_data="admin_market_stats:month"),
                InlineKeyboardButton(text=label("all", "За всё время"), callback_data="admin_market_stats:all"),
            ],
            [InlineKeyboardButton(text="Назад", callback_data="admin_market_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")],
        ]
    )

def admin_market_sellers_kb(seller_rows: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = seller_rows or []
    rows.append([InlineKeyboardButton(text="Поиск продавца", callback_data="admin_market_seller_lookup")])
    rows.append([InlineKeyboardButton(text="Выдать доступ", callback_data="admin_market_seller_add")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_market_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_market_seller_card_kb(seller_id: int, *, is_active: bool) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="Товары продавца", callback_data=f"admin_market_seller_products:{seller_id}")],
        [InlineKeyboardButton(text="Комиссия маркета", callback_data=f"admin_market_seller_commission:{seller_id}")],
        [InlineKeyboardButton(text="Холд продавца", callback_data=f"admin_market_seller_hold:{seller_id}")],
        [InlineKeyboardButton(text="Открыть профиль", url=f"tg://user?id={seller_id}")],
        [InlineKeyboardButton(text="Забрать доступ" if is_active else "Вернуть доступ", callback_data=f"admin_market_seller_toggle:{seller_id}", style="danger" if is_active else "success")],
        [InlineKeyboardButton(text="Удалить селлера", callback_data=f"admin_market_seller_delete_ask:{seller_id}", style="danger")],
    ]
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_market_sellers", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def admin_market_countries_kb(country_rows: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = country_rows or []
    rows.append([InlineKeyboardButton(text="Создать страну", callback_data="admin_market_country_add")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="admin_market_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_countries_kb(country_rows: list[list[InlineKeyboardButton]] | None = None) -> InlineKeyboardMarkup:
    rows = country_rows or []
    rows.append([InlineKeyboardButton(text="Подать заявку на продавца", url=settings.support_url, icon_custom_emoji_id=BTN_ICON_SUPPORT, style="success")])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def market_sellers_kb(
    seller_rows: list[list[InlineKeyboardButton]] | None = None,
    *,
    country_id: int | None = None,
    sort_mode: str | None = None,
) -> InlineKeyboardMarkup:
    rows = list(seller_rows or [])
    if country_id is not None:
        rows.append([InlineKeyboardButton(text="Фильтр", callback_data=f"market_seller_sort:{int(country_id)}")])
        if sort_mode:
            rows.append([InlineKeyboardButton(text="Сбросить фильтр", callback_data=f"market_seller_sort_clear:{int(country_id)}", icon_custom_emoji_id=BTN_ICON_CANCEL)])
    rows.append([InlineKeyboardButton(text="Назад", callback_data="market_countries", icon_custom_emoji_id=BTN_ICON_BACK, style="primary")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def seller_market_profile_kb(*, has_description: bool = False, has_price: bool = False) -> InlineKeyboardMarkup:
    price_label = "Изменить цену отдела" if has_price else "Установить цену отдела"
    rows = [
        [InlineKeyboardButton(text="Изменить название отдела", callback_data="seller_market_profile_name")],
        [InlineKeyboardButton(text="Изменить описание", callback_data="seller_market_profile_description")],
        [InlineKeyboardButton(text=price_label, callback_data="seller_market_profile_price")],
    ]
    if has_description:
        rows.append([InlineKeyboardButton(text="Очистить описание", callback_data="seller_market_profile_description_clear")])
    rows.extend([
        [InlineKeyboardButton(text="Назад", callback_data="seller_market_panel", icon_custom_emoji_id=BTN_ICON_BACK)],
        [InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def seller_market_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Добавить товар", callback_data="seller_market_add", style="success")],
        [InlineKeyboardButton(text="Мои товары", callback_data="seller_market_products")],
        [InlineKeyboardButton(text="Отделы маркета", callback_data="seller_market_departments")],
        [InlineKeyboardButton(text="Имя продавца", callback_data="seller_market_name")],
        [InlineKeyboardButton(text="Обновить панель", callback_data="seller_market_panel")],
        [InlineKeyboardButton(text="В меню", callback_data="menu_home", icon_custom_emoji_id=BTN_ICON_HOME)],
    ])
