"""
Nghiệp vụ kho (Huy, tuần 2): phiếu nhập nhiều dòng và lượng dùng trong ngày.

Quy tắc:
- Lưu phiếu nhập và cộng tồn trong CÙNG một transaction.
- Gửi lại cùng `submission_key` chỉ ghi nhận một phiếu (trả lại phiếu đã có).
- Lượng dùng trong ngày: mỗi (ngày, nguyên liệu) một dòng. Sửa số đã ghi thì
  tồn thay đổi theo phần CHÊNH LỆCH, không trừ lại toàn bộ.
- Không cho tồn âm. Tồn dưới 5 đơn vị (LOW_STOCK_THRESHOLD) thì cảnh báo.
"""
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from secrets import token_hex

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from .. import constants as C
from ..extensions import db
from ..models import DailyUsage, Ingredient, StockReceipt, StockReceiptLine, User, utcnow

LOW_STOCK_THRESHOLD = Decimal("5")
MAX_RECEIPT_LINES = 30
QTY_STEP = Decimal(1).scaleb(-C.QTY_SCALE)              # 0.001
MAX_QTY = Decimal(10) ** (C.QTY_PRECISION - C.QTY_SCALE) - QTY_STEP
VN_OFFSET = timedelta(hours=7)
SUBMISSION_KEY_RE = re.compile(r"[A-Za-z0-9_-]{24,64}")


class InventoryError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------------------
# Tiện ích
# ---------------------------------------------------------------------------

def vn_today():
    """Ngày hiện tại theo giờ Việt Nam (UTC+7, không có giờ mùa hè)."""
    return (datetime.now(timezone.utc) + VN_OFFSET).date()


def new_submission_key():
    return token_hex(16)


def is_low_stock(quantity):
    return Decimal(quantity) < LOW_STOCK_THRESHOLD


def format_qty(value):
    """20.000 -> '20'; 4.999 -> '4,999' (dấu phẩy thập phân kiểu Việt)."""
    if value is None:
        return "—"
    text = f"{Decimal(value).quantize(QTY_STEP).normalize():f}"
    return text.replace(".", ",")


def parse_qty(raw, label="Số lượng", *, allow_zero=False):
    """Chuỗi người dùng nhập -> Decimal tối đa 3 chữ số lẻ. Nhận '4,999' hoặc '4.999'."""
    if isinstance(raw, Decimal):
        value = raw
    else:
        text = str(raw if raw is not None else "").strip().replace(",", ".")
        if not text:
            raise InventoryError("BAD_QTY", f"Vui lòng nhập {label.lower()}.")
        if not re.fullmatch(r"[0-9]+(\.[0-9]+)?", text):
            raise InventoryError("BAD_QTY", f"{label} phải là số không âm (vd: 5 hoặc 4,999).")
        value = Decimal(text)
    try:
        if not value.is_finite():
            raise InvalidOperation
        if value != value.quantize(QTY_STEP):
            raise InventoryError("BAD_QTY", f"{label} chỉ được tối đa 3 chữ số sau dấu phẩy.")
    except InvalidOperation:
        raise InventoryError("BAD_QTY", f"{label} không hợp lệ.") from None
    if value < 0 or (value == 0 and not allow_zero):
        raise InventoryError("BAD_QTY", f"{label} phải lớn hơn 0." if not allow_zero
                             else f"{label} không được âm.")
    if value > MAX_QTY:
        raise InventoryError("BAD_QTY", f"{label} quá lớn.")
    return value.quantize(QTY_STEP)


def parse_vnd(raw, label="Đơn giá"):
    text = str(raw if raw is not None else "").strip().replace("₫", "").strip()
    if not text:
        return 0
    if re.fullmatch(r"[0-9]+", text):
        digits = text
    elif re.fullmatch(r"[0-9]{1,3}([., ])[0-9]{3}(?:\1[0-9]{3})*", text):
        digits = re.sub(r"[., ]", "", text)
    else:
        raise InventoryError("BAD_MONEY", f"{label} phải là số nguyên VND (vd: 150000 hoặc 150.000).")
    value = int(digits)
    if value > C.MAX_AMOUNT_VND:
        raise InventoryError("BAD_MONEY", f"{label} vượt giới hạn.")
    return value


def parse_date(raw, label="Ngày"):
    if isinstance(raw, date):
        return raw
    try:
        return datetime.strptime(str(raw or "").strip(), "%Y-%m-%d").date()
    except ValueError:
        raise InventoryError("BAD_DATE", f"{label} không hợp lệ.") from None


def _check_actor(actor_id):
    actor = db.session.get(User, actor_id) if type(actor_id) is int else None
    if actor is None or not actor.is_active or actor.role != C.ROLE_ADMIN:
        raise InventoryError("FORBIDDEN", "Tài khoản không có quyền thao tác kho.")
    return actor


def _locked_ingredient(ingredient_id):
    if type(ingredient_id) is not int or ingredient_id <= 0:
        raise InventoryError("BAD_INGREDIENT", "Nguyên liệu không hợp lệ.")
    ing = db.session.execute(
        select(Ingredient).where(Ingredient.id == ingredient_id).with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if ing is None:
        raise InventoryError("BAD_INGREDIENT", "Không tìm thấy nguyên liệu.")
    return ing


# ---------------------------------------------------------------------------
# Phiếu nhập kho
# ---------------------------------------------------------------------------

def _receipt_by_key(key):
    return db.session.scalar(select(StockReceipt).where(StockReceipt.submission_key == key))


def create_stock_receipt(*, submission_key, actor_id, lines, supplier="", note="",
                         received_date=None):
    """
    Tạo phiếu nhập nhiều dòng và cộng tồn trong một lần commit.

    lines: [{"ingredient_id": int, "quantity": "5" | Decimal, "unit_cost": "150000"}]
    Trả về (receipt, created). created=False nghĩa là key này đã ghi phiếu trước đó.
    """
    if not isinstance(submission_key, str) or not SUBMISSION_KEY_RE.fullmatch(submission_key):
        raise InventoryError("BAD_SUBMISSION_KEY", "Phiên gửi phiếu không hợp lệ. Hãy tải lại trang.")

    existing = _receipt_by_key(submission_key)
    if existing is not None:
        return existing, False

    supplier = (supplier or "").strip()
    note = (note or "").strip()
    if len(supplier) > 100:
        raise InventoryError("BAD_INPUT", "Nhà cung cấp tối đa 100 ký tự.")
    if len(note) > 255:
        raise InventoryError("BAD_INPUT", "Ghi chú tối đa 255 ký tự.")
    received_date = parse_date(received_date, "Ngày nhập") if received_date else vn_today()
    if received_date > vn_today():
        raise InventoryError("BAD_DATE", "Ngày nhập không được sau hôm nay.")

    if not isinstance(lines, (list, tuple)) or not lines:
        raise InventoryError("EMPTY_RECEIPT", "Phiếu nhập cần ít nhất một dòng nguyên liệu.")
    if len(lines) > MAX_RECEIPT_LINES:
        raise InventoryError("TOO_MANY_LINES", f"Một phiếu tối đa {MAX_RECEIPT_LINES} dòng.")

    parsed = {}
    for index, line in enumerate(lines, start=1):
        ing_id = line.get("ingredient_id")
        if type(ing_id) is not int or ing_id <= 0:
            raise InventoryError("BAD_INGREDIENT", f"Dòng {index}: chưa chọn nguyên liệu.")
        if ing_id in parsed:
            raise InventoryError("DUPLICATE_INGREDIENT",
                                 f"Dòng {index}: nguyên liệu bị trùng. Hãy gộp vào một dòng.")
        try:
            qty = parse_qty(line.get("quantity"), "Số lượng nhập")
            cost = parse_vnd(line.get("unit_cost"), "Đơn giá nhập")
        except InventoryError as error:
            raise InventoryError(error.code, f"Dòng {index}: {error.message}") from None
        parsed[ing_id] = (qty, cost)

    try:
        actor = _check_actor(actor_id)
        receipt = StockReceipt(
            code=f"NK-{received_date:%Y%m%d}-{token_hex(3).upper()}",
            supplier=supplier, note=note, received_date=received_date,
            received_at=utcnow(), submission_key=submission_key, created_by_id=actor.id,
        )
        # Khóa nguyên liệu theo thứ tự id để tránh deadlock khi hai phiếu nhập cùng lúc.
        for ing_id in sorted(parsed):
            qty, cost = parsed[ing_id]
            ing = _locked_ingredient(ing_id)
            if not ing.is_active:
                raise InventoryError("INACTIVE_INGREDIENT",
                                     f"Nguyên liệu '{ing.name}' đang ngừng dùng.")
            new_stock = Decimal(ing.stock_qty) + qty
            if new_stock > MAX_QTY:
                raise InventoryError("BAD_QTY", f"Tồn của '{ing.name}' vượt giới hạn lưu trữ.")
            ing.stock_qty = new_stock
            receipt.lines.append(StockReceiptLine(
                ingredient_id=ing.id, quantity=qty, unit=ing.unit, unit_cost=cost,
            ))
        db.session.add(receipt)
        db.session.commit()
        return receipt, True
    except IntegrityError:
        # Hai lần gửi cùng key chạy song song: lần thua rollback rồi trả phiếu đã có.
        db.session.rollback()
        existing = _receipt_by_key(submission_key)
        if existing is not None:
            return existing, False
        raise
    except (InventoryError, SQLAlchemyError):
        db.session.rollback()
        raise


# ---------------------------------------------------------------------------
# Lượng dùng trong ngày
# ---------------------------------------------------------------------------

def record_daily_usage(*, ingredient_id, usage_date, used_quantity, actor_id):
    """
    Ghi (hoặc sửa) tổng lượng dùng của một nguyên liệu trong ngày.
    Tồn mới = tồn hiện tại - (số mới - số đã ghi). Trả về (usage, delta).
    """
    usage_date = parse_date(usage_date, "Ngày dùng")
    if usage_date > vn_today():
        raise InventoryError("BAD_DATE", "Không ghi lượng dùng cho ngày trong tương lai.")
    qty = parse_qty(used_quantity, "Lượng dùng", allow_zero=True)

    for attempt in range(2):
        try:
            actor = _check_actor(actor_id)
            ing = _locked_ingredient(ingredient_id)
            usage = db.session.execute(
                select(DailyUsage).where(DailyUsage.ingredient_id == ing.id,
                                         DailyUsage.usage_date == usage_date)
                .with_for_update().execution_options(populate_existing=True)
            ).scalar_one_or_none()
            old = Decimal(usage.used_quantity) if usage else Decimal(0)
            delta = qty - old
            if delta == 0:
                db.session.commit()
                return usage, Decimal(0)
            if usage is None and not ing.is_active:
                raise InventoryError("INACTIVE_INGREDIENT",
                                     f"Nguyên liệu '{ing.name}' đang ngừng dùng.")
            new_stock = Decimal(ing.stock_qty) - delta
            if new_stock < 0:
                raise InventoryError(
                    "NEGATIVE_STOCK",
                    f"Không đủ tồn '{ing.name}': hiện còn {format_qty(ing.stock_qty)} {ing.unit}, "
                    f"cần trừ thêm {format_qty(delta)} {ing.unit}.",
                )
            ing.stock_qty = new_stock
            if usage is None:
                usage = DailyUsage(ingredient_id=ing.id, usage_date=usage_date,
                                   used_quantity=qty, recorded_by_id=actor.id)
                db.session.add(usage)
            else:
                usage.used_quantity = qty
                usage.recorded_by_id = actor.id
            db.session.commit()
            return usage, delta
        except IntegrityError:
            # Hai người cùng tạo dòng (ngày, nguyên liệu): thử lại một lần như thao tác sửa.
            db.session.rollback()
            if attempt == 1:
                raise InventoryError("USAGE_CHANGED",
                                     "Lượng dùng vừa được người khác ghi. Hãy tải lại trang.") from None
        except (InventoryError, SQLAlchemyError):
            db.session.rollback()
            raise


def usage_map(usage_date):
    """{ingredient_id: used_quantity} của một ngày."""
    rows = db.session.scalars(select(DailyUsage).where(DailyUsage.usage_date == usage_date))
    return {row.ingredient_id: row.used_quantity for row in rows}


def low_stock_ingredients():
    return list(db.session.scalars(
        select(Ingredient)
        .where(Ingredient.is_active.is_(True), Ingredient.stock_qty < LOW_STOCK_THRESHOLD)
        .order_by(Ingredient.stock_qty, Ingredient.name)
    ))
