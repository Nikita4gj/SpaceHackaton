from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import CounterpartyAccount


class CounterpartyAccountRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, account_id: int) -> CounterpartyAccount | None:
        statement = select(CounterpartyAccount).where(
            CounterpartyAccount.id == account_id
        )

        return self.session.scalars(statement).first()

    def get_by_account_number(
        self, account_number: str
    ) -> CounterpartyAccount | None:
        statement = select(CounterpartyAccount).where(
            CounterpartyAccount.account_number == account_number
        )

        return self.session.scalars(statement).first()

    def get_by_counterparty_id(
        self, counterparty_id: int
    ) -> list[CounterpartyAccount]:
        statement = select(CounterpartyAccount).where(
            CounterpartyAccount.counterparty_id == counterparty_id
        )

        return list(self.session.scalars(statement).all())

    def add(self, account: CounterpartyAccount) -> None:
        self.session.add(account)

    def delete(self, account: CounterpartyAccount) -> None:
        self.session.delete(account)
