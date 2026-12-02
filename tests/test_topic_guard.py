"""Тесты фильтра оффтопа: банковские фразы из ТЗ не должны получать отказ."""

import pytest

from spacehackaton.agent.topic_guard import classify_topic

# Префикс, который веб-сервис добавляет к каждому сообщению пользователя.
WEB_PREFIX = "[ID активного клиента: 2000000020] "


@pytest.mark.parametrize(
    "message",
    [
        "переведи денег",  # двусмысленный запрос из ТЗ, п. 3.2 — нужен уточняющий вопрос, а не отказ
        "Переведи 500 Гамме",
        "Переведите ООО Гамма 1200 за материалы",
        "заплати аренду",
        "хватит ли мне до конца месяца?",
        "почему ты так решил?",
        "сколько я потратил в ноябре?",
    ],
)
@pytest.mark.parametrize("prefix", ["", WEB_PREFIX])
def test_bank_requests_reach_agent(message: str, prefix: str) -> None:
    assert classify_topic(prefix + message).topic == "bank"


@pytest.mark.parametrize("message", ["напиши рецепт борща", "напиши функцию на python"])
@pytest.mark.parametrize("prefix", ["", WEB_PREFIX])
def test_obvious_offtopic_is_rejected(message: str, prefix: str) -> None:
    assert classify_topic(prefix + message).topic == "offtopic"


def test_short_confirmation_passes_in_web_context() -> None:
    # В вебе сообщение всегда идёт с префиксом, поэтому «подтверждаю» не считается
    # «слишком коротким запросом без контекста».
    assert classify_topic(WEB_PREFIX + "подтверждаю").topic == "bank"


def test_file_requests_reach_agent() -> None:
    assert classify_topic("Прочитай загруженный PDF и сделай краткое содержание").topic == "bank"
    assert classify_topic("Найди в таблице строку с оплатой аренды").topic == "bank"
