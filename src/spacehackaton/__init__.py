"""Точка входа пакета: запуск веб-сервера FastAPI + собранного React SPA."""

import uvicorn


def main() -> None:
    uvicorn.run("spacehackaton.web.api:app", host="127.0.0.1", port=8000)
