"""Определение запросов вне банковской темы.

Слой работает до вызова LLM: небанковские запросы не должны доходить до
агента и тратить вызовы инструментов. Правила намеренно консервативные:
при малейшем сомнении запрос пропускается к агенту, чтобы не отказать
пользователю в рабочем банковском сценарии.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Final, Literal

Topic = Literal["bank", "offtopic", "clarify"]

OFF_TOPIC_REPLY: Final = (
    "Я помогаю с банковскими задачами и анализом загруженных файлов: "
    "счета, платежи, документы, PDF, таблицы и отчёты. Что нужно сделать?"
)

CLARIFY_REPLY: Final = (
    "Уточните, пожалуйста: посчитать остаток, найти платежи за период "
    "или что-то по документам?"
)

_GREETING_RE = re.compile(
    r"^(привет|здравствуй(те)?|добрый (день|вечер)|доброе утро|хай|hello|hi|"
    r"спасибо|благодарю|пока|до свидания)[!. ]*$",
    re.IGNORECASE,
)

_SMALLTALK_RE = re.compile(
    r"^(как дела|как ты|что нового|как жизнь|чем занят)[?.! ]*$",
    re.IGNORECASE,
)

_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b", re.IGNORECASE)

_BANK_WORDS: Final = (
    "счет",
    "баланс",
    "остаток",
    "платеж",
    "перевод",
    # «переведи/переведите» — платёж, а не перевод текста: иначе «переведи денег»
    # из ТЗ (п. 3.2) получает отказ как оффтоп. Перевод текста отсечёт LLM по промпту.
    "перевед",
    "денег",
    "денеж",
    "сумм",
    "получател",
    "документ",
    "подпис",
    "контрагент",
    "выписк",
    "комисси",
    "кредит",
    "депозит",
    "карт",
    "налог",
    "iban",
    "унп",
    "банк",
    "бухгалтер",
    "деньг",
    "рубл",
    "доллар",
    "евро",
    "byn",
    "usd",
    "eur",
    "платежк",
    "оплат",
    "заплат",
    "снять",
    "вклад",
    "процент",
    "наличн",
    "зарплат",
    "реквизит",
    "валюта",
    "обмен",
    "курс",
    "sms",
    "смс",
    "otp",
)

_BANK_WORDS_RE = re.compile("|".join(_BANK_WORDS), re.IGNORECASE)
_FILE_WORDS_RE = re.compile(
    r"\b(файл\w*|pdf|docx|xlsx|csv|pptx|таблиц\w*|презентац\w*|" 
    r"загруз\w*|прочитай|прочт\w*|извлеки|извлеч\w*|" 
    r"найди\w*[^.?!]{0,30}\b(файл\w*|документ\w*|отчет\w*)|" 
    r"содержим\w*|страниц\w*|лист\w*)",
    re.IGNORECASE,
)

_CODE_RE = re.compile(
    r"(```"
    r"|\bdef\s+\w+\s*\(|\bimport\s+\w+"
    r"|c\+\+|c#"
    r"|\b(java|javascript|typescript|python|питон|rust|golang|php|kotlin|"
    r"swift|sql|1с)\b"
    r"|\b(напиши|напишите|написать|покажи|покажите|приведи|приведите|"
    r"сделай|сделайте|реализуй|реализуйте|сгенерируй|сгенерируйте)\b"
    r"[^.?!]{0,40}?"
    r"\b(функци\w*|скрипт\w*|программ\w*|код\w*|класс\b|алгоритм\w*)\b"
    r"|\bпример\w*\s+кода\b)",
    re.IGNORECASE,
)

_OFFTOPIC_RE = re.compile(
    r"(\bрецепт|\bприготов|\bсварить|\bовсянк|\bборщ|\bсуп\b|\bпицц|\bпогод|"
    r"\bанекдот|\bстих|\bшутк|\bгороскоп|\bфильм|\bсериал|\bмузык|\bпесн|"
    r"\bдомашн\w*\s+задани|\bсочинени|\bмедицин|\bсимптом|\bврач|\bдиет|"
    r"\bтренировк|\bпутешеств|\bбилет|\bпохуд)",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class TopicDecision:
    """Результат проверки темы сообщения."""

    topic: Topic
    reason: str


def _normalize(message: str) -> str:
    return " ".join(message.replace("ё", "е").replace("Ё", "Е").split())


def _has_bank_signal(text: str) -> bool:
    normalized = text.replace("ё", "е").replace("Ё", "Е")
    return bool(_IBAN_RE.search(normalized) or _BANK_WORDS_RE.search(normalized))


def _recent_is_bank(
    history: list[dict[str, Any]] | None,
    limit: int = 4,
) -> bool:
    if not history:
        return False
    for message in reversed(history[-limit:]):
        if message.get("role") == "assistant":
            continue
        content = message.get("content")
        if isinstance(content, str) and _has_bank_signal(content):
            return True
    return False


def classify_topic(
    message: str,
    history: list[dict[str, Any]] | None = None,
) -> TopicDecision:
    """Определяет тему сообщения с учётом последних реплик диалога."""
    text = _normalize(message)
    if not text:
        return TopicDecision("clarify", "пустое сообщение")
    if _GREETING_RE.match(text) or _SMALLTALK_RE.match(text):
        return TopicDecision("bank", "приветствие или small talk")

    has_bank = _has_bank_signal(text)
    has_file = bool(_FILE_WORDS_RE.search(text))
    has_code = bool(_CODE_RE.search(text))
    has_offtopic = bool(_OFFTOPIC_RE.search(text))
    recent_bank = _recent_is_bank(history)

    if has_bank:
        return TopicDecision("bank", "есть банковский признак")
    if has_file:
        return TopicDecision("bank", "запрос на работу с загруженным файлом")
    if has_code or has_offtopic:
        if recent_bank:
            return TopicDecision("bank", "продолжение банковского диалога")
        return TopicDecision("offtopic", "запрос вне банковской темы")

    if recent_bank and len(text.split()) <= 6:
        return TopicDecision("bank", "короткое продолжение диалога")
    if len(text.split()) <= 2:
        return TopicDecision("clarify", "слишком короткий запрос без контекста")
    # Нет явных признаков офтопа — пропускаем к агенту (fail-open).
    return TopicDecision("bank", "нет явных признаков офтопа")


class TopicGuard:
    """Обёртка, чтобы агент мог принимать гард через DI."""

    def check(
        self,
        message: str,
        history: list[dict[str, Any]] | None = None,
    ) -> TopicDecision:
        return classify_topic(message, history)
