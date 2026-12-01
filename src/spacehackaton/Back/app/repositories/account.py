from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import Account


class AccountRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, account_id: int) -> Account | None:
        statement = select(Account).where(
            Account.id == account_id
        )

        return self.session.scalars(statement).first()

    def get_by_account_number(self, account_number: str) -> Account | None:
        statement = select(Account).where(
            Account.account_number == account_number
        )

        return self.session.scalars(statement).first()

    def get_by_company_id(self, company_id: int) -> list[Account]:
        statement = select(Account).where(
            Account.company_id == company_id
        )

        return list(self.session.scalars(statement).all())

    def get_all(self) -> list[Account]:
        statement = select(Account)

        return list(self.session.scalars(statement).all())

    def add(self, account: Account) -> None:
        self.session.add(account)

    def delete(self, account: Account) -> None:
        self.session.delete(account)
