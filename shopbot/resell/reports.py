from __future__ import annotations


PRIVATE_REQUIREMENT_REASONS = frozenset({
    "blocklist_limit",
    "chat_count_limit",
    "contact_count_limit",
})
PRIVATE_REQUIREMENT_MESSAGE = "Аккаунт не соответствует требованиям"


def clean_seller_error(error: object) -> str:
    """Convert an internal refresh error into a compact readable message."""
    text = " ".join(str(error or "Неизвестная ошибка").split())
    for prefix in ("RuntimeError: ", "RPCError: ", "Account rejected: "):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    replacements = {
        "2FA is enabled but no password was supplied in JSON": "На аккаунте включена 2FA, но пароль не указан в JSON",
        "2FA was not enabled after Telegram password update": "Не удалось включить 2FA",
        "Cannot send requests while disconnected": "Клиент Telegram отключился во время операции",
    }
    text = replacements.get(text, text)
    return text[:500] or "Неизвестная ошибка"


def public_resell_error(error: object, *, reason_code: object = "") -> str:
    code = str(reason_code or getattr(error, "reason_code", "") or "").strip()
    if code in PRIVATE_REQUIREMENT_REASONS:
        return PRIVATE_REQUIREMENT_MESSAGE
    return clean_seller_error(error)


def report_result_error(result: dict, *, audience: str) -> str:
    if audience == "seller":
        return public_resell_error(result.get("error"), reason_code=result.get("reason_code"))
    if audience != "internal":
        raise ValueError(f"Unknown resell report audience: {audience}")
    return clean_seller_error(result.get("error"))


def build_batch_error_report_chunks(
    results: list[dict],
    *,
    limit: int = 3400,
    audience: str = "internal",
) -> list[str]:
    failed = [result for result in results if not result.get("ok")]
    if not failed:
        return []

    lines = [
        f"ERROR | {str(result.get('label') or 'account')} | {report_result_error(result, audience=audience)}"
        for result in failed
    ]
    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in lines:
        extra_len = len(line) + 1
        if current and current_len + extra_len > limit:
            chunks.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += extra_len
    if current:
        chunks.append("\n".join(current))
    return chunks


def build_batch_error_report_text(results: list[dict], *, audience: str = "internal") -> str:
    chunks = build_batch_error_report_chunks(results, limit=100_000, audience=audience)
    return "\n".join(chunks).strip() + ("\n" if chunks else "")
