from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from fractions import Fraction
from uuid import UUID
from zoneinfo import ZoneInfo

from flask import Blueprint, current_app, request, url_for

from . import inventory, promotions, risk, waste
from .db import get_db, transaction
from .inventory import InventoryError

routes = Blueprint("inventory", __name__)
SEOUL = ZoneInfo("Asia/Seoul")


# 한 요청에서 사용할 서울 업무일과 UTC 기록 시각을 함께 구합니다.
def _clock():
    instant = current_app.config["CLOCK"]()
    return instant.astimezone(SEOUL).date(), instant.astimezone(timezone.utc).replace(tzinfo=None)


# 입력 오류를 필드 정보가 있는 공통 오류로 만듭니다.
def _invalid(field, message):
    return InventoryError("invalid_input", message, field=field)


# 요청 본문을 JSON 객체로 읽고 형식을 검사합니다.
def _payload():
    origin = request.headers.get("Origin")
    if origin is not None and origin != request.host_url.rstrip("/"):
        raise InventoryError("invalid_origin", "재고관리 화면에서 요청을 다시 보내세요.", 403)
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        raise _invalid(None, "JSON 객체를 입력하세요.")
    return payload


# 수량·가격·ID의 최소값과 정수 범위를 검사합니다.
def _integer(value, field, minimum=1):
    if type(value) is not int or not minimum <= value <= 2**63 - 1:
        raise _invalid(field, f"{minimum} 이상의 정수를 입력하세요.")
    return value


# DB에 저장할 수 있는 ISO 날짜인지 확인합니다.
def _date(value, field):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() == value and parsed.year >= 1000:
            return parsed
    except (ValueError, TypeError):
        pass
    raise _invalid(field, "YYYY-MM-DD 형식의 날짜를 입력하세요.")



# 필수 문자열의 공백과 저장 가능한 길이를 검사합니다.
def _required_text(value, field, label):
    if not isinstance(value, str) or not value.strip():
        raise _invalid(field, f"{label}을(를) 입력하세요.")
    value = value.strip()
    try:
        valid = len(value.encode("utf-8")) <= 65535
    except UnicodeEncodeError:
        valid = False
    if not valid:
        raise _invalid(field, f"{label}이(가) 너무 길거나 유효하지 않습니다.")
    return value

# 중복 요청 식별에 쓰는 UUID를 검증하고 표준 형태로 바꿉니다.
def _request_key(payload):
    value = payload.get("request_key")
    try:
        key = UUID(value)
        if str(key) == value.lower():
            return str(key)
    except (ValueError, TypeError, AttributeError):
        pass
    raise _invalid("request_key", "UUID 요청 키를 입력하세요.")


# Flask가 요청에 응답하는지 확인합니다.
@routes.get("/health")
def health():
    return {"status": "ok"}


# 상품 목록과 현재 재고 집계를 반환합니다.
@routes.get("/products")
def product_list():
    today, _ = _clock()
    return {"products": inventory.products(get_db(), today)}


# 상품의 현재 재고와 로트별 상세를 반환합니다.
@routes.get("/products/<int:product_id>")
def product_detail(product_id):
    today, _ = _clock()
    product = inventory.products(get_db(), today, _integer(product_id, "product_id"))
    return _json({**product, "as_of": today})


# 상품의 이름·가격·원가를 검증하고 등록 또는 수정합니다.
@routes.post("/products")
@routes.post("/products/<int:product_id>")
def product_save(product_id=None):
    saved_id = save_product(_payload(), product_id)
    return {"id": saved_id}, 201 if product_id is None else 200, {
        "Location": url_for(".product_detail", product_id=saved_id),
    }


def save_product(payload, product_id=None):
    name = _required_text(payload.get("name"), "name", "상품명")
    price = _integer(payload.get("sale_price_won"), "sale_price_won")
    cost = _integer(payload.get("purchase_cost_won"), "purchase_cost_won", 0)
    if product_id is not None:
        _integer(product_id, "product_id")
    return inventory.save_product(get_db(), name, price, cost, product_id)


# 소비기한과 입고 수량을 검증하고 재고 로트를 등록합니다.
@routes.post("/products/<int:product_id>/lots")
def lot_save(product_id):
    lot_id, replay = save_lot(_payload(), product_id)
    return {"id": lot_id, "replayed": replay}, 200 if replay else 201, {
        "Location": url_for(".product_detail", product_id=product_id),
    }


def save_lot(payload, product_id):
    quantity = _integer(payload.get("quantity"), "quantity")
    expiry_kind = payload.get("expiry_kind")
    expires_on = payload.get("expires_on")
    if expiry_kind == "dated":
        expires_on = _date(expires_on, "expires_on")
    elif expiry_kind == "none" and expires_on in (None, ""):
        expires_on = None
    else:
        field = "expires_on" if expiry_kind == "none" else "expiry_kind"
        raise _invalid(field, "소비기한 유형과 날짜를 확인하세요.")
    cost = payload.get("unit_cost_won")
    if cost is not None:
        cost = _integer(cost, "unit_cost_won", 0)
    key = _request_key(payload)
    _integer(product_id, "product_id")
    return inventory.register_lot(get_db(), product_id, quantity, expires_on, cost, key, clock=_clock)


# 판매 요청을 검증하고 차감 결과 또는 기존 판매 ID를 반환합니다.
@routes.post("/sales")
def sale_save():
    payload = _payload()
    sale_id, replay = save_sale(payload)
    return {"id": sale_id, "replayed": replay}, 200 if replay else 201, {
        "Location": url_for(".sale_list", product_id=payload["product_id"]),
    }


def save_sale(payload):
    product_id = _integer(payload.get("product_id"), "product_id")
    quantity = _integer(payload.get("quantity"), "quantity")
    key = _request_key(payload)
    return inventory.record_sale(get_db(), product_id, quantity, key, clock=_clock)


# 상품 ID와 양끝을 포함하는 조회 기간을 검증합니다.
def _filters():
    product = request.args.get("product_id")
    if product:
        try:
            product = int(product)
        except ValueError:
            raise _invalid("product_id", "양의 정수를 입력하세요.") from None
        _integer(product, "product_id")
    start = request.args.get("from")
    end = request.args.get("to")
    start = _date(start, "from") if start else None
    end = _date(end, "to") if end else None
    if start and end and start > end:
        raise _invalid("to", "종료일은 시작일 이후여야 합니다.")
    return product or None, start, end


# 상품·업무일로 판매 기록과 로트별 차감 내역을 조회합니다.
@routes.get("/sales")
def sale_list():
    filters = _filters()
    rows = inventory.sales(get_db(), *filters)
    return {"sales": _json(rows)}


# 직전 7일의 판매 기록 확인 상태를 반환합니다.
@routes.get("/sales/day-confirmations")
def confirmation_list():
    today, _ = _clock()
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        days = risk.confirmation_details(cursor, today)
    return _json({"as_of": today, "day_confirmations": days})


# 날짜·UTC 시각·분수를 API에서 약속한 JSON 값으로 변환합니다.
def _json(value):
    if isinstance(value, dict):
        return {key: _json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json(item) for item in value]
    if isinstance(value, datetime):
        return value.isoformat() + "Z"
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = max(28, len(str(abs(value.numerator))) + 4)
            amount = (Decimal(value.numerator) / Decimal(value.denominator)).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        return format(amount, "f").rstrip("0").rstrip(".") if amount else "0"
    return value


# 지난 날짜에 대해 판매 기록 확인을 등록하거나 취소합니다.
@routes.post("/sales/day-confirmations")
def confirmation_save():
    return _json(save_confirmation(_payload()))


def save_confirmation(payload):
    sales_on = _date(payload.get("sales_on"), "sales_on")
    confirmed = payload.get("confirmed")
    today, recorded_at = _clock()
    if sales_on >= today:
        raise _invalid("sales_on", "지난 날짜의 기록만 확인할 수 있습니다.")
    if type(confirmed) is not bool:
        raise _invalid("confirmed", "true 또는 false를 입력하세요.")
    risk.set_confirmation(get_db(), sales_on, confirmed, recorded_at)
    return {"sales_on": sales_on, "confirmed": confirmed}


# 현재 재고 위험을 조회하고 요청한 유형으로 필터링합니다.
@routes.get("/risks")
def risk_list():
    kind = request.args.get("kind") or None
    if kind not in (None, "expiring", "expired", "disposal_risk", "unsold"):
        raise _invalid("kind", "위험 유형을 확인하세요.")
    today, _ = _clock()
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        rows = risk.assessments(cursor, today)
    return _json({"as_of": today, "risks": risk.filtered(rows, kind)})


# 현재 위험 결과에서 프로모션 검토 후보를 조회합니다.
@routes.get("/promotions")
def promotion_list():
    today, _ = _clock()
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        products = risk.assessments(cursor, today)
    return _json({"as_of": today, "candidates": promotions.candidates(products)})


# 특정 상품의 현재 가격과 판매 가능 재고로 행사안을 비교합니다.
@routes.get("/promotions/<int:product_id>")
def promotion_detail(product_id):
    _integer(product_id, "product_id")
    today, _ = _clock()
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        products = risk.assessments(cursor, today, product_id)
    if not products:
        raise InventoryError("product_not_found", "상품을 찾을 수 없습니다.", 404)
    return _json(promotions.detail(products[0]))


# 폐기 요청의 로트·일자·수량·사유를 검증하고 반영합니다.
@routes.post("/waste")
def waste_save():
    waste_id, replay, disposed_on = save_waste(_payload())
    return {"id": waste_id, "replayed": replay}, 200 if replay else 201, {
        "Location": url_for(".waste_list", **{"from": disposed_on.isoformat(), "to": disposed_on.isoformat()}),
    }


def save_waste(payload):
    lot_id = _integer(payload.get("lot_id"), "lot_id")
    quantity = _integer(payload.get("quantity"), "quantity")
    disposed_on = _date(payload.get("disposed_on"), "disposed_on")
    reason = _required_text(payload.get("reason"), "reason", "폐기 사유")
    key = _request_key(payload)
    waste_id, replay = waste.record_waste(get_db(), lot_id, disposed_on, quantity, reason, key, clock=_clock)
    return waste_id, replay, disposed_on


# 조건에 맞는 폐기 내역과 원가 기준 손실을 반환합니다.
@routes.get("/waste")
def waste_list():
    filters = _filters()
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        result = waste.waste_report(cursor, *filters)
    return _json(result)


# 조건에 맞는 입고·판매·폐기 변동 이력을 반환합니다.
@routes.get("/movements")
def movement_list():
    return {"movements": list_movements(*_filters())}


def list_movements(product_id, start=None, end=None):
    with transaction(get_db(), isolation="REPEATABLE READ", readonly=True) as cursor:
        return _json(waste.movements(cursor, product_id, start, end))
