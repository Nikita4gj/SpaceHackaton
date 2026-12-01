from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    Numeric,
    String,
    Text,
    text,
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

    branch_id: Mapped[int | None] = mapped_column(
        ForeignKey("branches.id"), nullable=True
    )
    type_id: Mapped[int | None] = mapped_column(
        ForeignKey("company_types.id"), nullable=True
    )

    branch: Mapped["Branch | None"] = relationship(back_populates="companies")
    company_type: Mapped["CompanyType | None"] = relationship(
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
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="company",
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
    balance: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))

    company: Mapped["Company"] = relationship(back_populates="accounts")
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="customer_account",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"Account(id={self.id!r}, account_number={self.account_number!r})"


class PaymentStatus(Base):
    __tablename__ = "payment_statuses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    business_description: Mapped[str | None] = mapped_column(Text)
    icon_name: Mapped[str | None] = mapped_column(String(50))
    status_color: Mapped[str | None] = mapped_column(String(7))

    payments: Mapped[list["Payment"]] = relationship(back_populates="status")

    def __repr__(self) -> str:
        return f"PaymentStatus(id={self.id!r}, name={self.name!r})"


class Counterparty(Base):
    __tablename__ = "counterparties"

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(), primary_key=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    identification_number: Mapped[str | None] = mapped_column(
        String(20), index=True
    )
    bank_bic: Mapped[str | None] = mapped_column(String(11))
    bank_name: Mapped[str | None] = mapped_column(String(255))
    bank_country_code: Mapped[str | None] = mapped_column(String(3))

    accounts: Mapped[list["CounterpartyAccount"]] = relationship(
        back_populates="counterparty"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="counterparty",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"Counterparty(id={self.id!r}, name={self.name!r})"


class CounterpartyAccount(Base):
    __tablename__ = "counterparty_accounts"

    id: Mapped[int] = mapped_column(
        BigInteger, Identity(), primary_key=True
    )
    counterparty_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("counterparties.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    account_number: Mapped[str] = mapped_column(
        String(34), unique=True, nullable=False
    )

    counterparty: Mapped["Counterparty"] = relationship(
        back_populates="accounts"
    )
    payments: Mapped[list["Payment"]] = relationship(
        back_populates="counterparty_account",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return (
            f"CounterpartyAccount(id={self.id!r}, "
            f"account_number={self.account_number!r})"
        )


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint(
            "amount >= 0", name="chk_payments_amount_nonnegative"
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    company_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("companies.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    customer_account_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    counterparty_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("counterparties.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    counterparty_account_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("counterparty_accounts.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    status_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("payment_statuses.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    doc_type: Mapped[str] = mapped_column(String(30), nullable=False)
    payment_type: Mapped[str | None] = mapped_column(String(10))
    payment_purpose: Mapped[str | None] = mapped_column(Text)
    payment_urgency: Mapped[str | None] = mapped_column(String(10))
    charges_type: Mapped[str | None] = mapped_column(String(10))
    doc_date: Mapped[date | None] = mapped_column(Date)
    doc_number: Mapped[str | None] = mapped_column(String(50))
    currency_code: Mapped[str | None] = mapped_column(String(3))
    amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2))
    date_received: Mapped[datetime | None] = mapped_column(DateTime)
    date_execution: Mapped[datetime | None] = mapped_column(DateTime)
    doc_reference: Mapped[str | None] = mapped_column(
        String(100), unique=True
    )
    customer_creator_id: Mapped[int | None] = mapped_column(BigInteger)
    post_client_creator_id: Mapped[int | None] = mapped_column(BigInteger)
    service_type: Mapped[str | None] = mapped_column(String(50))
    is_favorite: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )

    company: Mapped["Company"] = relationship(back_populates="payments")
    customer_account: Mapped["Account | None"] = relationship(
        back_populates="payments"
    )
    counterparty: Mapped["Counterparty | None"] = relationship(
        back_populates="payments"
    )
    counterparty_account: Mapped["CounterpartyAccount | None"] = relationship(
        back_populates="payments"
    )
    status: Mapped["PaymentStatus"] = relationship(back_populates="payments")

    def __repr__(self) -> str:
        return f"Payment(id={self.id!r}, doc_type={self.doc_type!r})"
