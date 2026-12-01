"""
Import payment documents from a JSON file into PostgreSQL.

Expected input: a JSON array of documents. Each document has:
  - id
  - attributes: [{"enumName": "...", "value": "..."}, ...]
  - docType
  - status: {id, name, businessDescription, iconName, statusColor}
  - customerCreatorId, postClientCreatorId, serviceType, isFavorite

The script uses the existing schema:
  companies(id, unp)
  accounts(id, account_number)
  payment_statuses
  counterparties
  counterparty_accounts
  payments

Set DATABASE_URL, for example:
  postgresql+psycopg://user:password@localhost:5432/database_name

Run:
  python import_payments.py payments.json
"""

import json
import os
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import MetaData, Table, create_engine, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from docx import Document

ATTRIBUTE_COLUMNS = {
    "PAYMENT_TYPE": "payment_type",
    "COMMON_COLUMNS_CUSTOMER_UNP": "customer_unp",
    "CONTRAGENT_BANK_NAME": "bank_name",
    "PAYMENT_PURPOSE": "payment_purpose",
    "PAYMENT_URGENCY": "payment_urgency",
    "CHARGES_TYPE": "charges_type",
    "COMMON_COLUMNS_DOC_DATE": "doc_date",
    "COMMON_COLUMNS_DOC_NUMBER": "doc_number",
    "COMMON_COLUMNS_CUSTOMER_ACCOUNT": "customer_account_number",
    "COMMON_COLUMNS_CUSTOMER_CURRENCY_CODE": "currency_code",
    "COMMON_COLUMNS_CONTRAGENT": "counterparty_name",
    "COMMON_COLUMNS_CONTRAGENT_IDENTIFICATION_NUMBER": "counterparty_identification",
    "COMMON_COLUMNS_CONTRAGENT_ACCOUNT": "counterparty_account_number",
    "COMMON_COLUMNS_CONTRAGENT_BANK_BIC": "bank_bic",
    "COMMON_COLUMNS_CONTRAGENT_BANK_COUNTRY_CODE": "bank_country_code",
    "COMMON_COLUMNS_AMOUNT": "amount",
    "COMMON_COLUMNS_DATE_RECEIVED": "date_received",
    "COMMON_COLUMNS_DATE_EXECUTION": "date_execution",
    "COMMON_COLUMNS_DOC_REFERENCE": "doc_reference",
}


def parse_date(value):
    if not value:
        return None
    return datetime.strptime(value, "%d.%m.%Y").date()


def parse_datetime(value):
    if not value:
        return None
    return datetime.strptime(value, "%d.%m.%Y %H:%M:%S")


def get_attributes(document):
    values = {}
    for item in document["attributes"]:
        key = ATTRIBUTE_COLUMNS.get(item["enumName"])
        if key:
            values[key] = item["value"]
    return values

def load_documents_from_directory(directory):
    documents = []

    for file_path in sorted(Path(directory).glob("*.docx")):
        doc = Document(file_path)

        text = "\n".join(
            paragraph.text
            for paragraph in doc.paragraphs
            if paragraph.text.strip()
        )

        # Ignore the customer ID before the JSON object.
        json_start = text.find("{")
        data = json.loads(text[json_start:])

        # Each file contains a wrapper with a "documents" array.
        file_documents = data["documents"]

        documents.extend(file_documents)

        print(
            f"Loaded {len(file_documents)} payments "
            f"from {file_path.name}"
        )

    return documents

def main(json_path):
    database_url = os.environ["DATABASE_URL"]
    engine = create_engine(database_url)
    metadata = MetaData()

    # Reflect existing tables, so this importer does not depend on ORM class names.
    metadata.reflect(
        bind=engine,
        only=[
            "companies",
            "accounts",
            "payment_statuses",
            "counterparties",
            "counterparty_accounts",
            "payments",
        ],
    )

    companies = Table("companies", metadata, autoload_with=engine)
    accounts = Table("accounts", metadata, autoload_with=engine)
    statuses = Table("payment_statuses", metadata, autoload_with=engine)
    counterparties = Table("counterparties", metadata, autoload_with=engine)
    counterparty_accounts = Table("counterparty_accounts", metadata, autoload_with=engine)
    payments = Table("payments", metadata, autoload_with=engine)

    documents = load_documents_from_directory(json_path)

    # Caches prevent repeated lookups when many payments share the same entities.
    company_cache = {}
    customer_account_cache = {}
    counterparty_cache = {}
    recipient_account_cache = {}

    with engine.begin() as connection:
        for document in documents:

            if not isinstance(document, dict):
                print("Unexpected document:", repr(document))
                continue

            data = get_attributes(document)

            # Resolve the existing customer company by UNP.
            unp = data["customer_unp"]
            if unp not in company_cache:
                company_cache[unp] = connection.execute(
                    select(companies.c.id).where(companies.c.unp == unp)
                ).scalar_one()
            company_id = company_cache[unp]

            # Resolve the customer's existing account.
            customer_account_number = data["customer_account_number"]
            if customer_account_number not in customer_account_cache:
                customer_account_cache[customer_account_number] = connection.execute(
                    select(accounts.c.id).where(
                        accounts.c.account_number == customer_account_number
                    )
                ).scalar_one()
            customer_account_id = customer_account_cache[customer_account_number]

            # Insert/update status metadata. Status IDs come from the source system.
            status = document["status"]
            status_values = {
                "id": status["id"],
                "name": status["name"],
                "business_description": status.get("businessDescription"),
                "icon_name": status.get("iconName"),
                "status_color": status.get("statusColor"),
            }
            connection.execute(
                pg_insert(statuses)
                .values(**status_values)
                .on_conflict_do_update(
                    index_elements=[statuses.c.id],
                    set_={k: v for k, v in status_values.items() if k != "id"},
                )
            )

            # Reuse a counterparty with the same identification number and name.
            counterparty_key = (
                data["counterparty_identification"],
                data["counterparty_name"],
                data["bank_bic"],
            )
            if counterparty_key not in counterparty_cache:
                existing_counterparty_id = connection.execute(
                    select(counterparties.c.id).where(
                        counterparties.c.identification_number
                        == data["counterparty_identification"],
                        counterparties.c.name == data["counterparty_name"],
                        counterparties.c.bank_bic == data["bank_bic"],
                    )
                ).scalar_one_or_none()

                if existing_counterparty_id is None:
                    existing_counterparty_id = connection.execute(
                        counterparties.insert()
                        .values(
                            name=data["counterparty_name"],
                            identification_number=data["counterparty_identification"],
                            bank_bic=data["bank_bic"],
                            bank_name=data["bank_name"],
                            bank_country_code=data["bank_country_code"],
                        )
                        .returning(counterparties.c.id)
                    ).scalar_one()

                counterparty_cache[counterparty_key] = existing_counterparty_id

            counterparty_id = counterparty_cache[counterparty_key]

            # Recipient account is unique in the schema.
            recipient_account_number = data["counterparty_account_number"]
            if recipient_account_number not in recipient_account_cache:
                existing_recipient_account_id = connection.execute(
                    select(counterparty_accounts.c.id).where(
                        counterparty_accounts.c.account_number == recipient_account_number
                    )
                ).scalar_one_or_none()

                if existing_recipient_account_id is None:
                    existing_recipient_account_id = connection.execute(
                        counterparty_accounts.insert()
                        .values(
                            counterparty_id=counterparty_id,
                            account_number=recipient_account_number,
                        )
                        .returning(counterparty_accounts.c.id)
                    ).scalar_one()

                recipient_account_cache[recipient_account_number] = (
                    existing_recipient_account_id
                )

            recipient_account_id = recipient_account_cache[recipient_account_number]

            payment_values = {
                "id": document["id"],
                "company_id": company_id,
                "customer_account_id": customer_account_id,
                "counterparty_id": counterparty_id,
                "counterparty_account_id": recipient_account_id,
                "status_id": status["id"],
                "doc_type": document["docType"],
                "payment_type": data.get("payment_type"),
                "payment_purpose": data.get("payment_purpose"),
                "payment_urgency": data.get("payment_urgency"),
                "charges_type": data.get("charges_type"),
                "doc_date": parse_date(data.get("doc_date")),
                "doc_number": data.get("doc_number"),
                "currency_code": data.get("currency_code"),
                "amount": Decimal(data["amount"]),
                "date_received": parse_datetime(data.get("date_received")),
                "date_execution": parse_datetime(data.get("date_execution")),
                "doc_reference": data.get("doc_reference"),
                "customer_creator_id": document.get("customerCreatorId"),
                "post_client_creator_id": document.get("postClientCreatorId"),
                "service_type": document.get("serviceType"),
                "is_favorite": document.get("isFavorite", False),
            }

            # Re-running the importer updates an existing payment instead of duplicating it.
            connection.execute(
                pg_insert(payments)
                .values(**payment_values)
                .on_conflict_do_update(
                    index_elements=[payments.c.id],
                    set_={k: v for k, v in payment_values.items() if k != "id"},
                )
            )

    print(f"Imported {len(documents)} payment documents.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python import_payments.py <directory>")

    main(sys.argv[1])
