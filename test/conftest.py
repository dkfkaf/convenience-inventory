import os
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.inventory_app import create_app, inventory
from backend.inventory_app.db import connect, initialize, transaction


@pytest.fixture(scope="session")
def inventory_app():
    schema = os.getenv("INVENTORY_TEST_DB_NAME", "").strip()
    app_schema = os.getenv("INVENTORY_DB_NAME", "").strip()
    if not schema or schema.casefold() == app_schema.casefold():
        pytest.fail("개발·시연 DB와 다른 INVENTORY_TEST_DB_NAME을 지정하세요.", pytrace=False)

    app = create_app({"TESTING": True, "DB_NAME": schema, "CLOCK": lambda: InventoryCase.instant})
    with closing(connect(app.config)) as connection:
        with closing(connection.cursor()) as cursor:
            cursor.execute("SELECT DATABASE(), VERSION()")
            actual_schema, version = cursor.fetchone()
        assert actual_schema == schema and version.startswith("8.4."), (actual_schema, version)
        initialize(connection)
    return app


class InventoryCase:
    today = date(2026, 11, 18)
    instant = datetime(2026, 11, 18, 3, tzinfo=timezone.utc)

    def __init__(self, app):
        self.app = app
        self.product_ids = []

    def connect(self):
        return connect(self.app.config)

    def clock(self, days_ago=0):
        elapsed = timedelta(days=days_ago)
        return self.today - elapsed, self.instant.replace(tzinfo=None) - elapsed

    def create_product(self, connection, *, name, sale_price_won, purchase_cost_won):
        product_id = inventory.save_product(connection, name, sale_price_won, purchase_cost_won)
        self.product_ids.append(product_id)
        return product_id

    def register_lot(self, connection, *, product_id, quantity, expires_on, request_key):
        lot_id, _ = inventory.register_lot(connection, product_id, quantity, expires_on, None, request_key, clock=self.clock)
        return lot_id

    def stock_total(self, connection, *, product_id):
        return inventory.products(connection, self.today, product_id)["on_hand"]

    def record_sale(self, connection, *, product_id, quantity, request_key):
        try:
            sale_id, _ = inventory.record_sale(connection, product_id, quantity, request_key, clock=self.clock)
        except inventory.InventoryError as error:
            return error.code, None
        return "sold", sale_id

    def cleanup(self):
        if not self.product_ids:
            return
        with closing(self.connect()) as connection, transaction(connection) as cursor:
            for product_id in self.product_ids:
                cursor.execute(
                    "DELETE m FROM inventory_movements m JOIN stock_lots l ON l.id = m.lot_id WHERE l.product_id = %s",
                    (product_id,),
                )
                cursor.execute(
                    "DELETE w FROM waste_records w JOIN stock_lots l ON l.id = w.lot_id WHERE l.product_id = %s",
                    (product_id,),
                )
                cursor.execute("DELETE FROM sales WHERE product_id = %s", (product_id,))
                cursor.execute("DELETE FROM stock_lots WHERE product_id = %s", (product_id,))
                cursor.execute("DELETE FROM products WHERE id = %s", (product_id,))


@pytest.fixture
def inventory_case(inventory_app):
    case = InventoryCase(inventory_app)
    yield case
    case.cleanup()


@pytest.fixture
def confirmation_window(inventory_case):
    today = inventory_case.today
    days = [today - timedelta(days=offset) for offset in range(7, 0, -1)]
    window = (days[0], today)
    with closing(inventory_case.connect()) as connection, transaction(connection, readonly=True) as cursor:
        cursor.execute(
            "SELECT sales_on, confirmed_at_utc FROM sales_day_confirmations WHERE sales_on >= %s AND sales_on < %s",
            window,
        )
        saved = cursor.fetchall()
    try:
        yield days
    finally:
        with closing(inventory_case.connect()) as connection, transaction(connection) as cursor:
            cursor.execute("DELETE FROM sales_day_confirmations WHERE sales_on >= %s AND sales_on < %s", window)
            for row in saved:
                cursor.execute(
                    "INSERT INTO sales_day_confirmations (sales_on, confirmed_at_utc) VALUES (%s, %s)",
                    (row["sales_on"], row["confirmed_at_utc"]),
                )
