"""Start a Windows demo with its own temporary MySQL database."""

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import webbrowser
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from secrets import token_hex
from threading import Thread
from uuid import uuid4

import mysql.connector
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.inventory_app import create_app
from backend.inventory_app.db import get_db, initialize
from backend.inventory_app.demo import seed
from backend.inventory_app.routes import _clock


HOST = "127.0.0.1"
PRODUCTS = (
    ("시연 샌드위치", 3, "소비기한 경과"),
    ("시연 주먹밥", 2, "소비기한 경과"),
    ("시연 도시락", 1, "포장 파손"),
)


def bootstrap_mysql(process, port, password, root_password, log):
    for _ in range(40):
        if process.poll() is not None:
            raise RuntimeError(f"MySQL 시작 실패. 로그: {log}")
        try:
            connection = mysql.connector.connect(host=HOST, port=port, user="root", connection_timeout=1)
        except mysql.connector.Error:
            time.sleep(0.25)
        else:
            break
    else:
        raise RuntimeError(f"MySQL 준비 시간 초과. 로그: {log}")

    with closing(connection), closing(connection.cursor()) as cursor:
        cursor.execute("CREATE DATABASE inventory_demo CHARACTER SET utf8mb4")
        cursor.execute("CREATE USER 'inventory_demo'@'127.0.0.1' IDENTIFIED BY %s", (password,))
        cursor.execute("GRANT ALL PRIVILEGES ON inventory_demo.* TO 'inventory_demo'@'127.0.0.1'")
        cursor.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (root_password,))


def stop_mysql(process, port, root_password):
    if process.poll() is not None:
        return
    try:
        with closing(mysql.connector.connect(
            host=HOST, port=port, user="root", password=root_password, connection_timeout=2,
        )) as connection, closing(connection.cursor()) as cursor:
            cursor.execute("SHUTDOWN")
        process.wait(timeout=10)
    except (mysql.connector.Error, subprocess.TimeoutExpired):
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)


def seed_preview(app):
    with app.app_context():
        connection = get_db()
        initialize(connection)
        seed(connection, *_clock())

    client = app.test_client()
    products = client.get("/products").json["products"]
    for prefix, quantity, reason in PRODUCTS:
        product = next(item for item in products if item["name"].startswith(prefix))
        details = client.get(f"/products/{product['id']}").json
        lot = next(item for item in details["lots"] if item["remaining_quantity"] >= quantity)
        saved = client.post("/waste", json={
            "lot_id": lot["id"], "quantity": quantity, "disposed_on": details["as_of"],
            "reason": reason, "request_key": str(uuid4()),
        })
        if saved.status_code != 201:
            raise RuntimeError(f"시연 폐기 기록 준비 실패: {saved.json}")


def serve_preview(server, check):
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    url = f"http://{HOST}:{server.server_port}/app/waste"
    try:
        with closing(HTTPConnection(HOST, server.server_port, timeout=5)) as connection:
            connection.request("GET", "/app/waste")
            page = connection.getresponse()
            html = page.read().decode("utf-8")
            if page.status != 200 or "<h1>폐기 관리</h1>" not in html:
                raise RuntimeError(f"폐기 관리 화면 응답을 확인할 수 없습니다. HTTP {page.status}")
            if check:
                connection.request("GET", "/waste")
                response = connection.getresponse()
                report = json.loads(response.read())
                if response.status != 200 or report["total"] != {"quantity": 6, "loss_won": 6600}:
                    raise RuntimeError("시연 폐기 합계 검수에 실패했습니다.")
                print("폐기 6개, 손실 6,600원 확인.")
        print(f"폐기 관리 화면 HTTP 200 확인. {url}", flush=True)
        if not check:
            webbrowser.open(url)
            worker.join()
    finally:
        server.shutdown()
        worker.join()


def main():
    parser = argparse.ArgumentParser(description="편의점 재고관리 Windows 시연을 실행합니다.")
    parser.add_argument("--port", type=int, default=57450, help="시연 서버 포트 (기본 57450, 0이면 자동 선택)")
    parser.add_argument("--check", action="store_true", help="시연 데이터와 화면 응답을 확인한 뒤 종료")
    args = parser.parse_args()

    mysql = shutil.which("mysqld") or Path(os.environ["ProgramFiles"]) / "MySQL/MySQL Server 8.4/bin/mysqld.exe"
    if not Path(mysql).is_file():
        raise SystemExit("MySQL 8.4 서버를 설치하거나 mysqld.exe가 있는 폴더를 PATH에 추가하세요.")

    temp_root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix="inventory-demo-", dir=temp_root) as name:
        directory = Path(name).resolve()
        data = directory / "data"
        log = directory / "mysql.log"
        command = [str(mysql), "--no-defaults", f"--datadir={data}", f"--log-error={log}"]
        try:
            subprocess.run([*command, "--initialize-insecure"], check=True, creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.CalledProcessError as error:
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            raise SystemExit("시연용 MySQL 데이터 디렉터리를 초기화할 수 없습니다.") from error

        with closing(socket.socket()) as listener:
            listener.bind((HOST, 0))
            db_port = listener.getsockname()[1]
        password, root_password = token_hex(24), token_hex(24)
        process = subprocess.Popen(
            [*command, f"--port={db_port}", f"--bind-address={HOST}", "--mysqlx=0", "--no-monitor"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        try:
            bootstrap_mysql(process, db_port, password, root_password, log)
            app = create_app({
                "DB_HOST": HOST, "DB_PORT": db_port, "DB_NAME": "inventory_demo",
                "DB_USER": "inventory_demo", "DB_PASSWORD": password, "DEMO_DATE": "2026-11-18",
            })
            seed_preview(app)
            with make_server(HOST, args.port, app, threaded=True) as server:
                serve_preview(server, args.check)
        except KeyboardInterrupt:
            pass
        except RuntimeError:
            if log.exists():
                print(log.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            raise
        finally:
            stop_mysql(process, db_port, root_password)


if __name__ == "__main__":
    main()
