from collections import defaultdict
from datetime import timedelta
from fractions import Fraction

from .db import transaction


# 해당 업무일의 판매 기록 확인을 등록하거나 취소합니다.
def set_confirmation(connection, sales_on, confirmed, recorded_at):
    with transaction(connection) as cursor:
        if confirmed:
            cursor.execute(
                """INSERT INTO sales_day_confirmations (sales_on, confirmed_at_utc)
                   VALUES (%s, %s) ON DUPLICATE KEY UPDATE confirmed_at_utc = %s""",
                (sales_on, recorded_at, recorded_at),
            )
        else:
            cursor.execute("DELETE FROM sales_day_confirmations WHERE sales_on = %s", (sales_on,))


# 오늘을 제외한 직전 7일을 생성해 날짜별 확인 여부를 반환합니다.
def confirmation_days(cursor, today):
    start = today - timedelta(days=7)
    cursor.execute(
        "SELECT sales_on FROM sales_day_confirmations WHERE sales_on >= %s AND sales_on < %s",
        (start, today),
    )
    confirmed = {row["sales_on"] for row in cursor.fetchall()}
    return [{"sales_on": start + timedelta(days=i), "confirmed": start + timedelta(days=i) in confirmed}
            for i in range(7)]


def confirmation_details(cursor, today):
    days = confirmation_days(cursor, today)
    cursor.execute(
        """SELECT sold_on, SUM(quantity) AS quantity FROM sales
           WHERE sold_on >= %s AND sold_on < %s GROUP BY sold_on""",
        (days[0]["sales_on"], today),
    )
    totals = {row["sold_on"]: int(row["quantity"]) for row in cursor.fetchall()}
    for day in days:
        day["observed_quantity"] = totals.get(day["sales_on"], 0)
    return days


# 판매 관찰 기간과 확인 상태를 검토하고 상품과 로트의 위험을 계산합니다.
def assess(product, lots, observed, confirmed_count, today):
    # 7일 관찰과 날짜별 확인을 모두 충족해야 평균을 계산합니다.
    window_start = today - timedelta(days=7)
    first = min((row["registered_on"] for row in lots), default=None)
    hold = None
    if first is None or first > window_start:
        hold = "insufficient_observation"
    elif confirmed_count < 7:
        hold = "unconfirmed_sales_days"
    daily = Fraction(observed, 7) if hold is None else None
    allocated = Fraction(0)
    available = expired = 0
    details = []
    for lot in lots:
        balance = lot["remaining_quantity"]
        if not balance:
            continue
        expiry = lot["expires_on"]
        days = (expiry - today).days if expiry is not None else None
        forecast = None
        if days is None:
            status = "no_expiry"
            available += balance
        elif days < 0:
            status = "expired"
            expired += balance
        else:
            available += balance
            status = "expiring" if days <= 3 else "normal"
            if daily is not None:
                # 앞선 로트에 이미 배정된 수요를 빼서 같은 수요를 두 번 세지 않습니다.
                sold = min(Fraction(balance), max(Fraction(0), daily * (days + 1) - allocated))
                allocated += sold
                unsold = balance - sold
                forecast = {"projected_sold": sold, "projected_unsold": unsold,
                            "projected_waste_cost_won": unsold * lot["unit_cost_won"]}
        disposal_risk = False
        if status == "expiring":
            disposal_risk = None if forecast is None else forecast["projected_unsold"] > 0
        details.append({**lot, "expiry_status": status, "forecast": forecast, "disposal_risk": disposal_risk})
    unsold_hold = hold if available and not observed else None
    return {**product, "as_of": today, "confirmed_day_count": confirmed_count,
            "observed_sales_quantity": observed, "daily_average": daily,
            "prediction_hold_reason": hold, "on_hand_quantity": available + expired,
            "sellable_quantity": available, "expired_quantity": expired,
            "long_unsold": None if unsold_hold else bool(available and not observed),
            "unsold_hold_reason": unsold_hold, "lots": details}


# 상품·로트·최근 판매량과 확인 상태를 조회해 위험 계산에 전달합니다.
def assessments(cursor, today, product_id=None):
    where = " WHERE id = %s" if product_id is not None else ""
    params = (product_id,) if product_id is not None else ()
    cursor.execute("SELECT * FROM products" + where + " ORDER BY id", params)
    products = cursor.fetchall()
    cursor.execute(
        """SELECT id, product_id, registered_on, expires_on, remaining_quantity, unit_cost_won
           FROM stock_lots""" + (" WHERE product_id = %s" if params else "") +
        " ORDER BY expires_on IS NULL, expires_on, recorded_at_utc, id",
        params,
    )
    lots = defaultdict(list)
    for row in cursor.fetchall():
        lots[row["product_id"]].append(row)
    cursor.execute(
        """SELECT product_id, SUM(quantity) AS quantity FROM sales
           WHERE sold_on >= %s AND sold_on < %s""" + (" AND product_id = %s" if params else "") +
        " GROUP BY product_id",
        (today - timedelta(days=7), today, *params),
    )
    sales = {row["product_id"]: int(row["quantity"]) for row in cursor.fetchall()}
    confirmed_count = sum(day["confirmed"] for day in confirmation_days(cursor, today))
    return [assess(product, lots[product["id"]], sales.get(product["id"], 0), confirmed_count, today)
            for product in products]


# 위험 유형에 따라 상품이나 로트를 필터링하고 보류 결과도 경우에 따라 포함합니다.
def filtered(rows, kind):
    if kind is None:
        return rows
    if kind == "unsold":
        return [row for row in rows if row["long_unsold"] or row["unsold_hold_reason"]]
    result = []
    for row in rows:
        if kind == "disposal_risk":
            lots = [lot for lot in row["lots"] if lot["disposal_risk"] is not False]
        else:
            lots = [lot for lot in row["lots"] if lot["expiry_status"] == kind]
        if lots:
            result.append({**row, "lots": lots})
    return result
