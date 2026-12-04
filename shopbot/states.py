from aiogram.fsm.state import State, StatesGroup


class AdminAddProductStates(StatesGroup):
    waiting_add_method = State()  # Выбор: номер+код или файл сессии
    waiting_session_file = State()  # Загрузка одного .session файла
    waiting_bulk_sessions = State()  # Загрузка нескольких .session файлов
    waiting_bulk_password = State()  # Общий пароль 2FA для всех сессий
    waiting_phone = State()
    waiting_code = State()
    waiting_password = State()
    waiting_country = State()
    waiting_country_search = State()
    waiting_department = State()
    waiting_title = State()
    waiting_price = State()
    waiting_description = State()
    waiting_extra_code = State()
    waiting_duplicate_confirm = State()


class AdminTopUpStates(StatesGroup):
    waiting_user_id = State()
    waiting_amount = State()


class AdminProxyStates(StatesGroup):
    waiting_proxy_input = State()


class AdminResellProxyStates(StatesGroup):
    waiting_proxy_input = State()


class AdminWorkoutProxyStates(StatesGroup):
    waiting_proxy_input = State()


class AdminResellReauthSettingsStates(StatesGroup):
    waiting_2fa_password = State()


class AdminResellRefreshStates(StatesGroup):
    waiting_department = State()
    waiting_sale_method = State()
    waiting_archive = State()
    waiting_raw_pair = State()
    waiting_code_phone = State()
    waiting_code = State()
    waiting_code_password = State()


class AdminResellDepartmentStates(StatesGroup):
    waiting_title = State()
    waiting_requirements = State()
    waiting_price = State()
    waiting_edit_price = State()
    waiting_edit_requirements = State()


class AdminResellPayoutStates(StatesGroup):
    waiting_amount = State()



class AdminMarketStates(StatesGroup):
    waiting_seller_id = State()
    waiting_seller_lookup = State()
    waiting_global_commission = State()
    waiting_seller_commission = State()
    waiting_market_hold_release = State()
    waiting_market_rules = State()
    waiting_market_seller_rules = State()
    waiting_market_2fa_password = State()
    waiting_country_name = State()
    waiting_country_edit = State()
    waiting_upload_country = State()
    waiting_upload_price = State()
    waiting_upload_method = State()
    waiting_upload_archive = State()
    waiting_code_phone = State()
    waiting_code = State()
    waiting_code_password = State()
class AdminCardsStates(StatesGroup):
    waiting_cards_text = State()
    waiting_switch_time = State()


class AdminCatalogStates(StatesGroup):
    waiting_country_query = State()
    waiting_country_name = State()
    waiting_country_edit = State()
    waiting_country_rename = State()
    waiting_country_rename_icon = State()
    waiting_department_title = State()
    waiting_department_price = State()
    waiting_department_description = State()
    waiting_department_extra_code = State()

class AdminEditProductGroupStates(StatesGroup):
    waiting_new_value = State()

class AdminSearchUserStates(StatesGroup):
    waiting_user_query = State()

class AdminSearchProductStates(StatesGroup):
    waiting_product_query = State()


class AdminPromoStates(StatesGroup):
    waiting_code = State()
    waiting_activation_limit = State()
    waiting_discount_percent = State()


class AdminStockStates(StatesGroup):
    waiting_country_query = State()

class AdminDropsStates(StatesGroup):
    waiting_user_id = State()

class UserTopUpStates(StatesGroup):
    waiting_amount = State()
    waiting_receipt = State()


class UserCaptchaStates(StatesGroup):
    waiting_code = State()


class UserBalanceStates(StatesGroup):
    waiting_exchange_amount = State()
    waiting_withdraw_target = State()
    waiting_withdraw_amount = State()


class UserSellerAccessStates(StatesGroup):
    waiting_text = State()



class UserMarketSellerAccessStates(StatesGroup):
    waiting_text = State()


class UserMarketSellerProfileStates(StatesGroup):
    waiting_seller_name = State()
    waiting_display_name = State()
    waiting_description = State()
    waiting_price = State()
    waiting_department_create_title = State()
    waiting_department_create_price = State()

class UserCartStates(StatesGroup):
    waiting_group_quantity = State()
    waiting_edit_quantity = State()
    waiting_market_department_quantity = State()
    waiting_market_seller_search = State()
    waiting_promo_code = State()


class UserCatalogStates(StatesGroup):
    waiting_country_query = State()


class ServiceOrderStates(StatesGroup):
    waiting_stars_quantity = State()
    waiting_recipient = State()


class AdminScanStates(StatesGroup):
    waiting_interval = State()
    waiting_limit = State()


class AdminBroadcastStates(StatesGroup):
    waiting_text = State()


class AdminBlockUserStates(StatesGroup):
    waiting_user_id = State()


class AdminCleanStates(StatesGroup):
    waiting_action = State()
    waiting_confirm = State()


class AdminWorkoutStates(StatesGroup):
    waiting_bulk_sessions = State()
    waiting_price = State()
    waiting_description = State()



class AdminFragmentServiceStates(StatesGroup):
    waiting_stars_rate = State()
    waiting_premium_price = State()
    waiting_description = State()
class UserWorkoutStates(StatesGroup):
    waiting_quantity = State()

class UserMirrorStates(StatesGroup):
    waiting_username = State()

class AdminReferralStates(StatesGroup):
    waiting_default_percent = State()
    waiting_override = State()
    waiting_balance_user_id = State()
    waiting_balance_amount = State()
    waiting_balance_confirm = State()
