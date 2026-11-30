"""Màn hình nội bộ xem đơn và ghi nhận tiến độ hoặc tiền đã thu."""
from datetime import timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from . import constants as C
from .extensions import db
from .models import Order
from .permissions import role_required
from .services.orders import OrderError, confirm_order, fulfill_order, mark_order_paid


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
    return render_template(
        "staff/order_detail.html", order=order, status=STATUS[order.status],
        at_table=at_table, unpaid=unpaid,
        can_confirm=can_serve and unpaid and order.status == C.STATUS_NEW,
        can_fulfill=can_serve and order.status == C.STATUS_CONFIRMED,
        can_pay=can_pay and unpaid and ready_to_pay,
    )


def _apply(order_id, action, message):
    version = request.form.get("version", type=int)
    try:
        action(order_id, actor_id=current_user.id, expected_version=version)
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
