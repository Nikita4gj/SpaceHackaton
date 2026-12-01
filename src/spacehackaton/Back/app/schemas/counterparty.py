from pydantic import BaseModel


class CounterpartyResponse(BaseModel):
    counterparty_id: str
    name: str
    unp: str | None = None
    account: str
    bank: str | None = None
    bic: str | None = None
