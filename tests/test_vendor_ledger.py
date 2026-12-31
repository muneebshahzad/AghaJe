import os
from uuid import uuid4

import psycopg2
import pytest

import db


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="Requires test PostgreSQL")
def test_credit_purchase_and_partial_payment(monkeypatch):
    url = os.environ["TEST_DATABASE_URL"]
    schema = "vendor_test_" + uuid4().hex
    with psycopg2.connect(url) as connection:
        connection.cursor().execute(f"CREATE SCHEMA {schema}")
    monkeypatch.setattr(db, "get_conn", lambda: psycopg2.connect(url, options=f"-c search_path={schema}"))
    try:
        bank = db.get_accounts_page_data()["accounts"][0]["id"]
        def entry(kind, amount):
            return dict(vendor="Javed", movement=kind, amount=str(amount), account_id=bank,
                        tx_date="2026-11-05", request_id=str(uuid4()))

        def check(payable, cash):
            data = db.get_accounts_page_data()
            vendor = next(v for v in data["vendors"] if v["name"] == "Javed")
            assert vendor["balance"] == payable
            assert data["balances"][0]["balance"] == cash

        db.record_vendor_entry(entry("opening", 200000))
        db.record_vendor_entry(entry("bill", 100000))
        check(300000, 0)
        payment = entry("payment", 175000)
        db.record_vendor_entry(payment)
        db.record_vendor_entry(payment)
        check(125000, -175000)
        with pytest.raises(ValueError, match="exceeds"):
            db.record_vendor_entry(entry("payment", 125001))
        check(125000, -175000)
    finally:
        with connection:
            connection.cursor().execute(f"DROP SCHEMA {schema} CASCADE")
        connection.close()
