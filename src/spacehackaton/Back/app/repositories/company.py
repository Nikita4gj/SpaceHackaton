from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import Company


class CompanyRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, company_id: int) -> Company | None:
        statement = select(Company).where(
            Company.id == company_id
        )

        return self.session.scalars(statement).first()

    def get_by_unp(self, unp: str) -> Company | None:
        statement = select(Company).where(
            Company.unp == unp
        )

        return self.session.scalars(statement).first()

    def get_all(self) -> list[Company]:
        statement = select(Company)

        return list(self.session.scalars(statement).all())

    def add(self, company: Company) -> None:
        self.session.add(company)

    def delete(self, company: Company) -> None:
        self.session.delete(company)