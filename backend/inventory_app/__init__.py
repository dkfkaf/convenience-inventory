import os
from datetime import date, datetime, time, timezone
from secrets import token_hex
from zoneinfo import ZoneInfo

from flask import Flask, redirect, render_template, request, url_for
from mysql.connector import Error

from .db import close_db, init_db
from .demo import seed_demo
from .inventory import InventoryError
from .routes import routes as api_routes
from .web import web

SEOUL = ZoneInfo("Asia/Seoul")


# 환경 변수와 시연 날짜를 읽고 API, DB 정리, CLI 명령을 연결하는 Flask 앱을 생성합니다.
def create_app(config=None):
    app = Flask(__name__)
    app.config.from_mapping(
        DB_HOST=os.getenv("INVENTORY_DB_HOST", "127.0.0.1"),
        DB_PORT=os.getenv("INVENTORY_DB_PORT", "3306"),
        DB_USER=os.getenv("INVENTORY_DB_USER"),
        DB_PASSWORD=os.getenv("INVENTORY_DB_PASSWORD", ""),
        DB_NAME=os.getenv("INVENTORY_DB_NAME"),
        DEMO_DATE=os.getenv("INVENTORY_DEMO_DATE"),
        CLOCK=None,
        SECRET_KEY=os.getenv("INVENTORY_SECRET_KEY") or token_hex(32),
        SESSION_COOKIE_SAMESITE="Lax",
    )
    if config:
        app.config.update(config)
    # 시연에서는 고정 날짜를, 평소에는 실행 시점의 UTC 시각을 사용합니다.
    if app.config["CLOCK"] is None:
        demo = app.config["DEMO_DATE"]
        if demo:
            fixed = datetime.combine(date.fromisoformat(demo), time(12), SEOUL)
            app.config["CLOCK"] = lambda: fixed
        else:
            app.config["CLOCK"] = lambda: datetime.now(timezone.utc)

    # 라우트, 연결 정리 훅, DB 초기화와 시연용 CLI 명령을 등록합니다.
    app.register_blueprint(api_routes)
    app.register_blueprint(web)
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db)
    app.cli.add_command(seed_demo)

    @app.get("/")
    def index():
        return redirect(url_for("web.products"))

    @app.errorhandler(InventoryError)
    def inventory_error(error):
        return {"error": {"code": error.code, "message": str(error), "field": error.field}}, error.status

    @app.errorhandler(Error)
    def database_error(error):
        if error.errno in (1205, 1213, 2002, 2003, 2006, 2013, 2055):
            code, message, status = "database_unavailable", "잠시 뒤 다시 시도하세요.", 503
        else:
            app.logger.exception("Inventory database error")
            code, message, status = "database_error", "데이터베이스 오류가 발생했습니다.", 500
        if request.blueprint == "web":
            return render_template("error.html", title="데이터를 불러오지 못했습니다", error=message), status
        return {"error": {"code": code, "message": message}}, status

    return app
