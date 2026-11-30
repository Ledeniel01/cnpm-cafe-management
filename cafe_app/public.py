"""Menu, xem trước giá và gửi đơn từ trang khách."""
import re
from secrets import token_urlsafe

from flask import Blueprint, current_app, flash, redirect, render_template, request, session, url_for
from itsdangerous import BadData, URLSafeTimedSerializer
from sqlalchemy.exc import SQLAlchemyError

from . import constants as C
from .extensions import db
from .services.orders import (
    OrderError, create_order, get_active_tables, get_menu_items, quote_cart, quote_stamp,
)


bp = Blueprint("public", __name__)


def _cart(form):
    items = []
    for field in form:
        if not field.startswith("quantity_"):
            continue
        raw = form.get(field, "").strip()
        if not raw or raw == "0":
            continue
        item_id = field.removeprefix("quantity_")
        if (len(form.getlist(field)) != 1 or not re.fullmatch(r"[1-9][0-9]{0,9}", item_id)
                or not re.fullmatch(r"[1-9][0-9]?", raw)):
            raise OrderError("BAD_QUANTITY", "Số lượng mỗi món phải là số nguyên từ 1 đến 99.")
        items.append({"menu_item_id": int(item_id), "quantity": int(raw)})
    return sorted(items, key=lambda item: item["menu_item_id"])


@bp.route("/", methods=["GET", "POST"])
def index():
    owner = session.setdefault("cafe_order_owner", token_urlsafe(24))
    serializer = URLSafeTimedSerializer(current_app.secret_key, salt="cafe-cart")
    values = request.form
    order_type = values.get("order_type", C.ORDER_DINE_IN)
    quote = None
    ticket = ""
    error_message = ""
    status = 200

    try:
        if request.method == "POST":
            items = _cart(values)
            if values.get("action") == "submit":
                try:
                    ticket_data = serializer.loads(values.get("ticket", ""), max_age=3600)
                except BadData:
                    ticket_data = {}
                if ticket_data.get("owner") != owner or ticket_data.get("items") != items:
                    raise OrderError("CART_CHANGED", "Hãy xem lại tổng tiền trước khi đặt món.")
                ticket = values["ticket"]
                order = create_order({
                    "order_type": order_type,
                    "phone": values.get("phone", ""),
                    "table_id": values.get("table_id", type=int),
                    "customer_name": values.get("customer_name", ""),
                    "delivery_address": values.get("delivery_address", ""),
                    "note": values.get("note", ""),
                    "items": items,
                    "expected_quote_stamp": ticket_data["quote"],
                }, submission_key=ticket_data["key"])
                flash(f"Đã nhận đơn {order.code}.", "success")
                return redirect(url_for("public.index"), code=303)

            quote = quote_cart(items)
            ticket = serializer.dumps({
                "owner": owner, "items": items, "quote": quote_stamp(quote), "key": token_urlsafe(32),
            })
    except OrderError as error:
        error_message = error.message
        status = 409 if error.code in {"PRICE_CHANGED", "SUBMISSION_CONFLICT", "CART_CHANGED"} else 400
        if status == 409:
            ticket = ""
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.error("Không lưu được đơn Cafe.")
        error_message = "Chưa xác nhận được đơn. Hãy thử gửi lại trên biểu mẫu này."
        status = 503

    try:
        menu = get_menu_items()
        tables = get_active_tables()
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.error("Không đọc được thực đơn Cafe.")
        menu, tables = [], []
        quote = None
        status = 503
        error_message = "Thực đơn tạm gián đoạn. Vui lòng tải lại trang sau."

    return render_template(
        "public/index.html", menu=menu, tables=tables, values=values, order_type=order_type,
        ticket=ticket, quote=quote, error_message=error_message,
    ), status, {"Cache-Control": "no-store"}
