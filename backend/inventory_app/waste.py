from .inventory import InventoryError, _fingerprint, _movement, _product, _replay, _stock_write


# 로트의 잔량 차감, 폐기 기록, 재고 변동을 한 트랜잭션에 저장합니다.
def record_waste(connection, lot_id, disposed_on, quantity, reason, request_key, *, clock):
    fingerprint = _fingerprint(lot_id, disposed_on, quantity, reason)
    with _stock_write(connection) as cursor:
        cursor.execute("SELECT product_id FROM stock_lots WHERE id = %s", (lot_id,))
        owner = cursor.fetchone()
        if owner is None:
            raise InventoryError("lot_not_found", "재고 로트를 찾을 수 없습니다.", 404)
        _product(cursor, owner["product_id"], lock=True)
        existing = _replay(cursor, "waste_records", request_key, fingerprint)
        if existing is not None:
            return existing, True
        cursor.execute("SELECT * FROM stock_lots WHERE id = %s FOR UPDATE", (lot_id,))
        lot = cursor.fetchone()
        today, recorded_at = clock()
        if not lot["registered_on"] <= disposed_on <= today:
            raise InventoryError("invalid_input", "폐기일은 입고일과 오늘 사이여야 합니다.", field="disposed_on")
        cursor.execute(
            """UPDATE stock_lots SET remaining_quantity = remaining_quantity - %s
               WHERE id = %s AND remaining_quantity >= %s""", (quantity, lot_id, quantity),
        )
        if cursor.rowcount != 1:
            raise InventoryError("insufficient_stock", "폐기할 수량이 로트 잔량을 초과합니다.", 409, "quantity")
        cursor.execute(
            """INSERT INTO waste_records
               (lot_id, disposed_on, recorded_at_utc, quantity, reason, unit_cost_won, request_key, request_fingerprint)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
            (lot_id, disposed_on, recorded_at, quantity, reason, lot["unit_cost_won"], request_key, fingerprint),
        )
        waste_id = cursor.lastrowid
        _movement(cursor, lot_id, "WASTE", -quantity, recorded_at, waste_id=waste_id)
        return waste_id, False


# 상품과 기간 조건에 맞는 SQL 절과 바인딩 값을 구성합니다.
def query_filters(product_id, start, end, date_column):
    conditions, params = [], []
    for clause, value in (("l.product_id = %s", product_id),
                          (f"{date_column} >= %s", start), (f"{date_column} <= %s", end)):
        if value is not None:
            conditions.append(clause)
            params.append(value)
    return (" WHERE " + " AND ".join(conditions) if conditions else ""), tuple(params)


# 폐기 목록을 조회하고 상품별 및 전체 손실을 집계합니다.
def waste_report(cursor, product_id, start, end):
    where, params = query_filters(product_id, start, end, "w.disposed_on")
    cursor.execute(
        """SELECT w.id, w.lot_id, l.product_id, p.name AS product_name, w.disposed_on,
                  w.recorded_at_utc, w.quantity, w.reason, w.unit_cost_won
           FROM waste_records w JOIN stock_lots l ON l.id = w.lot_id
           JOIN products p ON p.id = l.product_id""" + where + " ORDER BY w.disposed_on DESC, w.id DESC",
        params,
    )
    rows = cursor.fetchall()
    grouped = {}
    total = {"quantity": 0, "loss_won": 0}
    for row in rows:
        row["loss_won"] = row["quantity"] * row["unit_cost_won"]
        summary = grouped.setdefault(row["product_id"], {
            "product_id": row["product_id"], "product_name": row["product_name"], "quantity": 0, "loss_won": 0,
        })
        for field in total:
            summary[field] += row[field]
            total[field] += row[field]
    return {"waste": rows, "by_product": list(grouped.values()), "total": total}


# 입고·판매·폐기에서 업무일을 가져와 재고 변동을 조회합니다.
def movements(cursor, product_id, start, end):
    business_date = "COALESCE(s.sold_on, w.disposed_on, l.registered_on)"
    where, params = query_filters(product_id, start, end, business_date)
    cursor.execute(
        f"""SELECT m.id, m.lot_id, l.product_id, p.name AS product_name, m.kind, m.quantity_delta,
                   m.recorded_at_utc, {business_date} AS business_on,
                   COALESCE(m.sale_id, m.waste_id, l.id) AS cause_id
            FROM inventory_movements m JOIN stock_lots l ON l.id = m.lot_id
            JOIN products p ON p.id = l.product_id
            LEFT JOIN sales s ON s.id = m.sale_id LEFT JOIN waste_records w ON w.id = m.waste_id"""
        + where + " ORDER BY business_on DESC, m.recorded_at_utc DESC, m.id DESC",
        params,
    )
    return cursor.fetchall()
