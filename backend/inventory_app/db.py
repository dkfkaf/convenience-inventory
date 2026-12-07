from contextlib import closing, contextmanager
from pathlib import Path

import click
import mysql.connector
from flask import current_app, g
from flask.cli import with_appcontext

# 저장소 루트의 SQL 파일을 초기화에 사용합니다.
SCHEMA = Path(__file__).resolve().parents[2] / "db" / "schema.sql"


# 환경 설정에서 접속 정보를 읽어 MySQL 연결을 엽니다.
def connect(config):
    if not config["DB_NAME"] or not config["DB_USER"]:
        raise click.ClickException("INVENTORY_DB_NAME과 INVENTORY_DB_USER를 설정하세요.")
    return mysql.connector.connect(
        host=config["DB_HOST"],
        port=int(config["DB_PORT"]),
        user=config["DB_USER"],
        password=config["DB_PASSWORD"],
        database=config["DB_NAME"],
        charset="utf8mb4",
        connection_timeout=5,
        autocommit=True,
    )


# 요청의 첫 DB 접근에 연결을 만들고 같은 요청에서는 재사용합니다.
def get_db():
    if "db" not in g:
        connection = connect(current_app.config)
        try:
            with closing(connection.cursor()) as cursor:
                cursor.execute("SET SESSION innodb_lock_wait_timeout = 5")
        except Exception:
            connection.close()
            raise
        g.db = connection
    return g.db


# Flask 앱 컨텍스트가 끝날 때 DB 연결을 닫습니다.
def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


# 정상 종료 때 커밋하고 예외가 나면 전체 작업을 롤백합니다.
@contextmanager
def transaction(connection, *, isolation="READ COMMITTED", readonly=False):
    connection.start_transaction(isolation_level=isolation, readonly=readonly)
    try:
        with closing(connection.cursor(dictionary=True, buffered=True)) as cursor:
            yield cursor
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


# 스키마 SQL을 실행하고 각 명령의 결과를 끝까지 소비합니다.
def initialize(connection):
    with closing(connection.cursor()) as cursor:
        cursor.execute(SCHEMA.read_text(encoding="utf-8"))
        while cursor.nextset():
            pass


# Flask CLI에서 초기 스키마를 적용할 수 있게 합니다.
@click.command("init-db")
@with_appcontext
def init_db():
    initialize(get_db())
    click.echo("Inventory tables are ready.")
