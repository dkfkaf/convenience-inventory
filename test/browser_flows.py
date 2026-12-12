import os
from contextlib import closing
from datetime import timedelta
from threading import Thread
from uuid import uuid4

import pytest
from playwright.sync_api import expect, sync_playwright
from werkzeug.serving import make_server

from backend.inventory_app import inventory, risk


def create_product(page, inventory_case, label):
    name = f"{label} {uuid4().hex[:8]}"
    page.get_by_role("link", name="상품 등록", exact=True).click()
    form = page.get_by_role("form", name="상품 등록")
    form.get_by_label("상품명").fill(name)
    form.get_by_label("판매가 (원)").fill("2000")
    form.get_by_label("기본 매입원가 (원)").fill("1100")
    form.get_by_role("button", name="상품 등록", exact=True).click()
    expect(page.get_by_role("heading", name=name)).to_be_visible()
    inventory_case.product_ids.append(int(page.url.rsplit("/", 1)[1]))


def register_lot(page, stock, expires_on):
    page.get_by_role("link", name="로트 등록", exact=True).click()
    form = page.get_by_role("form", name="로트 등록")
    form.get_by_label("입고 수량 (개)").fill(str(stock))
    form.get_by_label("소비기한", exact=True).fill(expires_on.isoformat())
    form.get_by_role("button", name="로트 등록", exact=True).click()
    expect(form).not_to_be_visible()
    expiry_cell = page.locator("td:nth-child(3)").filter(has_text=expires_on.isoformat())
    row = page.get_by_role("row").filter(has=expiry_cell)
    return row.get_by_role("rowheader").inner_text().strip()


def record_sale(page, units):
    page.get_by_role("link", name="판매 기록", exact=True).click()
    form = page.get_by_role("form", name="판매 기록")
    form.get_by_label("판매 수량 (개)").fill(str(units))
    form.get_by_role("button", name="판매 저장").click()


@pytest.fixture
def browser_page(inventory_case):
    server = make_server("127.0.0.1", 0, inventory_case.app, threaded=True)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    entry = f"http://127.0.0.1:{server.server_port}/"
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel=os.getenv("INVENTORY_BROWSER_CHANNEL") or None)
            page = browser.new_page(java_script_enabled=False)
            page_errors = []
            page.on("pageerror", page_errors.append)
            page.goto(entry)
            try:
                yield page, entry
                assert not page_errors, page_errors
            finally:
                browser.close()
    finally:
        server.shutdown()
        worker.join()
        server.server_close()


def test_browser_inventory_and_sales(inventory_case, browser_page):
    page, entry = browser_page
    today = inventory_case.today
    create_product(page, inventory_case, "입고 합계")
    register_lot(page, 5, today)
    register_lot(page, 8, today + timedelta(days=1))
    expect(page.locator(".stock-summary dd").first).to_have_text("13개")

    page.get_by_role("navigation", name="주 메뉴").get_by_role("link", name="상품·재고").click()
    create_product(page, inventory_case, "소비기한 우선 차감")
    first_lot = register_lot(page, 5, today + timedelta(days=2))
    earlier_lot = register_lot(page, 2, today)
    record_sale(page, 4)
    expect(page.locator(".stock-summary .available dd")).to_have_text("3개")
    changes = page.get_by_role("region", name="선택 상품 변동이력")
    expect(changes.locator("tr.highlighted")).to_have_count(2)
    changes.get_by_role("link", name="판매 #").first.click()
    sales = page.get_by_role("region", name="판매 기록", exact=True)
    expect(sales.get_by_role("listitem")).to_have_text([f"로트 {earlier_lot} · 2개", f"로트 {first_lot} · 2개"])

    page.get_by_role("link", name="상품·재고").click()
    create_product(page, inventory_case, "판매 가능 수량 초과")
    register_lot(page, 3, today - timedelta(days=1))
    register_lot(page, 5, today + timedelta(days=3))
    record_sale(page, 6)
    expect(page.get_by_role("alert")).to_have_text("판매 가능한 재고가 부족합니다.")
    expect(page.get_by_label("판매 수량 (개)")).to_have_value("6")
    expect(page.locator(".stock-summary dd")).to_have_text(["8개", "5개", "3개"])
    page.goto(f"{entry}app/sales?product_id={inventory_case.product_ids[-1]}")
    expect(page.get_by_text("해당 기간과 상품에 판매 기록이 없습니다.")).to_be_visible()

    page.set_viewport_size({"width": 375, "height": 780})
    menu = page.get_by_role("navigation", name="주 메뉴").get_by_role("link", name="재고변동이력")
    menu.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("heading", name="재고변동이력", exact=True)).to_be_visible()
    skip = page.get_by_role("link", name="본문으로 이동")
    skip.focus()
    page.keyboard.press("Enter")
    expect(page.get_by_role("main")).to_be_focused()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_browser_risk_waste_and_promotions(inventory_case, confirmation_window, browser_page, monkeypatch):
    page, entry = browser_page
    today = inventory_case.today
    forecast_name, candidate_name, expired_name, midnight_name = (
        f"{label} {uuid4().hex[:8]}" for label in ("수요 예측", "행사 비교", "폐기 검수", "자정 경계")
    )
    with closing(inventory_case.connect()) as connection:
        forecast = inventory_case.create_product(connection, name=forecast_name, sale_price_won=2000, purchase_cost_won=1100)
        candidate = inventory_case.create_product(connection, name=candidate_name, sale_price_won=2000, purchase_cost_won=1100)
        expired = inventory_case.create_product(connection, name=expired_name, sale_price_won=2000, purchase_cost_won=1100)
        midnight = inventory_case.create_product(connection, name=midnight_name, sale_price_won=2000, purchase_cost_won=1100)
        for product, quantity, expires_on in ((forecast, 26, today), (forecast, 8, today + timedelta(days=2)),
                                             (candidate, 6, None), (expired, 5, today - timedelta(days=1)),
                                             (midnight, 23, today)):
            inventory.register_lot(connection, product, quantity, expires_on, None, str(uuid4()), clock=lambda: inventory_case.clock(8))
        for offset in (7, 4, 1):
            for product in (forecast, midnight):
                inventory.record_sale(connection, product, 7, str(uuid4()), clock=lambda: inventory_case.clock(offset))
        for day in confirmation_window:
            risk.set_confirmation(connection, day, True, inventory_case.clock()[1])

    nav = page.get_by_role("navigation", name="주 메뉴")
    nav.get_by_role("link", name="위험 경보").click()
    forecast_card = page.get_by_role("region", name=forecast_name)
    expect(forecast_card.get_by_text("2,200원", exact=True)).to_have_count(2)
    expect(page.get_by_role("region", name=candidate_name).get_by_text("장기 미판매", exact=True)).to_be_visible()
    midnight_card = page.get_by_role("region", name=midnight_name)
    expect(midnight_card.locator(".details-grid dd").first).to_have_text("2개")

    page.get_by_role("link", name="판매 확인 관리").click()
    zero_day = confirmation_window[1].isoformat()
    row = page.get_by_role("region", name="최근 7일 판매 확인").get_by_role("row").filter(has_text=zero_day)
    expect(row.get_by_text("0개", exact=True)).to_be_visible()
    row.get_by_role("button", name=f"{zero_day} 확인 취소").click()
    expect(row.get_by_text("미상", exact=True)).to_be_visible()
    nav.get_by_role("link", name="위험 경보").click()
    expect(page.get_by_role("region", name=candidate_name).get_by_text("장기 미판매 판정 보류", exact=True)).to_be_visible()
    page.get_by_role("link", name="판매 확인 관리").click()
    page.get_by_role("button", name=f"{zero_day} 판매 확인").click()
    expect(page.get_by_role("button", name=f"{zero_day} 확인 취소")).to_be_visible()

    nav.get_by_role("link", name="프로모션").click()
    page.get_by_role("link", name=candidate_name).click()
    expect(page.get_by_text("2+1 우선 검토", exact=True)).to_be_visible()
    expect(page.get_by_role("row").filter(has_text="233.33원").get_by_text("저수익", exact=True)).to_be_visible()
    page.goto(f"{entry}app/products/{candidate}")
    record_sale(page, 4)
    expect(page.locator(".stock-summary .available dd")).to_have_text("2개")
    page.goto(f"{entry}app/promotions/{candidate}")
    expect(page.get_by_text("행사 검토 유보", exact=False)).to_be_visible()

    page.set_viewport_size({"width": 375, "height": 780})
    nav.get_by_role("link", name="상품·재고", exact=True).click()
    catalog = page.get_by_role("region", name="상품 목록")
    catalog.get_by_label("상품명 검색").fill("폐기 검수")
    catalog.get_by_label("재고 상태").select_option("expired")
    catalog.get_by_role("button", name="조회").click()
    expect(catalog.get_by_role("link", name=expired_name, exact=True)).to_be_visible()
    expect(catalog.get_by_role("link", name=forecast_name, exact=True)).to_have_count(0)
    catalog.get_by_role("link", name=expired_name, exact=True).click()
    expect(catalog).not_to_be_visible()
    expect(page.locator(".stock-summary .danger dd")).to_have_text("5개")
    page.get_by_role("link", name="폐기 등록").click()
    form = page.get_by_role("form", name="폐기 등록")
    form.get_by_label("로트", exact=True).select_option(index=1)
    form.get_by_label("폐기 수량 (개)").fill("3")
    form.get_by_label("폐기 사유").fill("소비기한 경과")
    form.get_by_role("button", name="폐기 저장").click()
    expect(page.get_by_role("heading", name=expired_name, exact=True)).to_be_visible()
    expect(page.locator(".stock-summary .danger dd")).to_have_text("2개")
    changes = page.get_by_role("region", name="선택 상품 변동이력")
    expect(changes.locator("tr.highlighted")).to_contain_text("-3개")
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

    page.get_by_role("link", name="상품 목록", exact=True).click()
    expect(catalog.get_by_label("상품명 검색")).to_have_value("폐기 검수")
    expect(catalog.get_by_label("재고 상태")).to_have_value("expired")
    catalog.get_by_role("link", name=expired_name, exact=True).click()
    page.get_by_role("navigation", name="상품 상세").get_by_role("link", name="변동이력").click()
    changes.get_by_role("link", name="폐기 #").click()
    page.set_viewport_size({"width": 1280, "height": 800})
    report = page.get_by_role("region", name="실제 폐기 기록")
    expect(report.get_by_role("cell", name="3,300원")).to_be_visible()
    report.get_by_role("link", name="변동이력 보기").click()
    movement = page.get_by_role("row").filter(has_text="-3개")
    expect(movement).to_contain_text(expired_name)
    movement.get_by_role("link", name="폐기 #").click()
    expect(report.locator("tr.highlighted")).to_contain_text("3,300원")
    report.locator("tr.highlighted").get_by_role("link", name=expired_name).click()
    page.get_by_role("link", name="상품 수정").click()
    edit_form = page.get_by_role("form", name="상품 수정")
    edit_form.get_by_label("기본 매입원가 (원)").fill("1400")
    edit_form.get_by_role("button", name="변경 저장").click()
    expect(page.get_by_text("1,400원", exact=True)).to_be_visible()
    page.goto(f"{entry}app/waste?product_id={expired}")
    expect(report.get_by_role("cell", name="3,300원")).to_be_visible()

    monkeypatch.setitem(inventory_case.app.config, "CLOCK", lambda: inventory_case.instant + timedelta(hours=12))
    nav.get_by_role("link", name="위험 경보").click()
    page.get_by_role("link", name="소비기한 경과").click()
    expect(midnight_card.locator(".details-grid dd").nth(0)).to_have_text("0개")
    expect(midnight_card.locator(".details-grid dd").nth(1)).to_have_text("2개")
