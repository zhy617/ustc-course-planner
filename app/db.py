"""PostgreSQL 连接管理、显式事务上下文与按序迁移入口（对齐 Model 4）。"""

from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
from typing import Iterator

from flask import Flask, current_app, g
import psycopg
from psycopg.rows import dict_row

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

DEFAULT_DATABASE_URL = "postgresql://ustc:ustc_dev_pass@localhost:5432/ustc_planner"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS_DIR = PROJECT_ROOT / "db" / "migrations"
SEEDS_DIR = PROJECT_ROOT / "db" / "seeds"


def get_database_url(override_url: str | None = None) -> str:
    """按 显式参数 > Flask 配置 > 环境变量 > 本地默认值 解析 PostgreSQL 连接串。"""
    if override_url:
        return override_url
    try:
        cfg_url = current_app.config.get("DATABASE_URL")
        if cfg_url:
            return cfg_url
    except RuntimeError:
        pass
    return os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)


def connect_db(database_url: str | None = None) -> psycopg.Connection:
    """打开启用 dict_row 与 autocommit=True 的 PostgreSQL 连接。

    读查询默认不挂起空闲事务；多步写操作统一经 transaction(conn) 开启显式事务边界。
    """
    dsn = get_database_url(database_url)
    return psycopg.connect(dsn, row_factory=dict_row, autocommit=True, connect_timeout=3)


def get_db() -> psycopg.Connection:
    """获取绑定在当前 Flask 请求上下文上的 PostgreSQL 连接。"""
    if "db_conn" not in g or g.db_conn.closed:
        g.db_conn = connect_db()
    return g.db_conn


def close_db(_exc: BaseException | None = None) -> None:
    """请求结束时关闭 PostgreSQL 连接。"""
    conn: psycopg.Connection | None = g.pop("db_conn", None)
    if conn is not None and not conn.closed:
        conn.close()


@contextmanager
def transaction(conn: psycopg.Connection) -> Iterator[psycopg.Connection]:
    """显式 PostgreSQL ACID 事务上下文：成功自动 COMMIT，异常自动 ROLLBACK（嵌套时走 SAVEPOINT）。"""
    with conn.transaction():
        yield conn


def run_migrations(
    conn: psycopg.Connection,
    migrations_dir: Path = MIGRATIONS_DIR,
    reset: bool = False,
) -> list[str]:
    """按文件名顺序执行 db/migrations/*.sql。reset=True 时重建 public schema。"""
    applied_now: list[str] = []
    sql_files = sorted(p for p in migrations_dir.glob("*.sql") if p.is_file())

    with transaction(conn):
        with conn.cursor() as cur:
            if reset:
                cur.execute("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    filename VARCHAR(255) PRIMARY KEY,
                    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                );
                """
            )
            cur.execute("SELECT filename FROM schema_migrations;")
            already_applied = {row["filename"] for row in cur.fetchall()}

            for sql_file in sql_files:
                if sql_file.name in already_applied and not reset:
                    continue
                cur.execute(sql_file.read_text(encoding="utf-8"))
                cur.execute(
                    """
                    INSERT INTO schema_migrations (filename)
                    VALUES (%s)
                    ON CONFLICT (filename) DO UPDATE SET applied_at = NOW();
                    """,
                    (sql_file.name,),
                )
                applied_now.append(sql_file.name)

    return applied_now


def run_sql_file(conn: psycopg.Connection, sql_path: Path) -> str:
    """在单个事务中执行指定的 SQL 文件。"""
    if not sql_path.is_file():
        raise FileNotFoundError(f"未找到 SQL 文件: {sql_path}")
    sql_text = sql_path.read_text(encoding="utf-8")
    with transaction(conn):
        with conn.cursor() as cur:
            cur.execute(sql_text)
    return sql_path.name


def init_app(app: Flask) -> None:
    """注册连接清理钩子。"""
    app.teardown_appcontext(close_db)
