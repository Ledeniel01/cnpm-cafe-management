from datetime import timedelta
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from . import constants as C
from .extensions import db
from .models import Order
from .permissions import role_required
from .services.orders import (
    OrderError, cancel_order, confirm_order, edit_order_items, fulfill_order,
    get_menu_items, mark_order_paid, set_unpaid_reason,
)


staff_bp = Blueprint("staff", __name__, url_prefix="/staff")
STATUS = {
    C.STATUS_NEW: "Mới",
    C.STATUS_CONFIRMED: "Đã xác nhận",
    C.STATUS_FULFILLED: "Đã phục vụ / giao",
    C.STATUS_CANCELLED: "Đã hủy",
}


@staff_bp.app_template_filter("cafe_vnd")
def vnd(value):
    return f"{int(value):,}".replace(",", ".") + " ₫"


@staff_bp.app_template_filter("cafe_vn_time")
def vn_time(value):
    return (value + timedelta(hours=7)).strftime("%d/%m/%Y %H:%M") if value else "—"


@staff_bp.get("/")
@login_required
@role_required(C.ROLE_STAFF, C.ROLE_CASHIER)
def index():
    orders = db.paginate(select(Order).order_by(Order.id.desc()), per_page=30, max_per_page=30)
    return render_template("staff/orders.html", orders=orders, statuses=STATUS)


@staff_bp.get("/orders/<int:order_id>/")
@login_required
@role_required(C.ROLE_STAFF, C.ROLE_CASHIER)
def order_detail(order_id):
    if not 0 < order_id <= 2_147_483_647:
        abort(404)
    order = db.get_or_404(Order, order_id)
    can_serve = current_user.role in (C.ROLE_STAFF, C.ROLE_ADMIN)
    can_pay = current_user.role in (C.ROLE_CASHIER, C.ROLE_ADMIN)
    unpaid = order.payment_status == C.PAYMENT_UNPAID
    at_table = order.order_type == C.ORDER_DINE_IN
    ready_to_pay = order.status == C.STATUS_FULFILLED or (
        at_table and order.status == C.STATUS_CONFIRMED
    )
    cancelled = order.status == C.STATUS_CANCELLED
    can_edit = can_serve and unpaid and not cancelled
    edit_lines, new_items = [], []
    if can_edit:
        in_order = {line.menu_item_id for line in order.items}
        new_items = [m for m in get_menu_items() if m["id"] not in in_order]
        edit_lines = order.items
    return render_template(
        "staff/order_detail.html", order=order, status=STATUS[order.status],
        at_table=at_table, unpaid=unpaid, cancelled=cancelled,
        can_confirm=can_serve and unpaid and order.status == C.STATUS_NEW,
        can_fulfill=can_serve and order.status == C.STATUS_CONFIRMED,
        can_pay=can_pay and unpaid and not cancelled and ready_to_pay,
        can_edit=can_edit, edit_lines=edit_lines, new_items=new_items,
        max_items=C.MAX_CART_ITEMS,
    )


def _edit_items(form):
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
    return items


def _apply(order_id, action, message, **extra):
    version = request.form.get("version", type=int)
    try:
        action(order_id, actor_id=current_user.id, expected_version=version, **extra)
    except OrderError as error:
        if error.code == "NOT_FOUND":
            abort(404)
        if error.code == "FORBIDDEN":
            abort(403)
        flash(error.message, "error")
    except SQLAlchemyError:
        flash("Chưa lưu được thao tác. Vui lòng thử lại.", "error")
    else:
        flash(message, "success")
    return redirect(url_for("staff.order_detail", order_id=order_id), code=303)


@staff_bp.post("/orders/<int:order_id>/confirm/")
@login_required
@role_required(C.ROLE_STAFF)
def confirm(order_id):
    return _apply(order_id, confirm_order, "Đã xác nhận hóa đơn.")


@staff_bp.post("/orders/<int:order_id>/fulfill/")
@login_required
@role_required(C.ROLE_STAFF)
def fulfill(order_id):
    return _apply(order_id, fulfill_order, "Đã ghi nhận phục vụ hoặc giao hàng.")


@staff_bp.post("/orders/<int:order_id>/pay/")
@login_required
@role_required(C.ROLE_CASHIER)
def pay(order_id):
    return _apply(order_id, mark_order_paid, "Hóa đơn đã được ghi nhận thanh toán.")


@staff_bp.post("/orders/<int:order_id>/edit/")
@login_required
@role_required(C.ROLE_STAFF)
def edit(order_id):
    try:
        items = _edit_items(request.form)
    except OrderError as error:
        flash(error.message, "error")
        return redirect(url_for("staff.order_detail", order_id=order_id), code=303)
    return _apply(order_id, edit_order_items, "Đã cập nhật món trong đơn.", items=items)


@staff_bp.post("/orders/<int:order_id>/unpaid-reason/")
@login_required
@role_required(C.ROLE_STAFF)
def unpaid_reason(order_id):
    return _apply(order_id, set_unpaid_reason, "Đã lưu lý do chưa trả.",
                  reason=request.form.get("reason", ""))


@staff_bp.post("/orders/<int:order_id>/cancel/")
@login_required
@role_required(C.ROLE_STAFF)
def cancel(order_id):
    return _apply(order_id, cancel_order, "Đã hủy đơn.", reason=request.form.get("reason", ""))