from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.tables import Branch


class BranchRepository:

    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, branch_id: int) -> Branch | None:
        statement = select(Branch).where(
            Branch.id == branch_id
        )

        return self.session.scalars(statement).first()

    def get_by_bic(self, bic: str) -> Branch | None:
        statement = select(Branch).where(
            Branch.bic == bic
        )

        return self.session.scalars(statement).first()

    def get_all(self) -> list[Branch]:
        statement = select(Branch)

        return list(self.session.scalars(statement).all())

    def add(self, branch: Branch) -> None:
        self.session.add(branch)

    def delete(self, branch: Branch) -> None:
        self.session.delete(branch)
