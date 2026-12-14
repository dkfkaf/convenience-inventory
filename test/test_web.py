from contextlib import closing
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from backend.inventory_app import create_app, inventory, risk
from backend.inventory_app.routes import _json


def test_write_rejects_a_different_browser_origin():
    client = create_app({"TESTING": True}).test_client()
    response = client.post("/products", json={}, headers={"Origin": "https://example.test"})
    assert response.status_code == 403
    assert response.json["error"]["code"] == "invalid_origin"


def test_write_identifies_the_invalid_field_before_touching_the_database():
    client = create_app({"TESTING": True}).test_client()
    for path, data, field in (
        ("/products", {"name": " ", "sale_price_won": 2000, "purchase_cost_won": 1100}, "name"),
        ("/products/1/lots", {"quantity": 1, "expiry_kind": "dated", "expires_on": "2026-02-30"}, "expires_on"),
        ("/sales", {"product_id": 1, "quantity": 0}, "quantity"),
        ("/waste", {"lot_id": 1, "quantity": 1, "disposed_on": "2026-11-18", "reason": " "}, "reason"),
    ):
        result = client.post(path, json=data)
        assert result.status_code == 422
        assert result.json["error"]["field"] == field


def test_sales_rejects_invalid_filters_before_touching_the_database():
    client = create_app({"TESTING": True, "DB_NAME": None}).test_client()
    for query, field in (
        ({"product_id": "invalid"}, "product_id"),
        ({"from": "2026-02-30"}, "from"),
        ({"from": "2026-11-19", "to": "2026-11-18"}, "to"),
    ):
        result = client.get("/sales", query_string=query)
        assert result.status_code == 422
        assert result.json["error"]["field"] == field


def test_mvp_screen_api_records_lots_and_sales(inventory_case):
    client = inventory_case.app.test_client()
    origin = {"Origin": "http://localhost"}
    product = {"name": f"시연 상품 {uuid4()}", "sale_price_won": 2000, "purchase_cost_won": 1100}
    created = client.post("/products", json=product, headers=origin)
    assert created.status_code == 201
    product_id = created.json["id"]
    inventory_case.product_ids.append(product_id)
    product_path = created.headers["Location"]
    assert client.post(product_path, json={**product, "sale_price_won": 2300}, headers=origin).status_code == 200

    def add_lot(quantity, expires_on):
        lot = {
            "quantity": quantity, "expiry_kind": "dated", "expires_on": expires_on.isoformat(),
            "request_key": str(uuid4()),
        }
        saved = client.post(f"{product_path}/lots", json=lot, headers=origin)
        assert saved.status_code == 201
        assert client.post(f"{product_path}/lots", json=lot, headers=origin).json == {"id": saved.json["id"], "replayed": True}
        return saved.json["id"]

    later = add_lot(5, inventory_case.today + timedelta(days=1))
    earlier = add_lot(2, inventory_case.today)
    before = client.get(product_path).json
    assert before["sale_price_won"] == 2300
    assert before["as_of"] == inventory_case.today.isoformat()
    assert before["on_hand"] == 7
    assert all(lot["unit_cost_won"] == 1100 for lot in before["lots"])
    assert any(row["id"] == product_id for row in client.get("/products").json["products"])

    sale = {"product_id": product_id, "quantity": 4, "request_key": str(uuid4())}
    sold = client.post("/sales", json=sale, headers=origin)
    assert sold.status_code == 201
    assert client.post("/sales", json=sale, headers=origin).json == {"id": sold.json["id"], "replayed": True}
    refused = client.post("/sales", json={**sale, "request_key": str(uuid4())}, headers=origin)
    assert refused.status_code == 409
    assert refused.json["error"]["field"] == "quantity"
    assert client.get(product_path).json["available"] == 3

    day = inventory_case.today.isoformat()
    shown = client.get("/sales", query_string={"product_id": product_id, "from": day, "to": day}).json["sales"]
    assert [(entry["id"], entry["sold_on"], entry["quantity"]) for entry in shown] == [(sold.json["id"], day, 4)]
    assert shown[0]["deductions"] == [{"lot_id": earlier, "quantity": 2}, {"lot_id": later, "quantity": 2}]
    invalid = client.get("/sales", query_string={"from": "2026-11-20", "to": day})
    assert invalid.status_code == 422


def test_sale_checks_expiry_after_taking_the_product_lock(inventory_case, monkeypatch):
    original_product = inventory._product
    client = inventory_case.app.test_client()
    with closing(inventory_case.connect()) as connection:
        product_id = inventory_case.create_product(connection, name="자정 경계", sale_price_won=2000, purchase_cost_won=1100)
        inventory_case.register_lot(connection, product_id=product_id, quantity=2, expires_on=inventory_case.today, request_key=str(uuid4()))

    before_midnight = datetime(2026, 11, 18, 14, 59, 59, tzinfo=timezone.utc)
    after_midnight = before_midnight + timedelta(seconds=1)
    now = before_midnight

    def product_after_lock(cursor, row_id, *, lock=False):
        nonlocal now
        row = original_product(cursor, row_id, lock=lock)
        if lock:
            now = after_midnight
        return row

    monkeypatch.setattr(inventory, "_product", product_after_lock)
    monkeypatch.setitem(inventory_case.app.config, "CLOCK", lambda: now)
    result = client.post("/sales", json={"product_id": product_id, "quantity": 1, "request_key": str(uuid4())})
    assert result.status_code == 409
    assert client.get(f"/sales?product_id={product_id}").json["sales"] == []
    stock = client.get(f"/products/{product_id}").json
    assert (stock["on_hand"], stock["available"], stock["expired"]) == (2, 0, 2)


def test_product_totals_and_lots_use_one_snapshot(inventory_case):
    with closing(inventory_case.connect()) as connection:
        product_id = inventory_case.create_product(connection, name="동시 조회", sale_price_won=2000, purchase_cost_won=1100)
        inventory_case.register_lot(connection, product_id=product_id, quantity=5, expires_on=None, request_key=str(uuid4()))

        class ReadCursor:
            def __init__(self, cursor):
                self.cursor = cursor

            def __getattr__(self, name):
                return getattr(self.cursor, name)

            def execute(self, sql, params):
                self.cursor.execute(sql, params)
                if "COALESCE(t.on_hand" in sql:
                    with closing(inventory_case.connect()) as writer:
                        inventory.record_sale(writer, product_id, 2, str(uuid4()), clock=inventory_case.clock)

        class ReadConnection:
            def __getattr__(self, name):
                return getattr(connection, name)

            def cursor(self, **kwargs):
                return ReadCursor(connection.cursor(**kwargs))

        previous = inventory.products(ReadConnection(), inventory_case.today, product_id)
        current = inventory.products(connection, inventory_case.today, product_id)

    assert (previous["on_hand"], previous["lots"][0]["remaining_quantity"]) == (5, 5)
    assert (current["on_hand"], current["lots"][0]["remaining_quantity"]) == (3, 3)


def test_forecast_json_types_match_for_full_and_partial_sales():
    today = datetime(2026, 11, 18, tzinfo=timezone.utc).date()
    lots = [
        {"remaining_quantity": quantity, "expires_on": today, "registered_on": today - timedelta(days=8), "unit_cost_won": 1100}
        for quantity in (2, 5)
    ]
    forecasts = _json(risk.assess({}, lots, 21, 7, today))["lots"]
    assert forecasts[0]["forecast"] == {"projected_sold": "2", "projected_unsold": "0", "projected_waste_cost_won": "0"}
    assert forecasts[1]["forecast"] == {"projected_sold": "1", "projected_unsold": "4", "projected_waste_cost_won": "4400"}


def _confirm(client, day, confirmed):
    result = client.post("/sales/day-confirmations", json={"sales_on": day.isoformat(), "confirmed": confirmed})
    assert result.status_code == 200
    assert result.json == {"sales_on": day.isoformat(), "confirmed": confirmed}


def _risk_for(client, product_id, kind=None):
    response = client.get("/risks", query_string={"kind": kind} if kind else None)
    assert response.status_code == 200
    return next((product for product in response.json["risks"] if product["id"] == product_id), None)


def test_risk_http_distinguishes_zero_sales_and_unconfirmed_days(inventory_case, confirmation_window):
    client = inventory_case.app.test_client()
    today = inventory_case.today
    with closing(inventory_case.connect()) as connection:
        first = inventory_case.create_product(connection, name="수요 예측", sale_price_won=2000, purchase_cost_won=1100)
        second = inventory_case.create_product(connection, name="미판매", sale_price_won=2000, purchase_cost_won=1100)
        for product_id, quantity, expiry in ((first, 26, today), (first, 8, today + timedelta(days=2)), (second, 5, None)):
            inventory.register_lot(connection, product_id, quantity, expiry, None, str(uuid4()), clock=lambda: inventory_case.clock(8))
        for offset in (7, 4, 1):
            inventory.record_sale(connection, first, 7, str(uuid4()), clock=lambda: inventory_case.clock(offset))

    for day in confirmation_window:
        _confirm(client, day, True)
    forecast = _risk_for(client, first, "disposal_risk")
    assert forecast["daily_average"] == "3"
    assert [lot["forecast"]["projected_sold"] for lot in forecast["lots"]] == ["3", "6"]
    assert [lot["forecast"]["projected_waste_cost_won"] for lot in forecast["lots"]] == ["2200", "2200"]
    assert _risk_for(client, second, "unsold")["long_unsold"] is True

    sold_day, zero_day, *_ = confirmation_window
    _confirm(client, sold_day, False)
    days = {row["sales_on"]: row for row in client.get("/sales/day-confirmations").json["day_confirmations"]}
    assert days[sold_day.isoformat()] == {"sales_on": sold_day.isoformat(), "confirmed": False, "observed_quantity": 7}
    assert days[zero_day.isoformat()]["confirmed"] is True
    assert days[zero_day.isoformat()]["observed_quantity"] == 0
    stalled = _risk_for(client, first, "expiring")
    assert stalled["prediction_hold_reason"] == "unconfirmed_sales_days"
    assert stalled["daily_average"] is None and stalled["long_unsold"] is False
    assert _risk_for(client, second, "unsold")["unsold_hold_reason"] == "unconfirmed_sales_days"
    assert client.post("/sales/day-confirmations", json={"sales_on": today.isoformat(), "confirmed": True}).status_code == 422


def test_promotion_detail_rechecks_stock_after_opening_candidate_list(inventory_case, confirmation_window):
    client = inventory_case.app.test_client()
    today = inventory_case.today
    with closing(inventory_case.connect()) as connection:
        product = inventory_case.create_product(connection, name="행사 검토", sale_price_won=2000, purchase_cost_won=1100)
        inventory.register_lot(connection, product, 6, today + timedelta(days=1), None, str(uuid4()), clock=lambda: inventory_case.clock(8))
    for day in confirmation_window:
        _confirm(client, day, True)

    candidates = client.get("/promotions").json["candidates"]
    chosen = [row for row in candidates if row["product_id"] == product]
    assert len(chosen) == 1
    assert chosen[0]["risk_reasons"] == ["disposal_risk", "long_unsold"]

    path = f"/promotions/{product}"
    detail = client.get(path).json
    assert detail["recommendation"] == "two_plus_one"
    assert detail["offers"]["two_plus_one"]["profit_per_consumed_unit_won"] == "233.33"
    assert detail["offers"]["two_plus_one"]["warning"] == "low_profit"
    for quantity, status in ((4, "deferred"), (2, "not_candidate")):
        sale = client.post("/sales", json={"product_id": product, "quantity": quantity, "request_key": str(uuid4())})
        assert sale.status_code == 201
        detail = client.get(path).json
        assert detail["review_status"] == status and not detail["offers"]["two_plus_one"]["can_form"]
    assert not any(row["product_id"] == product for row in client.get("/promotions").json["candidates"])


def test_waste_http_preserves_recorded_cost_and_links_the_movement(inventory_case):
    client = inventory_case.app.test_client()
    today = inventory_case.today
    with closing(inventory_case.connect()) as connection:
        product = inventory_case.create_product(connection, name="폐기 원가", sale_price_won=2000, purchase_cost_won=1100)
        lot_id = inventory_case.register_lot(connection, product_id=product, quantity=5, expires_on=today - timedelta(days=1), request_key=str(uuid4()))
    day = today.isoformat()
    params = {"product_id": product, "from": day, "to": day}
    assert client.get("/waste", query_string=params).json["total"] == {"quantity": 0, "loss_won": 0}
    payload = {"lot_id": lot_id, "quantity": 3, "disposed_on": day, "reason": "소비기한 경과", "request_key": str(uuid4())}
    saved = client.post("/waste", json=payload)
    assert saved.status_code == 201
    saved_id = saved.json["id"]
    assert client.post("/waste", json=payload).json == {"id": saved_id, "replayed": True}
    assert client.post("/waste", json={**payload, "request_key": str(uuid4())}).status_code == 409

    product_path = f"/products/{product}"
    changed = client.post(product_path, json={"name": "폐기 원가", "sale_price_won": 2000, "purchase_cost_won": 1400})
    assert changed.status_code == 200
    assert client.get(product_path).json["lots"][0]["remaining_quantity"] == 2
    report = client.get("/waste", query_string=params).json
    assert report["total"] == {"quantity": 3, "loss_won": 3300}
    assert [(row["id"], row["unit_cost_won"]) for row in report["waste"]] == [(saved_id, 1100)]
    assert report["by_product"][0]["loss_won"] == 3300
    moves = client.get("/movements", query_string=params).json["movements"]
    assert [(row["lot_id"], row["cause_id"], row["quantity_delta"]) for row in moves if row["kind"] == "WASTE"] == [(lot_id, saved_id, -3)]
