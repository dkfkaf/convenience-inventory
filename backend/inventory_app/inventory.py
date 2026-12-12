import hashlib
import json
from contextlib import closing, contextmanager

from mysql.connector import IntegrityError

from .db import transaction


# 서비스 단계의 오류 코드와 HTTP 상태, 관련 필드를 함께 전달합니다.
class InventoryError(Exception):
    def __init__(self, code, message, status=422, field=None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.field = field


# 상품을 조회하고 재고를 바꿀 때는 같은 상품의 행을 잠급니다.
def _product(cursor, product_id, *, lock=False):
    sql = "SELECT * FROM products WHERE id = %s"
    cursor.execute(sql + (" FOR UPDATE" if lock else ""), (product_id,))
    row = cursor.fetchone()
    if row is None:
        raise InventoryError("product_not_found", "상품을 찾을 수 없습니다.", 404)
    return row


# 상품을 등록하거나 판매가·기본 매입원가를 수정합니다.
def save_product(connection, name, sale_price, purchase_cost, product_id=None):
    with transaction(connection) as cursor:
        if product_id is None:
            cursor.execute(
                "INSERT INTO products (name, sale_price_won, purchase_cost_won) VALUES (%s, %s, %s)",
                (name, sale_price, purchase_cost),
            )
            return cursor.lastrowid
        _product(cursor, product_id, lock=True)
        cursor.execute(
            "UPDATE products SET name = %s, sale_price_won = %s, purchase_cost_won = %s WHERE id = %s",
            (name, sale_price, purchase_cost, product_id),
        )
        return product_id


# 기준일의 보유·판매 가능·기한 경과 재고를 집계합니다.
def products(connection, today, product_id=None):
    sql = """
        SELECT p.*, COALESCE(t.on_hand, 0) AS on_hand,
               COALESCE(t.available, 0) AS available,
               COALESCE(t.on_hand - t.available, 0) AS expired
        FROM products p
        LEFT JOIN (
            SELECT product_id, SUM(remaining_quantity) AS on_hand,
                   SUM(CASE WHEN expires_on IS NULL OR expires_on >= %s
                            THEN remaining_quantity ELSE 0 END) AS available
            FROM stock_lots GROUP BY product_id
        ) t ON t.product_id = p.id
    """
    with transaction(connection, isolation="REPEATABLE READ", readonly=True) as cursor:
        if product_id is None:
            cursor.execute(sql + " ORDER BY p.id", (today,))
            rows = cursor.fetchall()
        else:
            cursor.execute(sql + " WHERE p.id = %s", (today, product_id))
            row = cursor.fetchone()
            if row is None:
                raise InventoryError("product_not_found", "상품을 찾을 수 없습니다.", 404)
            cursor.execute(
                """SELECT id, registered_on, expires_on, initial_quantity, remaining_quantity,
                          unit_cost_won
                   FROM stock_lots WHERE product_id = %s
                   ORDER BY expires_on IS NULL, expires_on, recorded_at_utc, id""",
                (product_id,),
            )
            row["lots"] = cursor.fetchall()
            rows = [row]
        for row in rows:
            for key in ("on_hand", "available", "expired"):
                row[key] = int(row[key])
        return rows if product_id is None else rows[0]


# 같은 요청 키에 다른 입력이 들어오면 충돌 오류를 만듭니다.
def _key_conflict():
    return InventoryError("request_conflict", "같은 요청 키에 다른 입력이 이미 저장되었습니다.", 409, "request_key")


# 요청 입력을 비교할 수 있도록 고정된 해시를 계산합니다.
def _fingerprint(*fields):
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False, default=str).encode()).hexdigest()


# 요청 키가 이미 처리됐다면 입력 일치 여부를 확인합니다.
def _replay(cursor, table, request_key, fingerprint):
    cursor.execute(
        f"SELECT id, request_fingerprint FROM {table} WHERE request_key = %s",
        (request_key,),
    )
    row = cursor.fetchone()
    if row is not None:
        if row["request_fingerprint"] != fingerprint:
            raise _key_conflict()
        return row["id"]
    return None


# 재고 변경 트랜잭션과 중복 요청 키 충돌 처리를 묶습니다.
@contextmanager
def _stock_write(connection):
    try:
        with transaction(connection) as cursor:
            yield cursor
    except IntegrityError as error:
        if error.errno == 1062 and any(
            index in error.msg for index in ("uq_stock_lots_request_key", "uq_sales_request_key", "uq_waste_records_request_key")
        ):
            raise _key_conflict() from error
        raise


# 재고가 변한 수량과 원인 기록의 ID를 이력에 남깁니다.
def _movement(cursor, lot_id, kind, delta, recorded_at, sale_id=None, waste_id=None):
    cursor.execute(
        """INSERT INTO inventory_movements (lot_id, sale_id, waste_id, kind, quantity_delta, recorded_at_utc)
           VALUES (%s, %s, %s, %s, %s, %s)""",
        (lot_id, sale_id, waste_id, kind, delta, recorded_at),
    )


# 로트와 입고 이력을 같은 트랜잭션에 저장합니다.
def register_lot(connection, product_id, quantity, expires_on, unit_cost, request_key, *, clock):
    fingerprint = _fingerprint(product_id, quantity, expires_on, unit_cost)
    with _stock_write(connection) as cursor:
        product = _product(cursor, product_id, lock=True)
        existing = _replay(cursor, "stock_lots", request_key, fingerprint)
        if existing is not None:
            return existing, True
        today, recorded_at = clock()
        if unit_cost is None:
            unit_cost = product["purchase_cost_won"]
        cursor.execute(
            """INSERT INTO stock_lots
               (product_id, registered_on, recorded_at_utc, expires_on, initial_quantity,
                remaining_quantity, unit_cost_won, request_key, request_fingerprint)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (product_id, today, recorded_at, expires_on, quantity, quantity, unit_cost, request_key, fingerprint),
        )
        lot_id = cursor.lastrowid
        _movement(cursor, lot_id, "RECEIPT", quantity, recorded_at)
        return lot_id, False


# 판매 가능한 로트를 소비기한 순으로 차감하고 판매와 이력을 함께 저장합니다.
def record_sale(connection, product_id, quantity, request_key, *, clock):
    fingerprint = _fingerprint(product_id, quantity)
    with _stock_write(connection) as cursor:
        _product(cursor, product_id, lock=True)
        existing = _replay(cursor, "sales", request_key, fingerprint)
        if existing is not None:
            return existing, True
        today, recorded_at = clock()
        cursor.execute(
            """SELECT id, remaining_quantity FROM stock_lots
               WHERE product_id = %s AND remaining_quantity > 0
                 AND (expires_on >= %s OR expires_on IS NULL)
               ORDER BY expires_on IS NULL, expires_on, recorded_at_utc, id
               FOR UPDATE""",
            (product_id, today),
        )
        lots = cursor.fetchall()
        if sum(lot["remaining_quantity"] for lot in lots) < quantity:
            raise InventoryError("insufficient_stock", "판매 가능한 재고가 부족합니다.", 409, "quantity")
        cursor.execute(
            """INSERT INTO sales (product_id, sold_on, recorded_at_utc, quantity, request_key, request_fingerprint)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (product_id, today, recorded_at, quantity, request_key, fingerprint),
        )
        sale_id = cursor.lastrowid
        remaining = quantity
        for lot in lots:
            amount = min(remaining, lot["remaining_quantity"])
            cursor.execute(
                """UPDATE stock_lots SET remaining_quantity = remaining_quantity - %s
                   WHERE id = %s AND remaining_quantity >= %s""",
                (amount, lot["id"], amount),
            )
            if cursor.rowcount != 1:
                raise InventoryError("insufficient_stock", "판매 가능한 재고가 부족합니다.", 409, "quantity")
            _movement(cursor, lot["id"], "SALE", -amount, recorded_at, sale_id=sale_id)
            remaining -= amount
            if remaining == 0:
                break
        return sale_id, False


# 기간별 판매를 조회해 각 판매에 연결된 로트별 차감 이력을 묶습니다.
def sales(connection, product_id=None, start=None, end=None):
    conditions = []
    params = []
    for clause, value in (("s.product_id = %s", product_id), ("s.sold_on >= %s", start), ("s.sold_on <= %s", end)):
        if value is not None:
            conditions.append(clause)
            params.append(value)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with closing(connection.cursor(dictionary=True, buffered=True)) as cursor:
        cursor.execute(
            """SELECT s.id, s.product_id, p.name AS product_name, s.sold_on,
                      s.recorded_at_utc, s.quantity, m.lot_id, -m.quantity_delta AS deduction
               FROM sales s JOIN products p ON p.id = s.product_id
               LEFT JOIN inventory_movements m ON m.sale_id = s.id"""
            + where + " ORDER BY s.sold_on DESC, s.id DESC, m.id",
            tuple(params),
        )
        sales_by_id = {}
        for row in cursor:
            lot_id, deduction = row.pop("lot_id"), row.pop("deduction")
            sale = sales_by_id.setdefault(row["id"], {**row, "deductions": []})
            if lot_id is not None:
                sale["deductions"].append({"lot_id": lot_id, "quantity": deduction})
        return list(sales_by_id.values())
