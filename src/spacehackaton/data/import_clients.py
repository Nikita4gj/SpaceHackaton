#!/usr/bin/env python3
"""Import clients from .docx files into the existing PostgreSQL schema.

Run:
    export DATABASE_URL="postgresql+psycopg://user:password@localhost:5432/db"
    python import_clients.py /path/to/docx_directory

Install:
    pip install sqlalchemy psycopg python-docx

Expected tables:
    branches(id, bic, name_bic)
    company_types(id, name_short, description)
    companies(id, name, unp, branch_id, type_id)
    addresses(company_id, address, country, region, zip)
    contacts(company_id, chief_name, chief_phone)
    accounts(id [identity], company_id, account_number)

Each .docx is expected to contain a JSON object with a "clients" array.
Text before the first "{" (such as a customer ID) is ignored.
"""

import json
import os
import sys
from pathlib import Path

from docx import Document
from sqlalchemy import MetaData, Table, create_engine
from sqlalchemy.dialects.postgresql import insert as pg_insert


def extract_docx_text(file_path: Path) -> str:
    doc = Document(file_path)
    parts = [
        paragraph.text
        for paragraph in doc.paragraphs
        if paragraph.text.strip()
    ]

    # Also include text stored in Word tables.
    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                if cell.text.strip():
                    parts.append(cell.text)

    return "\n".join(parts)


def load_clients_from_directory(directory: str) -> list[dict]:
    clients = []

    for file_path in sorted(Path(directory).rglob("*.docx")):
        text = extract_docx_text(file_path)
        json_start = text.find("{")
        try:
            data = json.loads(text[json_start:])

        except json.JSONDecodeError as e:
            lines = text[json_start:].splitlines()

            print(f"\nJSON error in file: {file_path.name}")
            print(f"Line: {e.lineno}, Column: {e.colno}")
            print(f"Error: {e.msg}\n")

            start = max(0, e.lineno - 4)
            end = min(len(lines), e.lineno + 3)

            for i in range(start, end):
                marker = " >>> " if i == e.lineno - 1 else "     "
                print(f"{marker}{i + 1}: {lines[i]}")

            raise

        file_clients = data["clients"]
        clients.extend(file_clients)
        print(f"Loaded {len(file_clients)} clients from {file_path.name}")

    return clients


def import_clients(directory: str) -> None:
    engine = create_engine(os.environ["DATABASE_URL"])
    metadata = MetaData()

    metadata.reflect(
        bind=engine,
        only=[
            "branches",
            "company_types",
            "companies",
            "addresses",
            "contacts",
            "accounts",
        ],
    )

    branches = Table("branches", metadata, autoload_with=engine)
    company_types = Table("company_types", metadata, autoload_with=engine)
    companies = Table("companies", metadata, autoload_with=engine)
    addresses = Table("addresses", metadata, autoload_with=engine)
    contacts = Table("contacts", metadata, autoload_with=engine)
    accounts = Table("accounts", metadata, autoload_with=engine)

    clients = load_clients_from_directory(directory)

    with engine.begin() as connection:
        for client in clients:

            if not isinstance(client, dict):
                print("Unexpected document:", repr(client))
                continue

            branch = client["branch"]
            company_type = client["type"]
            address = client["lawAddress"]
            contact = client["contacts"]

            connection.execute(
                pg_insert(branches)
                .values(
                    id=branch["id"],
                    bic=branch["bic"],
                    name_bic=branch["nameBic"],
                )
                .on_conflict_do_update(
                    index_elements=[branches.c.id],
                    set_={"bic": branch["bic"], "name_bic": branch["nameBic"]},
                )
            )

            connection.execute(
                pg_insert(company_types)
                .values(
                    id=company_type["id"],
                    name_short=company_type["nameShort"],
                    description=company_type["description"],
                )
                .on_conflict_do_update(
                    index_elements=[company_types.c.id],
                    set_={
                        "name_short": company_type["nameShort"],
                        "description": company_type["description"],
                    },
                )
            )

            connection.execute(
                pg_insert(companies)
                .values(
                    id=client["id"],
                    name=client["name"],
                    unp=client["unp"],
                    branch_id=branch["id"],
                    type_id=company_type["id"],
                )
                .on_conflict_do_update(
                    index_elements=[companies.c.id],
                    set_={
                        "name": client["name"],
                        "unp": client["unp"],
                        "branch_id": branch["id"],
                        "type_id": company_type["id"],
                    },
                )
            )

            connection.execute(
                pg_insert(addresses)
                .values(
                    company_id=client["id"],
                    address=address["address"],
                    country=address["country"],
                    region=address["region"],
                    zip=address["zip"],
                )
                .on_conflict_do_update(
                    index_elements=[addresses.c.company_id],
                    set_={
                        "address": address["address"],
                        "country": address["country"],
                        "region": address["region"],
                        "zip": address["zip"],
                    },
                )
            )

            connection.execute(
                pg_insert(contacts)
                .values(
                    company_id=client["id"],
                    chief_name=contact["chiefName"],
                    chief_phone=contact["chiefPhone"],
                )
                .on_conflict_do_update(
                    index_elements=[contacts.c.company_id],
                    set_={
                        "chief_name": contact["chiefName"],
                        "chief_phone": contact["chiefPhone"],
                    },
                )
            )

            for account_number in client["accounts"]:
                connection.execute(
                    pg_insert(accounts)
                    .values(
                        company_id=client["id"],
                        account_number=account_number,
                    )
                    .on_conflict_do_nothing(
                        index_elements=[accounts.c.account_number]
                    )
                )

    print(f"Successfully imported {len(clients)} clients.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python import_clients.py <docx_directory>")

    import_clients(sys.argv[1])
