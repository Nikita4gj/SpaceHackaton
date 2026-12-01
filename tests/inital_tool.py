from typing import Literal
import requests

CURRENCIES = ("USD", "EUR", "RUB")

def get_exchange_rate(currency: Literal["USD", "EUR", "RUB"], date: str = "today") -> dict:
    """Курс валюты Нацбанка РБ к BYN. Вызывай, когда спрашивают про курс, доллар, евро, рубль."""
    if currency not in CURRENCIES:
        return {"error": f"валюта {currency!r} не поддерживается, нужна одна из {CURRENCIES}"}

    params = {"parammode": 2}                    # ← вот это обязательно
    if date not in ("", "today", None):
        params["ondate"] = date                  # ← дата тоже идёт сюда

    try:
        r = requests.get(f"https://api.nbrb.by/exrates/rates/{currency}",
                         params=params, timeout=5)
        r.raise_for_status()
        d = r.json()
    except Exception as exc:
        return {"error": f"НБРБ недоступен: {exc}"}
    finally:
        return d['Cur_OfficialRate']