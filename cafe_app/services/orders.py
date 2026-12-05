"""Tính giá trên server và ghi đơn, xác nhận, giao và thu tiền trong giao dịch."""
from collections.abc import Mapping
from decimal import ROUND_HALF_UP, Decimal
from hashlib import sha256
import json
import re
from secrets import token_hex

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm.attributes import flag_modified
from sqlalchemy.orm.exc import StaleDataError

from .. import constants as C
from ..extensions import db
from ..models import DiningTable, Fee, MenuItem, Order, OrderItem, User, utcnow


class OrderError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def get_menu_items():
    rows = db.session.scalars(
        select(MenuItem).where(MenuItem.is_active.is_(True))
        .order_by(MenuItem.sort_order, MenuItem.name)
    )
    return [
        {"id": m.id, "name": m.name, "category": m.category, "unit": m.unit,
         "price_vnd": int(m.price), "price": int(m.price), "image_filename": m.image_filename}
        for m in rows
    ]


def get_active_tables():
    rows = db.session.scalars(
        select(DiningTable).where(DiningTable.is_active.is_(True)).order_by(DiningTable.code)
    )
    return [{"id": t.id, "code": t.code, "name": t.name} for t in rows]


def _valid_id(value):
    return type(value) is int and 0 < value <= 2_147_483_647


def _cart_quantities(items):
    if not isinstance(items, (list, tuple)) or not items:
        raise OrderError("EMPTY_CART", "Giỏ hàng trống.")
    if len(items) > C.MAX_CART_ITEMS:
        raise OrderError("TOO_MANY_ITEMS", f"Tối đa {C.MAX_CART_ITEMS} loại món mỗi đơn.")
    quantities = {}
    for item in items:
        if not isinstance(item, Mapping):
            raise OrderError("BAD_ITEM", "Dòng món không hợp lệ.")
        item_id = item.get("menu_item_id")
        quantity = item.get("quantity")
        if not _valid_id(item_id):
            raise OrderError("BAD_ITEM", "Mã món không hợp lệ.")
        if type(quantity) is not int or not C.MIN_QTY <= quantity <= C.MAX_QTY:
            raise OrderError("BAD_QUANTITY", f"Số lượng phải từ {C.MIN_QTY} đến {C.MAX_QTY}.")
        if item_id in quantities:
            raise OrderError("DUPLICATE_ITEM", "Món bị trùng trong giỏ.")
        quantities[item_id] = quantity
    return quantities


def _service_rate():
    fee = db.session.scalar(select(Fee).where(Fee.code == C.SERVICE_FEE_CODE))
    if fee is None:
        return Decimal(C.DEFAULT_SERVICE_RATE)
    if not fee.is_active:
        return Decimal(0)
    rate = Decimal(fee.value)
    if fee.kind != C.FEE_PERCENT or not rate.is_finite() or not 0 <= rate <= 100:
        raise OrderError("INVALID_FEE", "Phí phục vụ cần được quản lý kiểm tra lại.")
    return rate


def _quote(quantities):
    menu = {m.id: m for m in db.session.scalars(
        select(MenuItem).where(MenuItem.id.in_(quantities), MenuItem.is_active.is_(True))
    )}
    items = []
    for item_id, quantity in quantities.items():
        item = menu.get(item_id)
        if item is None:
            raise OrderError("ITEM_UNAVAILABLE", "Có món đã ngừng bán. Vui lòng cập nhật giỏ.")
        price = int(item.price)
        items.append({"menu_item_id": item.id, "name": item.name, "unit": item.unit,
                      "quantity": quantity, "unit_price_vnd": price,
                      "line_total_vnd": price * quantity})

    subtotal = sum(item["line_total_vnd"] for item in items)
    rate = _service_rate()
    fee = int((subtotal * rate / 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    total = subtotal + fee
    if total > C.MAX_AMOUNT_VND:
        raise OrderError("TOTAL_TOO_LARGE", "Tổng tiền vượt giới hạn. Hãy giảm số lượng món.")
    return {
        "items": items, "subtotal_vnd": subtotal, "service_fee_rate": rate,
        "service_fee_vnd": fee, "total_vnd": total,
    }


def quote_cart(items):
    return _quote(_cart_quantities(items))


def quote_stamp(quote):
    """Dấu xác nhận của giỏ đã xem, dùng cả khi giá từng món đổi mà tổng vẫn bằng nhau."""
    values = [quote["items"], str(quote["service_fee_rate"].normalize()), quote["total_vnd"]]
    return sha256(json.dumps(values, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def _text(payload, key, label, limit, *, required=False):
    value = payload.get(key, "")
    if not isinstance(value, str):
        raise OrderError("BAD_INPUT", f"{label} không hợp lệ.")
    value = value.strip()
    if len(value) > limit or "\x00" in value or (required and not value):
        raise OrderError("BAD_INPUT", f"Kiểm tra {label.lower()} (tối đa {limit} ký tự).")
    return value


def _order_details(payload):
    if not isinstance(payload, Mapping):
        raise OrderError("BAD_INPUT", "Dữ liệu đơn không hợp lệ.")
    order_type = payload.get("order_type")
    if order_type not in C.ORDER_TYPES:
        raise OrderError("BAD_INPUT", "Chọn tại quán hoặc giao hàng.")
    delivery = order_type == C.ORDER_DELIVERY
    phone = _text(payload, "phone", "Số điện thoại", 30, required=True)
    phone = re.sub(r"[ ()-]", "", phone)
    if not re.fullmatch(r"\+?[0-9]{8,15}", phone):
        raise OrderError("BAD_PHONE", "Số điện thoại cần có từ 8 đến 15 chữ số.")
    name = _text(payload, "customer_name", "Tên khách", 100, required=True) if delivery else ""
    address = _text(payload, "delivery_address", "Địa chỉ giao hàng", 255, required=True) if delivery else None
    table_id = None if delivery else payload.get("table_id")
    if not delivery and not _valid_id(table_id):
        raise OrderError("BAD_TABLE", "Vui lòng chọn bàn.")
    details = {
        "order_type": order_type, "customer_name": name, "customer_phone": phone,
        "delivery_address": address, "table_id": table_id,
        "note": _text(payload, "note", "Ghi chú", 255),
    }
    return details, _cart_quantities(payload.get("items"))


def quote_order(payload):
    """Kiểm thông tin giao nhận trước khi mở hóa đơn xem trước."""
    details, quantities = _order_details(payload)
    if details["table_id"] is not None:
        table = db.session.get(DiningTable, details["table_id"])
        if table is None or not table.is_active:
            raise OrderError("BAD_TABLE", "Bàn không còn khả dụng. Vui lòng chọn bàn khác.")
    return _quote(quantities)


def _existing_order(key, fingerprint):
    order = db.session.scalar(select(Order).where(Order.submission_key == key))
    if order and order.submission_fingerprint != fingerprint:
        raise OrderError("SUBMISSION_CONFLICT", "Yêu cầu này đã dùng cho một giỏ khác.")
    return order


def create_order(payload, *, submission_key):
    """Tạo đơn và chi tiết cùng lần commit. Route phải cấp và kiểm key theo phiên khách."""
    if not isinstance(submission_key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{24,64}", submission_key):
        raise OrderError("BAD_SUBMISSION_KEY", "Phiên gửi đơn không hợp lệ.")
    details, quantities = _order_details(payload)
    fingerprint = sha256(json.dumps(
        [details, sorted(quantities.items())], sort_keys=True, ensure_ascii=False,
    ).encode("utf-8")).hexdigest()
    try:
        existing = _existing_order(submission_key, fingerprint)
        if existing is not None:
            return existing

        if details["table_id"] is not None:
            table = db.session.get(DiningTable, details["table_id"])
            if table is None or not table.is_active:
                raise OrderError("BAD_TABLE", "Bàn này hiện không còn nhận đơn.")

        quote = _quote(quantities)
        expected = payload.get("expected_total_vnd")
        if expected is not None and (type(expected) is not int or expected != quote["total_vnd"]):
            raise OrderError("PRICE_CHANGED", "Giá giỏ đã thay đổi. Vui lòng kiểm tra và xác nhận lại.")
        expected_stamp = payload.get("expected_quote_stamp")
        if expected_stamp is not None and expected_stamp != quote_stamp(quote):
            raise OrderError("PRICE_CHANGED", "Giá giỏ đã thay đổi. Hãy xem lại tổng tiền.")

        order = Order(
            **details, code=f"CF-{token_hex(10).upper()}",
            submission_key=submission_key, submission_fingerprint=fingerprint,
            unpaid_reason=("Chờ thu tiền khi giao hàng" if details["order_type"] == C.ORDER_DELIVERY
                           else "Chờ thanh toán tại quán"),
            subtotal=quote["subtotal_vnd"], service_fee_rate=quote["service_fee_rate"],
            fee_amount=quote["service_fee_vnd"], total=quote["total_vnd"],
        )
        order.items = [
            OrderItem(menu_item_id=line["menu_item_id"], item_name=line["name"], unit=line["unit"],
                      quantity=line["quantity"], unit_price=line["unit_price_vnd"],
                      line_total=line["line_total_vnd"])
            for line in quote["items"]
        ]
        db.session.add(order)
        db.session.commit()
        return order
    except IntegrityError:
        db.session.rollback()
        existing = _existing_order(submission_key, fingerprint)
        if existing is not None:
            return existing
        raise
    except (OrderError, SQLAlchemyError):
        db.session.rollback()
        raise


def _change_order(order_id, *, actor_id, expected_version, action):
    if not _valid_id(order_id) or not _valid_id(actor_id) or not _valid_id(expected_version):
        raise OrderError("BAD_INPUT", "Thông tin thao tác không hợp lệ.")
    allowed_role = C.ROLE_CASHIER if action == "pay" else C.ROLE_STAFF
    try:
        actor = db.session.get(User, actor_id)
        if not actor or not actor.is_active or actor.role not in (allowed_role, C.ROLE_ADMIN):
            raise OrderError("FORBIDDEN", "Tài khoản không có quyền thực hiện thao tác này.")
        order = db.session.execute(
            select(Order).where(Order.id == order_id).with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if order is None:
            raise OrderError("NOT_FOUND", "Không tìm thấy đơn.")
        if action == "pay" and order.payment_status == C.PAYMENT_PAID:
            db.session.commit()
            return order
        if order.version != expected_version:
            raise OrderError("ORDER_CHANGED", "Đơn đã thay đổi. Hãy tải lại trang.")

        now = utcnow()
        if action == "confirm":
            if order.status != C.STATUS_NEW or order.payment_status != C.PAYMENT_UNPAID:
                raise OrderError("BAD_STATUS", "Chỉ xác nhận đơn mới chưa thanh toán.")
            order.status, order.confirmed_at, order.confirmed_by_id = C.STATUS_CONFIRMED, now, actor.id
        elif action == "fulfill":
            if order.status != C.STATUS_CONFIRMED:
                raise OrderError("BAD_STATUS", "Chỉ bàn giao đơn đã xác nhận.")
            order.status, order.fulfilled_at, order.fulfilled_by_id = C.STATUS_FULFILLED, now, actor.id
        else:
            allowed = (C.STATUS_FULFILLED,) if order.order_type == C.ORDER_DELIVERY else (
                C.STATUS_CONFIRMED, C.STATUS_FULFILLED,
            )
            if order.status not in allowed or order.payment_status != C.PAYMENT_UNPAID:
                raise OrderError("BAD_STATUS", "Đơn chưa ở trạng thái được thu tiền.")
            order.payment_status, order.paid_at, order.paid_by_id = C.PAYMENT_PAID, now, actor.id
        db.session.commit()
        return order
    except StaleDataError as error:
        db.session.rollback()
        raise OrderError("ORDER_CHANGED", "Đơn đã thay đổi. Hãy tải lại trang.") from error
    except (OrderError, SQLAlchemyError):
        db.session.rollback()
        raise


def confirm_order(order_id, *, actor_id, expected_version):
    return _change_order(order_id, actor_id=actor_id, expected_version=expected_version, action="confirm")


def fulfill_order(order_id, *, actor_id, expected_version):
    return _change_order(order_id, actor_id=actor_id, expected_version=expected_version, action="fulfill")


def mark_order_paid(order_id, *, actor_id, expected_version):
    return _change_order(order_id, actor_id=actor_id, expected_version=expected_version, action="pay")


def _reason(value, label):
    if not isinstance(value, str):
        raise OrderError("BAD_INPUT", f"{label} không hợp lệ.")
    value = value.strip()
    if not value or len(value) > 255 or "\x00" in value:
        raise OrderError("BAD_REASON", f"Hãy nhập {label.lower()} (tối đa 255 ký tự).")
    return value


def _mutate_order(order_id, *, actor_id, expected_version, mutate):
    if not _valid_id(order_id) or not _valid_id(actor_id) or not _valid_id(expected_version):
        raise OrderError("BAD_INPUT", "Thông tin thao tác không hợp lệ.")
    try:
        actor = db.session.get(User, actor_id)
        if not actor or not actor.is_active or actor.role not in (C.ROLE_STAFF, C.ROLE_ADMIN):
            raise OrderError("FORBIDDEN", "Tài khoản không có quyền thực hiện thao tác này.")
        order = db.session.execute(
            select(Order).where(Order.id == order_id).with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if order is None:
            raise OrderError("NOT_FOUND", "Không tìm thấy đơn.")
        if order.version != expected_version:
            raise OrderError("ORDER_CHANGED", "Đơn đã thay đổi. Hãy tải lại trang.")
        if order.status == C.STATUS_CANCELLED:
            raise OrderError("BAD_STATUS", "Đơn đã hủy, không thể thay đổi.")
        if order.payment_status == C.PAYMENT_PAID:
            raise OrderError("BAD_STATUS", "Đơn đã thanh toán, không thể sửa hoặc hủy.")
        now = utcnow()
        mutate(order, actor, now)
        order.updated_at = now
        flag_modified(order, "updated_at")  # luôn có UPDATE để version tăng
        db.session.commit()
        return order
    except StaleDataError as error:
        db.session.rollback()
        raise OrderError("ORDER_CHANGED", "Đơn đã thay đổi. Hãy tải lại trang.") from error
    except (OrderError, SQLAlchemyError):
        db.session.rollback()
        raise


def edit_order_items(order_id, *, actor_id, expected_version, items):
    quantities = _cart_quantities(items)

    def mutate(order, actor, now):
        lines = {line.menu_item_id: line for line in order.items}
        new_ids = [item_id for item_id in quantities if item_id not in lines]
        menu = {m.id: m for m in db.session.scalars(
            select(MenuItem).where(MenuItem.id.in_(new_ids), MenuItem.is_active.is_(True))
        )} if new_ids else {}
        if len(menu) != len(new_ids):
            raise OrderError("ITEM_UNAVAILABLE", "Có món đã ngừng bán hoặc không tồn tại.")
        for item_id, line in lines.items():
            if item_id not in quantities:
                order.items.remove(line)
        for item_id, quantity in quantities.items():
            line = lines.get(item_id)
            if line is not None:
                line.quantity = quantity
                line.line_total = int(line.unit_price) * quantity
            else:
                item = menu[item_id]
                order.items.append(OrderItem(
                    menu_item_id=item.id, item_name=item.name, unit=item.unit,
                    unit_price=int(item.price), quantity=quantity,
                    line_total=int(item.price) * quantity,
                ))
        subtotal = sum(int(line.unit_price) * line.quantity for line in order.items)
        fee = int((Decimal(subtotal) * Decimal(order.service_fee_rate) / 100)
                  .quantize(Decimal(1), rounding=ROUND_HALF_UP))
        if subtotal + fee > C.MAX_AMOUNT_VND:
            raise OrderError("TOTAL_TOO_LARGE", "Tổng tiền vượt giới hạn. Hãy giảm số lượng món.")
        order.subtotal, order.fee_amount, order.total = subtotal, fee, subtotal + fee

    return _mutate_order(order_id, actor_id=actor_id, expected_version=expected_version, mutate=mutate)


def set_unpaid_reason(order_id, *, actor_id, expected_version, reason):
    reason = _reason(reason, "Lý do chưa trả")

    def mutate(order, actor, now):
        order.unpaid_reason = reason

    return _mutate_order(order_id, actor_id=actor_id, expected_version=expected_version, mutate=mutate)


def cancel_order(order_id, *, actor_id, expected_version, reason):
    reason = _reason(reason, "Lý do hủy")

    def mutate(order, actor, now):
        order.status = C.STATUS_CANCELLED
        order.cancel_reason = reason
        order.cancelled_at = now
        order.cancelled_by_id = actor.id

    return _mutate_order(order_id, actor_id=actor_id, expected_version=expected_version, mutate=mutate)
