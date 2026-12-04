from __future__ import annotations

import ast
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shopbot.app import build_purchase_batch_account_rows, build_resell_accepted_phone_log_messages, cart_continue_callback_from_back_callback, crypto_invoice_kb, topup_currency, topup_fee_percent_text, topup_payment_amount, xrocket_invoice_kb
from shopbot.keyboards import (
    cart_edit_group_kb,
    cart_edit_list_kb,
    cart_kb,
    catalog_home_kb,
    main_menu_kb,
    premium_periods_kb,
    product_detail_kb,
    open_cart_kb,
    product_group_cart_kb,
    product_group_detail_kb,
    product_list_kb,
    purchase_batch_kb,
    purchase_history_detail_kb,
    service_detail_kb,
    stars_packages_kb,
    topup_methods_kb,
)


def buttons(markup):
    return [button for row in markup.inline_keyboard for button in row]


def by_callback(markup, callback_data: str):
    for button in buttons(markup):
        if button.callback_data == callback_data:
            return button
    raise AssertionError(f"button not found: {callback_data}")


def assert_back_is_primary(markup) -> None:
    back_buttons = [button for button in buttons(markup) if "Назад" in button.text]
    assert back_buttons, "back button is missing"
    assert all(button.style == "primary" for button in back_buttons)


def assert_all_back_buttons_are_primary() -> None:
    back_prefix = "\u041d\u0430\u0437\u0430\u0434"
    missing: list[str] = []
    for relative_path in ("shopbot/keyboards.py", "shopbot/app.py"):
        source = (ROOT_DIR / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=relative_path)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if not (
                isinstance(func, ast.Name) and func.id == "InlineKeyboardButton"
            ):
                continue
            keywords = {item.arg: item.value for item in node.keywords if item.arg}
            text_node = keywords.get("text")
            text = text_node.value if isinstance(text_node, ast.Constant) else None
            if isinstance(text, str) and text.startswith(back_prefix):
                style_node = keywords.get("style")
                style = style_node.value if isinstance(style_node, ast.Constant) else None
                if style != "primary":
                    missing.append(f"{relative_path}:{node.lineno}")
    assert not missing, "back buttons without primary style: " + ", ".join(missing)
def assert_closed_resell_button_uses_alert() -> None:
    source = (ROOT_DIR / "shopbot/app.py").read_text(encoding="utf-8")
    start = source.index('async def menu_sell(')
    end = source.index('@dp.callback_query', start)
    handler = source[start:end]
    closed_condition = 'if not is_admin(user_id) and not await is_resell_enabled():'
    closed_alert = 'await safe_callback_answer(query, "Скуп закрыт", show_alert=True)'
    self_service_start = 'await state.set_state(UserSellerAccessStates.waiting_text)'
    assert closed_condition in handler
    assert closed_alert in handler
    assert handler.index(closed_condition) < handler.index(self_service_start)


def main() -> None:
    assert_all_back_buttons_are_primary()
    assert_closed_resell_button_uses_alert()

    menu = main_menu_kb(False)
    assert menu.inline_keyboard[0][0].callback_data == "menu_buy"
    assert menu.inline_keyboard[0][0].style == "success"
    assert menu.inline_keyboard[1][0].callback_data == "menu_sell"
    assert menu.inline_keyboard[1][0].style == "primary"

    cart_without_promo = cart_kb(can_checkout=True)
    assert by_callback(cart_without_promo, "cart_checkout").style == "success"
    assert by_callback(cart_without_promo, "cart_promo_apply").text == "Ввести промокод"
    cart_with_promo = cart_kb(can_checkout=True, promo_applied=True)
    assert by_callback(cart_with_promo, "cart_promo_remove").text == "Убрать промокод"
    assert by_callback(service_detail_kb("service_buy:test", "menu_catalog"), "service_buy:test").style == "success"

    detail = product_detail_kb(10, can_buy=True, back_callback="catalog")
    assert by_callback(detail, "buy_10").style == "success"
    assert by_callback(detail, "cart_add:10").style == "success"
    assert_back_is_primary(detail)

    group = product_group_detail_kb(11, can_buy=True, back_callback="catalog")
    assert by_callback(group, "cart_picker_open:11:1").style == "success"
    assert_back_is_primary(group)

    picker = product_group_cart_kb(11, selected_qty=2, max_qty=5, back_callback="catalog")
    assert by_callback(picker, "cart_add_group_qty:11:2").style == "success"
    assert_back_is_primary(picker)

    added_to_cart = open_cart_kb("catalog_country:1:0")
    assert by_callback(added_to_cart, "catalog_country:1:0").text == "Продолжить покупки"
    assert by_callback(added_to_cart, "catalog_country:1:0").style == "primary"
    assert by_callback(added_to_cart, "menu_cart").text == "Открыть корзину"
    assert by_callback(added_to_cart, "menu_cart").style == "success"
    assert cart_continue_callback_from_back_callback("product_group:11:c1:3") == "catalog_country:1:3"
    assert cart_continue_callback_from_back_callback("product_group:11:all:2") == "catalog_all_2"

    shop_back_markups = [
        catalog_home_kb([]),
        premium_periods_kb(),
        stars_packages_kb([50]),
        service_detail_kb("buy", "catalog"),
        product_list_kb(prefix="p", product_rows=[], page=0, total_pages=1, back_callback="catalog"),
        cart_edit_list_kb([], page=0, total_pages=1),
        cart_edit_group_kb(1, quantity=1, max_quantity=2, page=0, editable=True),
        purchase_history_detail_kb(0),
        purchase_batch_kb(batch_id="b", page=0, can_bulk_download=False),
    ]
    for markup in shop_back_markups:
        assert_back_is_primary(markup)

    purchases = [
        {
            "purchase_id": index,
            "title": '<tg-emoji emoji-id="5913274246867456342">🇷🇺</tg-emoji> RU | 14+ Дней Отлега | Чистые',
            "phone": f"79{index:09d}",
            "code_fetched_at": "2026-08-22T00:00:00+00:00" if index == 57 else None,
        }
        for index in range(1, 59)
    ]
    account_rows, batch_page, total_pages = build_purchase_batch_account_rows(
        purchases,
        batch_id="a" * 32,
        history_page=12,
        batch_page=7,
    )
    assert len(account_rows) == 2
    assert batch_page == 7
    assert total_pages == 8
    assert account_rows[0][0].text == "57. 79000000057"
    assert account_rows[0][0].icon_custom_emoji_id == "5262677325333416635"
    assert account_rows[1][0].text == "58. 79000000058"
    assert account_rows[1][0].icon_custom_emoji_id is None
    large_batch_markup = purchase_batch_kb(
        batch_id="a" * 32,
        page=12,
        account_rows=account_rows,
        can_bulk_download=True,
        batch_page=batch_page,
        batch_total_pages=total_pages,
    )
    assert all(
        len((button.callback_data or "").encode("utf-8")) <= 64
        for button in buttons(large_batch_markup)
    )
    assert len(large_batch_markup.inline_keyboard) <= 7

    crypto_pay = crypto_invoice_kb("invoice", "https://t.me/CryptoBot")
    assert next(button for button in buttons(crypto_pay) if button.url).style == "success"
    rocket_pay = xrocket_invoice_kb("https://t.me/xrocket")
    assert next(button for button in buttons(rocket_pay) if button.url).style == "success"
    assert by_callback(rocket_pay, "menu_home").text == "В меню"
    heleket_pay = xrocket_invoice_kb("https://pay.example", "Heleket", preserve_receipt=True)
    assert next(button for button in buttons(heleket_pay) if button.url).style == "success"
    assert by_callback(heleket_pay, "payment_receipt_menu").text == "В меню"

    topup_methods = topup_methods_kb(True, xrocket_enabled=True, heleket_enabled=True, other_enabled=False)
    assert by_callback(topup_methods, "topup_method:heleket").text == "Heleket +2%"
    assert topup_currency("heleket") == "USD"
    assert topup_fee_percent_text("heleket") == "2%"
    assert topup_payment_amount(1.0, "heleket") == 1.02

    accepted_phone_messages = build_resell_accepted_phone_log_messages(
        [f"+7900000{index:04d}" for index in range(100)],
        seller_id=8174953396,
    )
    assert len(accepted_phone_messages) == 3
    assert "1/3" in accepted_phone_messages[0]
    assert "3/3" in accepted_phone_messages[2]
    assert "<code>8174953396</code>" in accepted_phone_messages[0]
    assert accepted_phone_messages[0].count(",") == 39
    assert accepted_phone_messages[2].count(",") == 19

    print("shop button styles: OK")


if __name__ == "__main__":
    main()
