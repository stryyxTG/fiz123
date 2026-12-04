from __future__ import annotations

import re


RUSSIAN_PHONE_HINT = "+79XXXXXXXXX"


class UnsupportedResellPhoneError(RuntimeError):
    """The resell flow only accepts supported Telegram account phone countries."""

    status = "unsupported_phone_country"


def normalized_phone_digits(value: object) -> str:
    digits = "".join(char for char in str(value or "") if char.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    # Accept the domestic Russian/Kazakhstan notation starting with 8.
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return digits


def resell_phone_country(value: object) -> str:
    """Return ru, kz, or unsupported using the shared +7 numbering zone."""

    digits = normalized_phone_digits(value)
    if len(digits) != 11:
        return "unsupported"
    if digits.startswith("79"):
        return "ru"
    if digits.startswith(("76", "77")):
        return "kz"
    return "unsupported"


def require_russian_resell_phone(value: object) -> str:
    country = resell_phone_country(value)
    if country == "ru":
        return "+" + normalized_phone_digits(value)
    if country == "kz":
        raise UnsupportedResellPhoneError(
            "Номера Казахстана (+76 и +77) скуп не принимает. "
            f"Нужен российский номер {RUSSIAN_PHONE_HINT}."
        )
    raise UnsupportedResellPhoneError(
        f"Скуп принимает только российские номера в формате {RUSSIAN_PHONE_HINT}."
    )


COUNTRY_PHONE_PREFIXES: dict[str, tuple[str, ...]] = {
    "ru": ("79",),
    "kz": ("76", "77"),
    "ua": ("380",),
    "by": ("375",),
    "uz": ("998",),
    "kg": ("996",),
    "tj": ("992",),
    "tm": ("993",),
    "am": ("374",),
    "az": ("994",),
    "ge": ("995",),
    "md": ("373",),
    "tr": ("90",),
    "in": ("91",),
    "id": ("62",),
    "vn": ("84",),
    "th": ("66",),
    "cn": ("86",),
    "us": ("1",),
    "ca": ("1",),
    "gb": ("44",),
    "de": ("49",),
    "fr": ("33",),
    "it": ("39",),
    "es": ("34",),
    "pl": ("48",),
    "nl": ("31",),
    "br": ("55",),
    "mx": ("52",),
    "ar": ("54",),
    "eg": ("20",),
    "ng": ("234",),
    "pk": ("92",),
    "bd": ("880",),
}



SUPPORTED_MARKET_PHONE_COUNTRIES: tuple[tuple[str, str], ...] = (
    ("ru", "🇷🇺 Россия"),
    ("kz", "🇰🇿 Казахстан"),
    ("ua", "🇺🇦 Украина"),
    ("by", "🇧🇾 Беларусь"),
    ("uz", "🇺🇿 Узбекистан"),
    ("kg", "🇰🇬 Кыргызстан"),
    ("tj", "🇹🇯 Таджикистан"),
    ("tm", "🇹🇲 Туркменистан"),
    ("am", "🇦🇲 Армения"),
    ("az", "🇦🇿 Азербайджан"),
    ("ge", "🇬🇪 Грузия"),
    ("md", "🇲🇩 Молдова"),
    ("tr", "🇹🇷 Турция"),
    ("in", "🇮🇳 Индия"),
    ("id", "🇮🇩 Индонезия"),
    ("vn", "🇻🇳 Вьетнам"),
    ("th", "🇹🇭 Таиланд"),
    ("cn", "🇨🇳 Китай"),
    ("us", "🇺🇸 США"),
    ("ca", "🇨🇦 Канада"),
    ("gb", "🇬🇧 Великобритания"),
    ("de", "🇩🇪 Германия"),
    ("fr", "🇫🇷 Франция"),
    ("it", "🇮🇹 Италия"),
    ("es", "🇪🇸 Испания"),
    ("pl", "🇵🇱 Польша"),
    ("nl", "🇳🇱 Нидерланды"),
    ("br", "🇧🇷 Бразилия"),
    ("mx", "🇲🇽 Мексика"),
    ("ar", "🇦🇷 Аргентина"),
    ("eg", "🇪🇬 Египет"),
    ("ng", "🇳🇬 Нигерия"),
    ("pk", "🇵🇰 Пакистан"),
    ("bd", "🇧🇩 Бангладеш"),
)

_SUPPORTED_MARKET_PHONE_COUNTRY_LABELS = dict(SUPPORTED_MARKET_PHONE_COUNTRIES)


def normalize_market_country_phone_code(value: object) -> str:
    code = str(value or "").strip().casefold()
    return code if code in COUNTRY_PHONE_PREFIXES else ""


def market_country_phone_code_label(code: object) -> str:
    normalized = normalize_market_country_phone_code(code)
    return _SUPPORTED_MARKET_PHONE_COUNTRY_LABELS.get(normalized, "авто по названию")


def supported_market_country_options() -> tuple[tuple[str, str], ...]:
    return SUPPORTED_MARKET_PHONE_COUNTRIES

COUNTRY_ALIASES: dict[str, str] = {
    "россия": "ru", "russia": "ru", "ru": "ru", "🇷🇺": "ru",
    "казахстан": "kz", "kazakhstan": "kz", "kz": "kz", "🇰🇿": "kz",
    "украина": "ua", "ukraine": "ua", "ua": "ua", "🇺🇦": "ua",
    "беларусь": "by", "белоруссия": "by", "belarus": "by", "by": "by", "🇧🇾": "by",
    "узбекистан": "uz", "uzbekistan": "uz", "uz": "uz", "🇺🇿": "uz",
    "киргизия": "kg", "кыргызстан": "kg", "kyrgyzstan": "kg", "kg": "kg", "🇰🇬": "kg",
    "таджикистан": "tj", "tajikistan": "tj", "tj": "tj", "🇹🇯": "tj",
    "туркменистан": "tm", "turkmenistan": "tm", "tm": "tm", "🇹🇲": "tm",
    "армения": "am", "armenia": "am", "am": "am", "🇦🇲": "am",
    "азербайджан": "az", "azerbaijan": "az", "az": "az", "🇦🇿": "az",
    "грузия": "ge", "georgia": "ge", "ge": "ge", "🇬🇪": "ge",
    "молдова": "md", "moldova": "md", "md": "md", "🇲🇩": "md",
    "турция": "tr", "turkey": "tr", "tr": "tr", "🇹🇷": "tr",
    "индия": "in", "india": "in", "in": "in", "🇮🇳": "in",
    "индонезия": "id", "indonesia": "id", "id": "id", "🇮🇩": "id",
    "вьетнам": "vn", "vietnam": "vn", "vn": "vn", "🇻🇳": "vn",
    "таиланд": "th", "thailand": "th", "th": "th", "🇹🇭": "th",
    "китай": "cn", "china": "cn", "cn": "cn", "🇨🇳": "cn",
    "сша": "us", "usa": "us", "united states": "us", "us": "us", "🇺🇸": "us",
    "канада": "ca", "canada": "ca", "ca": "ca", "🇨🇦": "ca",
    "великобритания": "gb", "британия": "gb", "uk": "gb", "gb": "gb", "🇬🇧": "gb",
    "германия": "de", "germany": "de", "de": "de", "🇩🇪": "de",
    "франция": "fr", "france": "fr", "fr": "fr", "🇫🇷": "fr",
    "италия": "it", "italy": "it", "it": "it", "🇮🇹": "it",
    "испания": "es", "spain": "es", "es": "es", "🇪🇸": "es",
    "польша": "pl", "poland": "pl", "pl": "pl", "🇵🇱": "pl",
    "нидерланды": "nl", "голландия": "nl", "netherlands": "nl", "nl": "nl", "🇳🇱": "nl",
    "бразилия": "br", "brazil": "br", "br": "br", "🇧🇷": "br",
    "мексика": "mx", "mexico": "mx", "mx": "mx", "🇲🇽": "mx",
    "аргентина": "ar", "argentina": "ar", "ar": "ar", "🇦🇷": "ar",
    "египет": "eg", "egypt": "eg", "eg": "eg", "🇪🇬": "eg",
    "нигерия": "ng", "nigeria": "ng", "ng": "ng", "🇳🇬": "ng",
    "пакистан": "pk", "pakistan": "pk", "pk": "pk", "🇵🇰": "pk",
    "бангладеш": "bd", "bangladesh": "bd", "bd": "bd", "🇧🇩": "bd",
}


def market_country_code(name: object = "", icon_text: object = "") -> str:
    values = [str(name or ""), str(icon_text or "")]
    for value in values:
        normalized = " ".join(value.strip().casefold().split())
        if normalized in COUNTRY_ALIASES:
            return COUNTRY_ALIASES[normalized]
        parts = [part for part in re.split(r"[\s,/|;:()\[\]{}<>·._-]+", normalized) if part]
        for part in parts:
            if part in COUNTRY_ALIASES:
                return COUNTRY_ALIASES[part]
    return ""


def normalize_market_phone(value: object) -> str:
    digits = normalized_phone_digits(value)
    if not digits:
        raise UnsupportedResellPhoneError("Не удалось прочитать номер аккаунта.")
    return "+" + digits


def market_phone_matches_country(value: object, *, country_name: object = "", icon_text: object = "", phone_country_code: object = "") -> bool:
    code = normalize_market_country_phone_code(phone_country_code) or market_country_code(country_name, icon_text)
    if not code:
        return True
    digits = normalized_phone_digits(value)
    prefixes = COUNTRY_PHONE_PREFIXES.get(code)
    return bool(prefixes and any(digits.startswith(prefix) for prefix in prefixes))


def require_market_country_phone(value: object, *, country_name: object = "", icon_text: object = "", phone_country_code: object = "") -> str:
    phone = normalize_market_phone(value)
    if market_phone_matches_country(phone, country_name=country_name, icon_text=icon_text, phone_country_code=phone_country_code):
        return phone
    name = str(country_name or "").strip() or "выбранной страны"
    raise UnsupportedResellPhoneError(f"Номер {phone} не подходит для страны «{name}».")
