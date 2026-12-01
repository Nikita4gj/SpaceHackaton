from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.tables import Payment


class PaymentRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, payment_id: int) -> Payment | None:
        statement = (
            select(Payment)
            .where(Payment.id == payment_id)
            .options(*self._load_options())
        )

        return self.session.scalars(statement).first()

    def get_for_company(
        self,
        company_id: int,
        doc_type: str | None = None,
        status_id: int | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        is_favorite: bool | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[Payment]:
        statement = (
            select(Payment)
            .where(Payment.company_id == company_id)
            .options(*self._load_options())
        )

        if doc_type is not None:
            statement = statement.where(Payment.doc_type == doc_type)

        if status_id is not None:
            statement = statement.where(Payment.status_id == status_id)

        if date_from is not None:
            statement = statement.where(Payment.doc_date >= date_from)

        if date_to is not None:
            statement = statement.where(Payment.doc_date <= date_to)

        if is_favorite is not None:
            statement = statement.where(Payment.is_favorite == is_favorite)

        statement = (
            statement.order_by(Payment.id)
            .limit(limit)
            .offset(offset)
        )

        return list(self.session.scalars(statement).all())

    @staticmethod
    def _load_options():
        return (
            joinedload(Payment.customer_account),
            joinedload(Payment.counterparty),
            joinedload(Payment.counterparty_account),
            joinedload(Payment.status),
        )

    def add(self, payment: Payment) -> None:
        self.session.add(payment)

    def delete(self, payment: Payment) -> None:
        self.session.delete(payment)
