from datetime import date
from fractions import Fraction


# 정상 판매·1+1·2+1의 매출·원가·이익·구성 가능 여부를 비교합니다.
def compare(sale_price_won, purchase_cost_won, sellable_quantity):
    regular = sale_price_won - purchase_cost_won
    offers = {}
    for name, paid, consumed in (("regular", 1, 1), ("one_plus_one", 1, 2), ("two_plus_one", 2, 3)):
        revenue = paid * sale_price_won
        cost = consumed * purchase_cost_won
        profit = Fraction(revenue - cost, consumed)
        warning = None
        if name != "regular":
            if profit < 0:
                warning = "loss"
            elif profit == 0:
                warning = "break_even"
            elif profit < Fraction(regular, 2):
                warning = "low_profit"
        offers[name] = {"revenue_won": revenue, "cost_won": cost, "gross_profit_won": revenue - cost,
                        "consumed_units": consumed, "profit_per_consumed_unit_won": profit,
                        "can_form": sellable_quantity >= consumed, "warning": warning}
    # 재고로 구성할 수 있고 개당 이익이 양수인 행사만 추천 후보로 삼습니다.
    eligible = [name for name, offer in offers.items() if name != "regular" and offer["can_form"]
                and offer["profit_per_consumed_unit_won"] > 0]
    recommendation = max(eligible, key=lambda name: offers[name]["profit_per_consumed_unit_won"], default=None)
    return {"offers": offers, "recommendation": recommendation}


# 재고가 있는 상품의 폐기 위험과 장기 미판매 사유를 모읍니다.
def candidate(product):
    earliest = min((lot["expires_on"] for lot in product["lots"] if lot["disposal_risk"]), default=None)
    reasons = []
    if product["sellable_quantity"]:
        if earliest is not None:
            reasons.append("disposal_risk")
        if product["long_unsold"]:
            reasons.append("long_unsold")
    return {"product_id": product["id"], "name": product["name"], "risk_reasons": reasons,
            "nearest_risk_expiry": earliest, "sellable_quantity": product["sellable_quantity"]}


# 위험 후보만 남기고 가장 가까운 위험 소비기한부터 정렬합니다.
def candidates(products):
    rows = [candidate(product) for product in products]
    return sorted((row for row in rows if row["risk_reasons"]),
                  key=lambda row: (row["nearest_risk_expiry"] is None,
                                   row["nearest_risk_expiry"] or date.max, row["product_id"]))


# 현재 가격과 재고로 개별 상품의 행사 비교와 검토 상태를 계산합니다.
def detail(product):
    row = candidate(product)
    price, cost = product["sale_price_won"], product["purchase_cost_won"]
    result = compare(price, cost, row["sellable_quantity"])
    is_candidate = bool(row["risk_reasons"])
    return {**row, **result, "as_of": product["as_of"], "sale_price_won": price,
            "purchase_cost_won": cost, "is_candidate": is_candidate,
            "recommendation": result["recommendation"] if is_candidate else None,
            "review_status": ("recommended" if result["recommendation"] else "deferred")
            if is_candidate else "not_candidate"}
