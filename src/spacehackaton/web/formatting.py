"""Форматирование денег и счетов для интерфейса."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

# prepare_payment пишет в документ числовой код ISO 4217 ("933"), а документы банка — буквенный
# ("BYN"). В интерфейсе показываем буквенный, иначе сумма выглядит как «1 200,00 933».
_ISO_NUMERIC_TO_ALPHA = {"933": "BYN", "643": "RUB", "840": "USD", "978": "EUR"}


def display_currency(code: str | None) -> str:
    cleaned = (code or "").strip().upper()
    return _ISO_NUMERIC_TO_ALPHA.get(cleaned, cleaned) or "BYN"


def format_money(value: Decimal | str | None, currency: str = "BYN") -> str:
    """Форматирует денежную сумму с табличным разделителем тысяч."""
    if value is None:
        return f"0,00 {currency}"
    amount = Decimal(str(value))
    sign = "-" if amount < 0 else ""
    abs_val = abs(amount)
    whole, frac = f"{abs_val:.2f}".split(".")
    grouped = f"{int(whole):,}".replace(",", " ")
    return f"{sign}{grouped},{frac} {currency}".strip()


def try_format_money(value: object, currency: str | None = "BYN") -> str | None:
    """Как format_money, но для данных из ответов инструментов: мусор → None, а не исключение."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return format_money(Decimal(str(value)), display_currency(currency))
    except (InvalidOperation, ValueError):
        return None


def short_account(account_number: str) -> str:
    """Короткая маска расчётного счёта."""
    if len(account_number) <= 10:
        return account_number
    return f"{account_number[:4]}...{account_number[-4:]}"
