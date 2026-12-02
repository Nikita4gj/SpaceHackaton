"""Быстрая проверка доступности банковского API через BankClient и Settings."""

import sys

from pydantic import ValidationError

from spacehackaton.client import BankApiException, BankClient, create_bank_http_client
from spacehackaton.config import Settings


def main() -> int:
    try:
        settings = Settings()
        http_client = create_bank_http_client(
            settings.bank_base_url,
            settings.bank_jwt_token.get_secret_value(),
            timeout=settings.bank_timeout,
        )
    except (ValidationError, BankApiException) as exc:
        print(f"Ошибка инициализации клиента: {exc}", file=sys.stderr)
        return 1

    has_errors = False
    ids = [2000000020, 1, 2, 3, 4]
    with BankClient(http_client) as client:
        for client_id in ids:
            try:
                resp = client.get_client(client_id)
                print(f"{client_id}: {resp.name}")
            except BankApiException as exc:
                print(f"{client_id}: {exc}")
                if exc.status is None or exc.status >= 500 or exc.status == 401:
                    has_errors = True
    return 1 if has_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
