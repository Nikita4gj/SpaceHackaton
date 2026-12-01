from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import CompanyType


class CompanyTypeRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, type_id: int) -> CompanyType | None:
        statement = select(CompanyType).where(
            CompanyType.id == type_id
        )

        return self.session.scalars(statement).first()

    def get_by_name_short(self, name_short: str) -> CompanyType | None:
        statement = select(CompanyType).where(
            CompanyType.name_short == name_short
        )

        return self.session.scalars(statement).first()

    def get_all(self) -> list[CompanyType]:
        statement = select(CompanyType)

        return list(self.session.scalars(statement).all())

    def add(self, company_type: CompanyType) -> None:
        self.session.add(company_type)

    def delete(self, company_type: CompanyType) -> None:
        self.session.delete(company_type)
