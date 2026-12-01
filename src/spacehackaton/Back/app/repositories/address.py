from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import Address


class AddressRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_company_id(self, company_id: int) -> Address | None:
        statement = select(Address).where(
            Address.company_id == company_id
        )

        return self.session.scalars(statement).first()

    def get_all(self) -> list[Address]:
        statement = select(Address)

        return list(self.session.scalars(statement).all())

    def add(self, address: Address) -> None:
        self.session.add(address)

    def delete(self, address: Address) -> None:
        self.session.delete(address)
