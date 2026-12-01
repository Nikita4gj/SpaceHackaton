from pydantic import BaseModel


class BalanceCurrency(BaseModel):
    code: str
    alphaCode: str


class AccountBalanceResponse(BaseModel):
    accountNumber: str
    clientId: int
    currency: BalanceCurrency
    balance: str
