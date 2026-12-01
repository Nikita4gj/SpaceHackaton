from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import Contact


class ContactRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_company_id(self, company_id: int) -> Contact | None:
        statement = select(Contact).where(
            Contact.company_id == company_id
        )

        return self.session.scalars(statement).first()

    def get_all(self) -> list[Contact]:
        statement = select(Contact)

        return list(self.session.scalars(statement).all())

    def add(self, contact: Contact) -> None:
        self.session.add(contact)

    def delete(self, contact: Contact) -> None:
        self.session.delete(contact)
