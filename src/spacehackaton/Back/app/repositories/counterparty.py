from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.tables import Counterparty, CounterpartyAccount, Payment


class CounterpartyRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, counterparty_id: int) -> Counterparty | None:
        statement = select(Counterparty).where(
            Counterparty.id == counterparty_id
        )

        return self.session.scalars(statement).first()

    def get_by_identification_number(
        self, identification_number: str
    ) -> Counterparty | None:
        statement = select(Counterparty).where(
            Counterparty.identification_number == identification_number
        )

        return self.session.scalars(statement).first()

    def get_for_company(
        self,
        company_id: int,
        unp: str | None = None,
        name: str | None = None,
    ) -> list[tuple[Counterparty, CounterpartyAccount]]:
        """Return (counterparty, account) pairs used by the given client."""
        statement = (
            select(Counterparty, CounterpartyAccount)
            .join(
                Payment,
                Payment.counterparty_id == Counterparty.id,
            )
            .join(
                CounterpartyAccount,
                CounterpartyAccount.counterparty_id == Counterparty.id,
            )
            .where(Payment.company_id == company_id)
            .distinct()
        )

        if unp is not None:
            statement = statement.where(
                Counterparty.identification_number == unp
            )

        if name is not None:
            statement = statement.where(
                Counterparty.name.ilike(f"%{name}%")
            )

        statement = statement.order_by(
            Counterparty.identification_number,
            CounterpartyAccount.id,
        )

        return list(self.session.execute(statement).tuples().all())

    def get_all(self) -> list[Counterparty]:
        statement = select(Counterparty)

        return list(self.session.scalars(statement).all())

    def count_payments(self, counterparty_id: int) -> int:
        statement = (
            select(func.count())
            .select_from(Payment)
            .where(Payment.counterparty_id == counterparty_id)
        )

        return self.session.scalar(statement) or 0

    def add(self, counterparty: Counterparty) -> None:
        self.session.add(counterparty)

    def delete(self, counterparty: Counterparty) -> None:
        self.session.delete(counterparty)
