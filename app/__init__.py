"""Flask 应用工厂与数据库/模型 CLI 管理入口。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import click
from flask import Flask

from app import db, views
from app.services.demo_seed import seed_demo_plan
from app.services.importers import (
    import_catalog_snapshot,
    import_review_snapshot,
    sync_rule_templates_to_db,
)


def create_app(test_config: dict[str, Any] | None = None) -> Flask:
    """创建并配置科大选课助手 Flask 应用实例。"""
    app = Flask(__name__)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("FLASK_SECRET_KEY", "dev-ustc-course-planner-secret"),
        DATABASE_URL=os.environ.get("DATABASE_URL", db.DEFAULT_DATABASE_URL),
    )

    if test_config is not None:
        app.config.update(test_config)

    db.init_app(app)
    app.register_blueprint(views.bp)
    _register_cli_commands(app)
    return app


def _register_cli_commands(app: Flask) -> None:
    @app.cli.command("init-db")
    @click.option("--reset", is_flag=True, help="先清空重建 public schema 再执行全部迁移。")
    @click.option("--seed", is_flag=True, help="迁移完成后按 Model 1–4 导入默认演示数据。")
    def init_db_command(reset: bool, seed: bool) -> None:
        conn = db.connect_db(app.config.get("DATABASE_URL"))
        try:
            applied = db.run_migrations(conn, reset=reset)
            click.echo(f"已执行迁移: {', '.join(applied) if applied else '（无新增迁移）'}")
            if seed:
                stats = seed_demo_plan(conn)
                click.echo(f"已导入演示数据: {stats}")
        finally:
            conn.close()

    @app.cli.command("sync-rules")
    def sync_rules_command() -> None:
        """同步 rules/ustc/**/*.json（Model 1）到 PostgreSQL。"""
        conn = db.connect_db(app.config.get("DATABASE_URL"))
        try:
            synced = sync_rule_templates_to_db(conn)
            click.echo(f"已同步 {len(synced)} 份培养方案规则模板: {', '.join(synced)}")
        finally:
            conn.close()

    @app.cli.command("import-catalog")
    @click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    def import_catalog_command(json_path: Path) -> None:
        """导入符合 Model 2A 契约的教务开课快照 JSON。"""
        data = json.loads(json_path.read_text(encoding="utf-8"))
        conn = db.connect_db(app.config.get("DATABASE_URL"))
        try:
            stats = import_catalog_snapshot(conn, data)
            click.echo(f"已导入开课快照 {json_path.name}: {stats}")
        finally:
            conn.close()

    @app.cli.command("import-reviews")
    @click.argument("json_path", type=click.Path(exists=True, dir_okay=False, path_type=Path))
    def import_reviews_command(json_path: Path) -> None:
        """导入符合 Model 2B 契约的评课社区快照 JSON。"""
        data = json.loads(json_path.read_text(encoding="utf-8"))
        conn = db.connect_db(app.config.get("DATABASE_URL"))
        try:
            count = import_review_snapshot(conn, data)
            click.echo(f"已导入评课快照 {json_path.name}: {count} 条")
        finally:
            conn.close()

    @app.cli.command("seed-demo")
    def seed_demo_command() -> None:
        """重置并重新导入演示共享计划数据。"""
        conn = db.connect_db(app.config.get("DATABASE_URL"))
        try:
            stats = seed_demo_plan(conn)
            click.echo(f"已重置演示数据: {stats}")
        finally:
            conn.close()
