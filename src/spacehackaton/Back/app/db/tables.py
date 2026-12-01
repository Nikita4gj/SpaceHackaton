from sqlalchemy import (
    BigInteger,
    ForeignKey,
    Integer,
    String,
    Text,
    Identity,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Base class for all database models."""
    pass


class Branch(Base):
    __tablename__ = "branches"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bic: Mapped[str] = mapped_column(String(11), nullable=False)
    name_bic: Mapped[str] = mapped_column(String(255), nullable=False)

    companies: Mapped[list["Company"]] = relationship(
        back_populates="branch"
    )

    def __repr__(self) -> str:
        return f"Branch(id={self.id!r}, bic={self.bic!r})"


class CompanyType(Base):
    __tablename__ = "company_types"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name_short: Mapped[str] = mapped_column(String(20), nullable=False)
    description: Mapped[str] = mapped_column(String(255), nullable=False)

    companies: Mapped[list["Company"]] = relationship(
        back_populates="company_type"
    )

    def __repr__(self) -> str:
        return f"CompanyType(id={self.id!r}, name_short={self.name_short!r})"


class Company(Base):
    __tablename__ = "companies"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    unp: Mapped[str] = mapped_column(String(9), unique=True, nullable=False)

    branch_id: Mapped[int] = mapped_column(
        ForeignKey("branches.id"), nullable=False
    )
    type_id: Mapped[int] = mapped_column(
        ForeignKey("company_types.id"), nullable=False
    )

    branch: Mapped["Branch"] = relationship(back_populates="companies")
    company_type: Mapped["CompanyType"] = relationship(
        back_populates="companies"
    )

    address: Mapped["Address | None"] = relationship(
        back_populates="company",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    contact: Mapped["Contact | None"] = relationship(
        back_populates="company",
        uselist=False,
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    accounts: Mapped[list["Account"]] = relationship(
        back_populates="company",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"Company(id={self.id!r}, name={self.name!r}, unp={self.unp!r})"


class Address(Base):
    __tablename__ = "addresses"

    # One legal address per company: company_id is both PK and FK.
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    address: Mapped[str] = mapped_column(Text, nullable=False)
    country: Mapped[str] = mapped_column(String(100), nullable=False)
    region: Mapped[str | None] = mapped_column(String(100))
    zip: Mapped[str | None] = mapped_column(String(20))

    company: Mapped["Company"] = relationship(back_populates="address")


class Contact(Base):
    __tablename__ = "contacts"

    # One contact record per company.
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="CASCADE"),
        primary_key=True,
    )
    chief_name: Mapped[str | None] = mapped_column(String(255))
    chief_phone: Mapped[str | None] = mapped_column(String(20))

    company: Mapped["Company"] = relationship(back_populates="contact")


class Account(Base):
    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(always=True), primary_key=True
    )
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    account_number: Mapped[str] = mapped_column(
        String(34), unique=True, nullable=False
    )

    company: Mapped["Company"] = relationship(back_populates="accounts")

    def __repr__(self) -> str:
        return f"Account(id={self.id!r}, account_number={self.account_number!r})"
