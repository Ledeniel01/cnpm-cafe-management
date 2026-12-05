"""Lệnh chuẩn bị CSDL Cafe, dữ liệu demo và tài khoản nhân viên."""
import click
from flask.cli import with_appcontext
from sqlalchemy import inspect, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from . import constants as C
from .extensions import db
from .models import DiningTable, Fee, Ingredient, MenuItem, User
from .services.catalog import sync_menu_categories


# Nâng tại chỗ từ PR tuần 1 đầu tiên, chỉ khi các bảng nghiệp vụ cũ còn rỗng.
OLD_SCHEMA_UPDATES = {
    "orders": {
        "columns": {
            "delivery_address": "VARCHAR(255) NULL",
            "submission_key": "VARCHAR(64) NOT NULL",
            "submission_fingerprint": "VARCHAR(64) NOT NULL",
            "payment_status": "VARCHAR(20) NOT NULL",
            "unpaid_reason": "VARCHAR(255) NOT NULL",
            "service_fee_rate": "DECIMAL(5,2) NOT NULL",
            "fulfilled_at": "DATETIME NULL",
            "fulfilled_by_id": "INTEGER NULL",
        },
        "clauses": (
            "MODIFY COLUMN customer_phone VARCHAR(30) NOT NULL",
            "ADD UNIQUE (submission_key)",
            "ADD INDEX ix_orders_payment_status (payment_status)",
            "ADD FOREIGN KEY (fulfilled_by_id) REFERENCES users (id)",
        ),
    },
    "stock_receipts": {
        "columns": {"received_date": "DATE NOT NULL", "submission_key": "VARCHAR(64) NOT NULL"},
        "clauses": ("ADD UNIQUE (submission_key)",),
    },
    "stock_receipt_lines": {
        "columns": {"unit": "VARCHAR(20) NOT NULL"},
        "clauses": (),
    },
}


def _require_mysql_database(database):
    engine = db.engine
    if engine.dialect.name != "mysql" or engine.url.database != database:
        raise click.ClickException("Tên xác nhận phải trùng CSDL MySQL Cafe trong CNPM_DATABASE_URL.")
    return engine


def _schema_updates(engine):
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    statements = []
    with engine.connect() as conn:
        for table in db.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            actual = {col["name"]: col for col in inspector.get_columns(table.name)}
            missing = set(table.columns.keys()) - actual.keys()
            if not missing:
                continue
            if table.name == "menu_items" and missing == {"image_filename"}:
                statements.append("ALTER TABLE menu_items ADD COLUMN image_filename VARCHAR(48) NULL")
                continue
            upgrade = OLD_SCHEMA_UPDATES.get(table.name)
            if not upgrade or missing != set(upgrade["columns"]):
                raise click.ClickException(f"Bảng {table.name} có cấu trúc khác phiên bản dự kiến.")
            if conn.exec_driver_sql(f"SELECT 1 FROM {table.name} LIMIT 1").first():
                raise click.ClickException(f"Bảng {table.name} đã có dữ liệu. Cần kế hoạch nâng riêng.")
            additions = [f"ADD COLUMN {name} {spec}" for name, spec in upgrade["columns"].items()]
            statements.append(f"ALTER TABLE {table.name} " + ", ".join([*additions, *upgrade["clauses"]]))
    return statements


@click.command("init-cafe-db")
@click.option("--database", required=True, help="Tên CSDL MySQL Cafe đã tạo.")
@with_appcontext
def init_cafe_db(database):
    """Tạo bảng hoặc cập nhật model Cafe cũ trong lúc app đang dừng."""
    engine = _require_mysql_database(database)
    try:
        statements = _schema_updates(engine)
        for statement in statements:
            with engine.begin() as connection:
                connection.exec_driver_sql(statement)
        db.create_all()
        sync_menu_categories()
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise click.ClickException("Không chuẩn bị được bảng Cafe. Kiểm kết nối và quyền tạo/sửa bảng.") from error
    click.echo("Cấu trúc CSDL Cafe đã sẵn sàng.")


def _add_if_missing(model, match, values):
    if db.session.scalar(select(model).filter_by(**match)) is None:
        db.session.add(model(**match, **values))


@click.command("seed-cafe-demo")
@click.option("--database", required=True, help="Tên CSDL demo Cafe đã xác nhận.")
@with_appcontext
def seed_cafe_demo(database):
    """Thêm món, bàn, phí và nguyên liệu mẫu nếu chúng chưa có."""
    _require_mysql_database(database)
    try:
        sync_menu_categories()
        _add_if_missing(MenuItem, {"name": "Cà phê sữa"}, {"category": "Cafe", "unit": "ly", "price": 25000})
        _add_if_missing(MenuItem, {"name": "Bánh bơ"}, {"category": "Bánh", "unit": "cái", "price": 30000})
        _add_if_missing(DiningTable, {"code": "B01"}, {"name": "Bàn 1"})
        _add_if_missing(Fee, {"code": C.SERVICE_FEE_CODE}, {
            "name": "Phí phục vụ", "kind": C.FEE_PERCENT, "value": C.DEFAULT_SERVICE_RATE,
        })
        _add_if_missing(Ingredient, {"name": "Hạt cà phê"}, {"unit": "kg", "stock_qty": 20})
        db.session.commit()
    except SQLAlchemyError as error:
        db.session.rollback()
        raise click.ClickException("Chưa thêm được dữ liệu mẫu. Hãy chạy init-cafe-db và kiểm kết nối.") from error
    click.echo("Dữ liệu mẫu Cafe đã sẵn sàng.")


@click.command("create-user")
@click.option("--username", prompt=True)
@click.option("--full-name", default="")
@click.option("--role", type=click.Choice(C.ROLES), default=C.ROLE_STAFF, show_default=True)
@with_appcontext
def create_user(username, full_name, role):
    username = username.strip()
    full_name = full_name.strip()
    if not username or len(username) > 50 or len(full_name) > 100:
        raise click.ClickException("Kiểm tra tên đăng nhập (1–50) và tên hiển thị (tối đa 100).")
    password = click.prompt("Mật khẩu", hide_input=True, confirmation_prompt="Nhập lại mật khẩu")
    if len(password) < 8:
        raise click.ClickException("Mật khẩu cần ít nhất 8 ký tự.")
    try:
        user = User(username=username, full_name=full_name, role=role)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        raise click.ClickException("Tên đăng nhập đã được dùng hoặc dữ liệu không hợp lệ.") from error
    except SQLAlchemyError as error:
        db.session.rollback()
        raise click.ClickException("Không lưu được tài khoản. Kiểm tra CSDL Cafe.") from error
    click.echo(f"Đã tạo {username} ({role}).")


def init_cli(app):
    app.cli.add_command(init_cafe_db)
    app.cli.add_command(seed_cafe_demo)
    app.cli.add_command(create_user)
