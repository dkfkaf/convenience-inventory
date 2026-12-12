from datetime import datetime
from decimal import Decimal
from hmac import compare_digest
from secrets import token_urlsafe
from uuid import uuid4

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from . import routes as api
from .inventory import InventoryError

web = Blueprint("web", __name__, url_prefix="/app")
NAVIGATION = (
    ("products", "상품·재고"),
    ("sales", "판매"),
    ("risks", "위험 경보"),
    ("waste", "폐기"),
    ("movements", "재고변동이력"),
    ("promotions", "프로모션"),
)
RISK_FILTERS = {
    "": "전체", "expiring": "소비기한 임박", "expired": "소비기한 경과",
    "disposal_risk": "폐기 위험", "unsold": "장기 미판매",
}
FILTER_NAMES = ("product_id", "from", "to")
STOCK_FILTERS = {"": "전체 상품", "available": "판매 가능", "expired": "기한 경과 있음"}
STOCK_ACTIONS = {"lot": "로트 등록", "sale": "판매 기록", "waste": "폐기 등록"}


@web.context_processor
def page_context():
    return {"navigation": NAVIGATION, "csrf_token": _csrf_token}


def _csrf_token():
    if "inventory_csrf" not in session:
        session["inventory_csrf"] = token_urlsafe(32)
    return session["inventory_csrf"]


@web.before_request
def check_form_token():
    if request.method == "POST":
        actual = request.form.get("csrf_token", "")
        expected = session.get("inventory_csrf")
        if not expected or not compare_digest(actual.encode(), expected.encode()):
            raise InventoryError("invalid_token", "페이지를 다시 열고 입력을 제출하세요.", 403)


@web.errorhandler(InventoryError)
def page_error(error):
    return render_template("error.html", title="요청을 처리할 수 없습니다", error=error), error.status


@web.app_template_filter("amount")
def amount(value):
    return f"{Decimal(str(value)):,f}"


@web.app_template_filter("store_time")
def store_time(value):
    return datetime.fromisoformat(value).astimezone(api.SEOUL).strftime("%Y-%m-%d %H:%M:%S")


def _input_integer(value):
    if value is not None and len(value) <= 20 and value.isascii() and value.isdecimal():
        return int(value)
    return value


def _payload(*integer_fields):
    values = request.form.to_dict()
    for name in integer_fields:
        values[name] = _input_integer(values.get(name))
    return values


def _form_request_key(values, error):
    key = values.get("request_key")
    if not key or (error and error.field == "request_key"):
        key = str(uuid4())
    return key


def _render_form(template, values, error=None, **context):
    return render_template(
        template, values=values, request_key=_form_request_key(values, error), error=error, **context,
    ), error.status if error else 200


def _filters():
    return {name: request.args.get(name, "") for name in FILTER_NAMES}


def _read_report(view, empty):
    try:
        return view(), None
    except InventoryError as error:
        if error.status != 422:
            raise
        return empty, error


def _product_for(products, selected_id):
    return next((product for product in products if str(product["id"]) == str(selected_id)), None)


def _stock_filters():
    state = request.args.get("stock", "")
    return {"q": request.args.get("q", "").strip()[:120] or None,
            "stock": state if state and state in STOCK_FILTERS else None}


def _workspace(filters, product=None, tab="lots", action=None, values=None, error=None):
    products = api.product_list()["products"]
    query = (filters["q"] or "").casefold()
    stock_field = filters["stock"]
    matching = [item for item in products if query in item["name"].casefold() and (
        not stock_field or item[stock_field] > 0
    )]
    explicit_product = product is not None
    if not explicit_product and matching:
        product = api.product_detail(matching[0]["id"])
    movements = api.list_movements(product["id"]) if product and tab == "movements" else []
    return _render_form(
        "products.html", values or {}, error,
        section="products", title=product["name"] if explicit_product else "상품·재고",
        products=matching, product=product, explicit_product=explicit_product, filters=filters,
        stock_filters=STOCK_FILTERS, tab=tab, action=action, action_label=STOCK_ACTIONS.get(action),
        movements=movements, lot_id=request.args.get("lot_id"),
        record_kind=request.args.get("record_kind"), record_id=request.args.get("record_id"),
    )


@web.get("/products")
def products():
    return _workspace(_stock_filters())


@web.route("/products/<int:product_id>", methods=("GET", "POST"))
def product(product_id):
    product = api.product_detail(product_id)
    filters = _stock_filters()
    tab = "movements" if request.args.get("tab") == "movements" else "lots"
    action = request.args.get("action")
    values, error = {"expiry_kind": "dated", "disposed_on": product["as_of"]}, None
    if action not in STOCK_ACTIONS:
        action = None
    if request.method == "POST":
        if not action:
            raise InventoryError("invalid_input", "입고, 판매, 폐기 중 작업을 선택하세요.")
        values = _action_values(action)
        try:
            result = _save_stock_action(product, action, values)
            return redirect(url_for(".product", product_id=product_id, **filters, **result), code=303)
        except InventoryError as failure:
            error = failure
    return _workspace(filters, product, tab, action, values, error)


def _lot_values():
    values = _payload("quantity", "unit_cost_won")
    if values["unit_cost_won"] == "":
        values["unit_cost_won"] = None
    return values


def _action_values(action):
    if action == "lot":
        return _lot_values()
    return _payload("lot_id", "quantity") if action == "waste" else _payload("quantity")


def _save_stock_action(product, action, values):
    product_id = product["id"]
    if action == "lot":
        lot_id, replayed = api.save_lot(values, product_id)
        flash(f"이미 등록된 로트 #{lot_id}를 불러왔습니다." if replayed else f"로트 #{lot_id}를 등록했습니다.")
        return {"lot_id": lot_id}
    if action == "sale":
        record_id, replayed = api.save_sale({**values, "product_id": product_id})
        flash(f"기존 판매 #{record_id}를 불러왔습니다." if replayed else f"판매 #{record_id}를 저장했습니다.")
        return {"tab": "movements", "record_kind": "SALE", "record_id": record_id}
    record_id, replayed, _ = _save_product_waste(product, values)
    flash(f"기존 폐기 #{record_id}를 불러왔습니다." if replayed else f"폐기 #{record_id}를 저장했습니다.")
    return {"tab": "movements", "record_kind": "WASTE", "record_id": record_id}


def _save_product_waste(product, values):
    if not product or not any(lot["id"] == values["lot_id"] for lot in product["lots"]):
        raise InventoryError("invalid_input", "선택한 상품에 속한 로트를 선택하세요.", field="lot_id")
    return api.save_waste(values)


@web.route("/products/new", methods=("GET", "POST"))
@web.route("/products/<int:product_id>/edit", methods=("GET", "POST"))
def product_form(product_id=None):
    product = api.product_detail(product_id) if product_id is not None else None
    filters = _stock_filters()
    values, error = product or {}, None
    if request.method == "POST":
        values = _payload("sale_price_won", "purchase_cost_won")
        try:
            saved_id = api.save_product(values, product_id)
            if product:
                flash("상품 정보를 수정했습니다.")
            return redirect(url_for(".product", product_id=saved_id, **filters), code=303)
        except InventoryError as failure:
            error = failure
    return _render_form(
        "product_form.html", values, error, section="products", product=product, filters=filters,
        title="상품 수정" if product else "상품 등록",
    )


@web.route("/products/<int:product_id>/lots/new", methods=("GET", "POST"))
def lot_form(product_id):
    product = api.product_detail(product_id)
    values, error = {"expiry_kind": "dated"}, None
    if request.method == "POST":
        values = _lot_values()
        try:
            lot_id, replayed = api.save_lot(values, product_id)
            flash(f"이미 등록된 로트 #{lot_id}를 불러왔습니다." if replayed else f"로트 #{lot_id}를 등록했습니다.")
            return redirect(url_for(".product", product_id=product_id, lot_id=lot_id), code=303)
        except InventoryError as failure:
            error = failure
    return _render_form("lot_form.html", values, error, section="products", product=product, title="로트 등록")


@web.route("/sales", methods=("GET", "POST"))
def sales():
    filters = _filters()
    values, error = {"product_id": filters["product_id"]}, None
    if request.method == "POST":
        values = _payload("product_id", "quantity")
        try:
            sale_id, replayed = api.save_sale(values)
            flash(f"기존 판매 #{sale_id}를 불러왔습니다." if replayed else f"판매 #{sale_id}를 저장했습니다.")
            return redirect(url_for(".sales", product_id=values["product_id"], record_id=sale_id), code=303)
        except InventoryError as failure:
            error = failure
    products = api.product_list()["products"]
    report, filter_error = _read_report(api.sale_list, {"sales": []})
    days = api.confirmation_list()["day_confirmations"]
    return _render_form(
        "sales.html", values, error, section="sales", title="판매", filters=filters, filter_error=filter_error,
        products=products, selected=_product_for(products, values["product_id"]), days=days,
        sales=report["sales"], record_id=request.args.get("record_id"),
    )


@web.post("/sales/confirm")
def confirm_sale_day():
    values = request.form.to_dict()
    values["confirmed"] = {"yes": True, "no": False}.get(values.get("confirmed"))
    api.save_confirmation(values)
    return redirect(url_for(".sales", _anchor="sale-confirmations", **_filters()), code=303)


@web.get("/risks")
def risks():
    return render_template(
        "risks.html", section="risks", title="위험 경보", report=api.risk_list(),
        risk_filters=RISK_FILTERS, kind=request.args.get("kind", ""),
    )


@web.get("/promotions")
def promotions():
    return render_template("promotions.html", section="promotions", title="프로모션", report=api.promotion_list())


@web.get("/promotions/<int:product_id>")
def promotion(product_id):
    report = api.promotion_detail(product_id)
    return render_template("promotion.html", section="promotions", title=report["name"], report=report)


@web.get("/waste")
def waste():
    report, filter_error = _read_report(api.waste_list, None)
    return render_template(
        "waste.html", section="waste", title="폐기", products=api.product_list()["products"],
        filters=_filters(), filter_error=filter_error, report=report, record_id=request.args.get("record_id"),
    )


@web.route("/waste/new", methods=("GET", "POST"))
def waste_form():
    products = api.product_list()["products"]
    selected_id = (request.form if request.method == "POST" else request.args).get("product_id", "")
    selected = _product_for(products, selected_id)
    product = api.product_detail(selected["id"]) if selected else None
    values, error = {"disposed_on": product["as_of"] if product else ""}, None
    if request.method == "POST":
        values = _payload("lot_id", "quantity")
        try:
            waste_id, replayed, disposed_on = _save_product_waste(product, values)
            flash(f"기존 폐기 #{waste_id}를 불러왔습니다." if replayed else f"폐기 #{waste_id}를 저장했습니다.")
            return redirect(url_for(".waste", product_id=product["id"], record_id=waste_id, **{
                "from": disposed_on, "to": disposed_on,
            }), code=303)
        except InventoryError as failure:
            error = failure
    return _render_form(
        "waste_form.html", values, error, section="waste", title="폐기 등록", products=products, product=product,
    )


@web.get("/movements")
def movements():
    report, filter_error = _read_report(api.movement_list, {"movements": []})
    return render_template(
        "movements.html", section="movements", title="재고변동이력", products=api.product_list()["products"],
        filters=_filters(), filter_error=filter_error, movements=report["movements"],
    )
