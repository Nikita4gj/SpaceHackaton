"""FastAPI веб-бэкенд поверх банковского клиента, инструментов агента и аудит-лога."""

from spacehackaton.web.api import app, create_app

__all__ = ["app", "create_app"]
