from __future__ import annotations

import html


def availability_label(enabled: bool) -> str:
    return "✅ Открыт" if enabled else "❌ Закрыт"


def admin_availability_label(enabled: bool) -> str:
    return "✅ Включён" if enabled else "❌ Выключен"



def department_requirements_blockquote(requirements: object, *, fallback: str = '') -> str:
    text = str(requirements or '').strip()
    if not text:
        text = str(fallback or '').strip()
    if not text:
        return ''

    normalized = '\n'.join(line.rstrip() for line in text.splitlines()).strip()
    if not normalized:
        return ''
    return f'<blockquote>{html.escape(normalized)}</blockquote>'


def build_admin_home_text(enabled: bool) -> str:
    return (
        "<b>Админка скупа</b>\n\n"
        f"<b>Статус скупа:</b> {admin_availability_label(enabled)}\n\n"
        "Здесь находятся функции работы с аккаунтами и отдельный прокси скупа."
    )


def format_reauth_2fa_status(password: str | None) -> str:
    value = (password or "").strip()
    return "не меняется" if not value else f"установлен ({len(value)} симв.)"


def build_reauth_settings_text(password: str | None) -> str:
    return (
        "⚙️ <b>Настройки переавторизации</b>\n\n"
        f"<b>2FA при переавторизации:</b> {format_reauth_2fa_status(password)}\n\n"
        "<code>-</code> = не менять 2FA после переавторизации.\n"
        "Любое другое значение = установить/сменить 2FA на него."
    )


def build_resell_proxy_text(proxy: object, format_summary) -> str:
    proxies = proxy if isinstance(proxy, list) else ([proxy] if proxy else [])
    if not proxies:
        summary = "Прокси не заданы."
    else:
        blocks = []
        for index, item in enumerate(proxies, 1):
            blocks.append(f"#{index}\n{format_summary(item)}")
        summary = "\n\n".join(blocks)
    return (
        "<b>Прокси скупа</b>\n\n"
        "Используется только для функций скупа и перевыпуска аккаунтов.\n"
        "Прокси распределяются по аккаунтам равномерно: если потоков больше, чем прокси, один прокси обслуживает несколько потоков.\n\n"
        f"<b>Всего прокси:</b> {len(proxies)}\n\n"
        f"<code>{html.escape(summary)}</code>"
    )
