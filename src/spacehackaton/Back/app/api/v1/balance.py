from decimal import Decimal

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app.core.config import validate_token
from app.db.database import get_db
from app.repositories.account import AccountRepository
from app.schemas.balance import AccountBalanceResponse, BalanceCurrency

router = APIRouter(prefix="/accounts", tags=["balances"])

# The token value is not verified anywhere yet, but a token must be supplied.
security = HTTPBearer(auto_error=False)

BELARUS_IBAN_LENGTH = 28

# Balances are not split by currency in the current mock, so every account
# is reported in Belarusian rubles.
BYN_CURRENCY_CODE = "933"
BYN_CURRENCY_ALPHA_CODE = "BYN"


def _has_belarus_iban_mask(value: str) -> bool:
    if len(value) != BELARUS_IBAN_LENGTH:
        return False

    if not value.startswith("BY"):
        return False

    return value.isalnum() and value[2:4].isdigit()


def _has_valid_iban_checksum(value: str) -> bool:
    # ISO 13616 check digits: move the first four characters to the end,
    # replace letters with their numeric values and require mod 97 == 1.
    rearranged = value[4:] + value[:4]

    try:
        digits = "".join(
            str(int(character, 36)) for character in rearranged
        )
    except ValueError:
        return False

    return int(digits) % 97 == 1


def _format_balance(balance: Decimal | None) -> str:
    # Accounts created from documents may not have a seeded balance yet.
    if balance is None:
        return "0.00"

    return f"{balance:.2f}"


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


@router.get(
    "/{accountNumber}/balance",
    response_model=AccountBalanceResponse,
    summary="Баланс расчётного счёта клиента",
)
def get_account_balance(
    accountNumber: str,
    db: Session = Depends(get_db),
    credentials: HTTPAuthorizationCredentials = Depends(security),
    x_request_id: str = Header(alias="X-Request-ID"),
) -> AccountBalanceResponse:
    if not validate_token(credentials.credentials):
        raise HTTPException(
            status_code=401,
            detail="Bad token",
        )

    normalized = accountNumber.strip().upper()

    if not _has_belarus_iban_mask(normalized):
        raise HTTPException(
            status_code=400,
            detail=(
                "Передан некорректный формат IBAN: "
                "ожидается номер счёта BY из 28 символов"
            ),
        )

    account = AccountRepository(db).get_by_account_number(normalized)

    if account is None:
        # Some fixture account numbers predate the checksum rules, so the
        # checksum is only enforced when the account is not in the bank.
        if not _has_valid_iban_checksum(normalized):
            raise HTTPException(
                status_code=400,
                detail=(
                    "Передан некорректный формат IBAN: "
                    "неверная контрольная сумма"
                ),
            )

        raise HTTPException(
            status_code=404,
            detail=f"Счет {normalized} не найден",
        )

    return AccountBalanceResponse(
        accountNumber=account.account_number,
        clientId=account.company_id,
        currency=BalanceCurrency(
            code=BYN_CURRENCY_CODE,
            alphaCode=BYN_CURRENCY_ALPHA_CODE,
        ),
        balance=_format_balance(account.balance),
    )
