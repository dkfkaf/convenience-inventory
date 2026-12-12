from datetime import timedelta
from uuid import uuid4

import click
from flask import current_app
from flask.cli import with_appcontext

from .db import get_db, transaction
from .inventory import _fingerprint, _movement


# 시연 로트를 만들고 초기 수량에 대한 입고 이력을 남깁니다.
def _lot(cursor, product_id, registered, expires, quantity, used, recorded_at):
    key = str(uuid4())
    cost = 1100
    cursor.execute(
        """INSERT INTO stock_lots
           (product_id, registered_on, recorded_at_utc, expires_on, initial_quantity,
            remaining_quantity, unit_cost_won, request_key, request_fingerprint)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        (product_id, registered, recorded_at, expires, quantity, quantity - used, cost, key,
         _fingerprint(product_id, quantity, expires, cost)),
    )
    lot_id = cursor.lastrowid
    _movement(cursor, lot_id, "RECEIPT", quantity, recorded_at)
    return lot_id


# 시연 상품을 예시 판매가와 매입원가로 등록합니다.
def _product(cursor, name):
    cursor.execute("INSERT INTO products (name, sale_price_won, purchase_cost_won) VALUES (%s, 2000, 1100)", (name,))
    return cursor.lastrowid


# 빈 DB에 판매·위험·재고 부족을 재현할 수 있는 데이터를 저장합니다.
def seed(connection, today, recorded_at):
    with transaction(connection, isolation="REPEATABLE READ") as cursor:
        for table in ("products", "stock_lots", "sales", "sales_day_confirmations",
                      "waste_records", "inventory_movements"):
            cursor.execute(f"SELECT 1 FROM {table} LIMIT 1 FOR UPDATE")
            if cursor.fetchone():
                raise click.ClickException("비어 있는 시연 스키마에서만 seed-demo를 실행할 수 있습니다.")

        past = today - timedelta(days=8)
        past_recorded = recorded_at - timedelta(days=8)
        forecast = _product(cursor, "시연 삼각김밥 · 위험 예측")
        forecast_lot = _lot(cursor, forecast, past, today, 26, 21, past_recorded)
        _lot(cursor, forecast, past, today + timedelta(days=2), 8, 0, past_recorded)
        midnight = _product(cursor, "시연 김밥 · 자정 경계")
        midnight_lot = _lot(cursor, midnight, past, today, 23, 21, past_recorded)

        for days in range(7, 0, -1):
            sold_on = today - timedelta(days=days)
            when = recorded_at - timedelta(days=days)
            cursor.execute("INSERT INTO sales_day_confirmations VALUES (%s, %s)", (sold_on, when))
            if days not in (7, 4, 1):
                continue
            for product_id, lot_id in ((forecast, forecast_lot), (midnight, midnight_lot)):
                cursor.execute(
                    """INSERT INTO sales
                       (product_id, sold_on, recorded_at_utc, quantity, request_key, request_fingerprint)
                       VALUES (%s, %s, %s, 7, %s, %s)""",
                    (product_id, sold_on, when, str(uuid4()), _fingerprint(product_id, 7)),
                )
                _movement(cursor, lot_id, "SALE", -7, when, sale_id=cursor.lastrowid)

        sale = _product(cursor, "시연 도시락 · 판매 차감")
        _lot(cursor, sale, past, today, 2, 0, past_recorded)
        _lot(cursor, sale, past, today + timedelta(days=3), 5, 0, past_recorded)
        shortage = _product(cursor, "시연 주먹밥 · 재고 부족")
        _lot(cursor, shortage, past, today - timedelta(days=1), 3, 0, past_recorded)
        _lot(cursor, shortage, past, today + timedelta(days=2), 5, 0, past_recorded)
        unsold = _product(cursor, "시연 생수 · 장기 미판매")
        _lot(cursor, unsold, past, None, 6, 0, past_recorded)
        disposal = _product(cursor, "시연 샌드위치 · 폐기")
        _lot(cursor, disposal, past, today - timedelta(days=1), 5, 0, past_recorded)
        limited = _product(cursor, "시연 요구르트 · 행사 수량 부족")
        _lot(cursor, limited, past, today + timedelta(days=1), 2, 0, past_recorded)
        new_stock = _product(cursor, "시연 컵과일 · 관찰 기간 부족")
        _lot(cursor, new_stock, today - timedelta(days=3), today + timedelta(days=2), 5, 0, recorded_at - timedelta(days=3))


# 고정된 시연 날짜를 확인하고 Flask CLI에서 데이터를 생성합니다.
@click.command("seed-demo")
@with_appcontext
def seed_demo():
    from .routes import _clock

    if not current_app.config["DEMO_DATE"]:
        raise click.ClickException("INVENTORY_DEMO_DATE를 먼저 설정하세요.")
    today, recorded_at = _clock()
    seed(get_db(), today, recorded_at)
    click.echo("Demo inventory is ready.")
