"""
Báo cáo doanh thu (Huy, tuần 2). Chỉ đọc, không sửa dữ liệu đơn.

Quy ước đã thống nhất với Thái (xem cafe_app/md/tuan2.md):
- Đơn đã trả: payment_status = 'PAID' và status != 'CANCELLED'.
- Ngày tính doanh thu = ngày THANH TOÁN (paid_at, lưu UTC) đổi sang giờ Việt Nam (UTC+7).
- Tiền món = subtotal, phí = fee_amount, tổng thu = total (số đã lưu trên hóa đơn),
  nên đổi giá menu sau đó không làm đổi doanh thu đã ghi.
- Đơn chưa trả: payment_status = 'UNPAID', status != 'CANCELLED', đếm theo ngày tạo đơn.
- Đơn hủy: status = 'CANCELLED', đếm theo ngày hủy (cancelled_at; thiếu thì dùng created_at).
"""
import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import func, select

from .. import constants as C
from ..extensions import db
from ..models import Order, OrderItem
from .inventory import VN_OFFSET, vn_today

PERIOD_DAY = "day"
PERIOD_MONTH = "month"


class ReportError(ValueError):
    def __init__(self, message):
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class Period:
    kind: str
    start: date          # ngày đầu (giờ VN)
    end: date            # ngày sau ngày cuối (không tính)

    @property
    def start_utc(self):
        return datetime.combine(self.start, datetime.min.time()) - VN_OFFSET

    @property
    def end_utc(self):
        return datetime.combine(self.end, datetime.min.time()) - VN_OFFSET

    @property
    def label(self):
        if self.kind == PERIOD_DAY:
            return f"ngày {self.start:%d/%m/%Y}"
        return f"tháng {self.start:%m/%Y}"

    @property
    def month(self):
        return month_period(self.start.year, self.start.month)


def day_period(day):
    return Period(PERIOD_DAY, day, day + timedelta(days=1))


def month_period(year, month):
    last = calendar.monthrange(year, month)[1]
    start = date(year, month, 1)
    return Period(PERIOD_MONTH, start, start + timedelta(days=last))


def parse_period(kind, value, *, today=None):
    """Ngày tương lai về hôm nay, chế độ tháng luôn dùng tháng hiện tại (giờ VN)."""
    today = today or vn_today()
    value = (value or "").strip()
    try:
        if kind == PERIOD_MONTH:
            if value:
                datetime.strptime(value, "%Y-%m")
            return month_period(today.year, today.month)
        if kind in (PERIOD_DAY, None, ""):
            selected = datetime.strptime(value, "%Y-%m-%d").date() if value else today
            if selected > date.min:
                return day_period(min(selected, today))
    except (ValueError, OverflowError):
        pass
    raise ReportError("Ngày/tháng báo cáo không hợp lệ.")


def _paid_filter(period):
    return (
        Order.payment_status == C.PAYMENT_PAID,
        Order.status != C.STATUS_CANCELLED,
        Order.paid_at >= period.start_utc,
        Order.paid_at < period.end_utc,
    )


def revenue_summary(period):
    row = db.session.execute(
        select(
            func.count(Order.id),
            func.coalesce(func.sum(Order.subtotal), 0),
            func.coalesce(func.sum(Order.fee_amount), 0),
            func.coalesce(func.sum(Order.total), 0),
        ).where(*_paid_filter(period))
    ).one()
    unpaid = db.session.scalar(
        select(func.count(Order.id)).where(
            Order.payment_status == C.PAYMENT_UNPAID,
            Order.status != C.STATUS_CANCELLED,
            Order.created_at >= period.start_utc, Order.created_at < period.end_utc,
        )
    )
    cancelled_time = func.coalesce(Order.cancelled_at, Order.created_at)
    cancelled = db.session.scalar(
        select(func.count(Order.id)).where(
            Order.status == C.STATUS_CANCELLED,
            cancelled_time >= period.start_utc, cancelled_time < period.end_utc,
        )
    )
    return {
        "paid_count": int(row[0]),
        "items_vnd": int(row[1]),
        "fee_vnd": int(row[2]),
        "total_vnd": int(row[3]),
        "unpaid_count": int(unpaid or 0),
        "cancelled_count": int(cancelled or 0),
    }


def daily_breakdown(period):
    """Doanh thu từng ngày (giờ VN) trong kỳ; ngày không có đơn vẫn hiện số 0."""
    days = {}
    current = period.start
    while current < period.end:
        days[current] = {"date": current, "paid_count": 0, "items_vnd": 0, "fee_vnd": 0, "total_vnd": 0}
        current += timedelta(days=1)
    rows = db.session.execute(
        select(Order.paid_at, Order.subtotal, Order.fee_amount, Order.total).where(*_paid_filter(period))
    )
    for paid_at, subtotal, fee, total in rows:
        bucket = days[(paid_at + VN_OFFSET).date()]
        bucket["paid_count"] += 1
        bucket["items_vnd"] += int(subtotal)
        bucket["fee_vnd"] += int(fee)
        bucket["total_vnd"] += int(total)
    return list(days.values())


def item_share(period):
    """
    Tỷ lệ món bán theo SỐ LƯỢNG từ đơn đã trả trong kỳ.
    Gom theo menu_item_id; tên lấy từ item_name đã lưu trên dòng đơn.
    """
    rows = db.session.execute(
        select(
            OrderItem.menu_item_id,
            func.max(OrderItem.item_name),
            func.sum(OrderItem.quantity),
            func.sum(OrderItem.line_total),
        )
        .join(Order, Order.id == OrderItem.order_id)
        .where(*_paid_filter(period))
        .group_by(OrderItem.menu_item_id)
    ).all()
    total_qty = sum(int(r[2]) for r in rows)
    items = []
    for menu_item_id, name, qty, revenue in rows:
        qty = int(qty)
        percent = (Decimal(qty) * 100 / total_qty).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
        items.append({
            "menu_item_id": menu_item_id, "name": name, "quantity": qty,
            "revenue_vnd": int(revenue), "percent": float(percent),
        })
    items.sort(key=lambda x: (-x["quantity"], x["name"]))
    return {"total_quantity": total_qty, "items": items}
