"""
View kho (Huy, tuần 2): nguyên liệu, phiếu nhập nhiều dòng, lượng dùng trong ngày.
Nghiệp vụ nằm trong services/inventory.py; view chỉ đọc form, gọi service và hiển thị.
"""
from decimal import Decimal

from flask import flash, redirect, request, url_for
from flask_admin import BaseView, expose
from flask_login import current_user
from markupsafe import Markup, escape
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import selectinload
from wtforms import BooleanField, DecimalField, validators

from ..extensions import db
from ..models import DailyUsage, Ingredient, MenuIngredientUsage, StockReceipt, StockReceiptLine
from ..services import inventory as inv
from .views import AdminAccessMixin, AdminModelView, _vnd, _yes_no


def _stock_badge(qty, unit=""):
    text = f"{inv.format_qty(qty)} {escape(unit)}".strip()
    if inv.is_low_stock(qty):
        return Markup(f'<span class="stock-low">{text}</span> '
                      f'<span class="badge badge-warning">Sắp hết</span>')
    return Markup(text)


class QtyField(DecimalField):
    """Số lượng tối đa 3 chữ số lẻ, nhận '4,999' hoặc '4.999'."""

    def process_formdata(self, valuelist):
        if not valuelist:
            return
        raw = (valuelist[0] or "").strip()
        if not raw:
            self.data = None
            return
        try:
            self.data = inv.parse_qty(raw, "Tồn đầu kỳ", allow_zero=True)
        except inv.InventoryError as error:
            self.data = None
            raise ValueError(error.message) from None


# ---------------------------------------------------------------------------
# Nguyên liệu
# ---------------------------------------------------------------------------

class IngredientView(AdminModelView):
    """
    Danh mục nguyên liệu. Tồn chỉ nhập lúc tạo (tồn đầu kỳ); sau đó tồn chỉ đổi
    qua phiếu nhập và lượng dùng trong ngày để còn dấu vết.
    """

    unique_message = "Tên nguyên liệu đã tồn tại."
    column_list = ["name", "unit", "stock_qty", "is_active"]
    column_labels = {"name": "Nguyên liệu", "unit": "Đơn vị", "stock_qty": "Tồn hiện tại",
                     "is_active": "Đang dùng"}
    column_searchable_list = ["name"]
    column_filters = ["is_active"]
    column_sortable_list = ["name", "stock_qty", "is_active"]
    column_default_sort = "name"
    column_formatters = {
        "stock_qty": lambda v, c, m, p: _stock_badge(m.stock_qty, m.unit),
        "is_active": lambda v, c, m, p: _yes_no(m.is_active),
    }
    column_description = {
        "stock_qty": f"Cảnh báo khi tồn dưới {inv.format_qty(inv.LOW_STOCK_THRESHOLD)} đơn vị.",
    }

    form_columns = ["name", "unit", "stock_qty", "is_active"]
    form_overrides = {"stock_qty": QtyField, "is_active": BooleanField}
    form_args = {
        "name": {
            "label": "Tên nguyên liệu",
            "filters": [lambda s: s.strip() if isinstance(s, str) else s],
            "validators": [validators.InputRequired(message="Vui lòng nhập tên nguyên liệu."),
                           validators.Length(max=100, message="Tên tối đa 100 ký tự.")],
        },
        "unit": {
            "label": "Đơn vị (vd: kg, lít, hộp)",
            "filters": [lambda s: s.strip() if isinstance(s, str) else s],
            "validators": [validators.InputRequired(message="Vui lòng nhập đơn vị."),
                           validators.Length(max=20, message="Đơn vị tối đa 20 ký tự.")],
        },
        "stock_qty": {
            "label": "Tồn đầu kỳ",
            "default": Decimal(0),
            "places": 3,
            "validators": [validators.Optional()],
        },
        "is_active": {"label": "Đang dùng", "default": True},
    }

    def edit_form(self, obj=None):
        form = super().edit_form(obj)
        del form.stock_qty          # sửa tồn phải qua phiếu nhập / lượng dùng
        return form

    def on_model_change(self, form, model, is_created):
        if not model.name or not model.unit:
            raise validators.ValidationError("Vui lòng nhập tên và đơn vị.")
        if is_created and model.stock_qty is None:
            model.stock_qty = Decimal(0)

    def on_model_delete(self, model):
        used = (
            db.session.scalar(select(StockReceiptLine.id).where(StockReceiptLine.ingredient_id == model.id).limit(1))
            or db.session.scalar(select(DailyUsage.id).where(DailyUsage.ingredient_id == model.id).limit(1))
            or db.session.scalar(select(MenuIngredientUsage.id)
                                 .where(MenuIngredientUsage.ingredient_id == model.id).limit(1))
        )
        if used:
            raise validators.ValidationError(
                f"Nguyên liệu '{model.name}' đã có phiếu nhập hoặc lượng dùng nên không thể xóa. "
                "Hãy sửa và bỏ chọn 'Đang dùng'."
            )


# ---------------------------------------------------------------------------
# Phiếu nhập kho
# ---------------------------------------------------------------------------

def _int_or_none(raw):
    raw = (raw or "").strip()
    return int(raw) if raw.isdigit() and len(raw) <= 10 else None


class StockReceiptView(AdminAccessMixin, BaseView):
    """Danh sách, tạo và xem phiếu nhập. Phiếu đã lưu không sửa/xóa để giữ khớp tồn."""

    def _ingredients(self):
        return list(db.session.scalars(
            select(Ingredient).where(Ingredient.is_active.is_(True)).order_by(Ingredient.name)
        ))

    @expose("/")
    def index(self):
        receipts = db.session.scalars(
            select(StockReceipt).options(selectinload(StockReceipt.lines), selectinload(StockReceipt.created_by))
            .order_by(StockReceipt.id.desc()).limit(50)
        ).all()
        return self.render("admin/stock_receipt_list.html", receipts=receipts)

    @expose("/new/", methods=("GET", "POST"))
    def create(self):
        ingredients = self._ingredients()
        if request.method == "GET":
            return self.render("admin/stock_receipt_form.html", ingredients=ingredients,
                               submission_key=inv.new_submission_key(),
                               values={"received_date": inv.vn_today().isoformat()},
                               rows=[{}] * 3, max_lines=inv.MAX_RECEIPT_LINES,
                               format_qty=inv.format_qty)

        form = request.form
        rows = [
            {"ingredient_id": ing, "quantity": qty, "unit_cost": cost}
            for ing, qty, cost in zip(form.getlist("ingredient_id"), form.getlist("quantity"),
                                      form.getlist("unit_cost"))
        ]
        lines = []
        for row in rows:
            if not any((row[k] or "").strip() for k in row):
                continue          # bỏ qua dòng trống
            lines.append({"ingredient_id": _int_or_none(row["ingredient_id"]),
                          "quantity": row["quantity"], "unit_cost": row["unit_cost"]})
        try:
            receipt, created = inv.create_stock_receipt(
                submission_key=form.get("submission_key", ""), actor_id=current_user.id,
                lines=lines, supplier=form.get("supplier", ""), note=form.get("note", ""),
                received_date=form.get("received_date") or None,
            )
        except inv.InventoryError as error:
            flash(error.message, "error")
        except SQLAlchemyError:
            flash("Chưa lưu được phiếu nhập. Vui lòng thử lại.", "error")
        else:
            if created:
                flash(f"Đã lưu phiếu {receipt.code} và cộng tồn {len(receipt.lines)} nguyên liệu.", "success")
            else:
                flash(f"Phiếu {receipt.code} đã được ghi nhận trước đó, không cộng tồn lần nữa.", "warning")
            return redirect(url_for(".detail", receipt_id=receipt.id))

        return self.render("admin/stock_receipt_form.html", ingredients=ingredients,
                           submission_key=form.get("submission_key", ""), values=form,
                           rows=rows or [{}], max_lines=inv.MAX_RECEIPT_LINES,
                           format_qty=inv.format_qty)

    @expose("/<int:receipt_id>/")
    def detail(self, receipt_id):
        receipt = db.session.get(StockReceipt, receipt_id)
        if receipt is None:
            flash("Không tìm thấy phiếu nhập.", "error")
            return redirect(url_for(".index"))
        total = sum(int(line.unit_cost) * Decimal(line.quantity) for line in receipt.lines)
        return self.render("admin/stock_receipt_detail.html", receipt=receipt,
                           total_cost=int(total), format_qty=inv.format_qty, vnd=_vnd,
                           stock_badge=_stock_badge)


# ---------------------------------------------------------------------------
# Lượng dùng trong ngày
# ---------------------------------------------------------------------------

class DailyUsageView(AdminAccessMixin, BaseView):
    """Ghi tổng lượng dùng mỗi nguyên liệu trong ngày; sửa số tính theo chênh lệch."""

    @expose("/")
    def index(self):
        raw = request.args.get("date", "")
        try:
            usage_date = inv.parse_date(raw) if raw else inv.vn_today()
        except inv.InventoryError:
            flash("Ngày không hợp lệ, đang hiển thị hôm nay.", "warning")
            usage_date = inv.vn_today()
        used = inv.usage_map(usage_date)
        ingredients = db.session.scalars(
            select(Ingredient).where((Ingredient.is_active.is_(True)) | (Ingredient.id.in_(list(used) or [0])))
            .order_by(Ingredient.name)
        ).all()
        return self.render("admin/daily_usage.html", usage_date=usage_date, today=inv.vn_today(),
                           ingredients=ingredients, used=used, format_qty=inv.format_qty,
                           stock_badge=_stock_badge,
                           threshold=inv.format_qty(inv.LOW_STOCK_THRESHOLD))

    @expose("/save/", methods=("POST",))
    def save(self):
        form = request.form
        date_raw = form.get("usage_date", "")
        try:
            usage, delta = inv.record_daily_usage(
                ingredient_id=_int_or_none(form.get("ingredient_id")), usage_date=date_raw,
                used_quantity=form.get("used_quantity", ""), actor_id=current_user.id,
            )
        except inv.InventoryError as error:
            flash(error.message, "error")
        except SQLAlchemyError:
            flash("Chưa lưu được lượng dùng. Vui lòng thử lại.", "error")
        else:
            ing = db.session.get(Ingredient, _int_or_none(form.get("ingredient_id")))
            if delta == 0:
                flash(f"'{ing.name}': lượng dùng không đổi, tồn giữ nguyên "
                      f"{inv.format_qty(ing.stock_qty)} {ing.unit}.", "info")
            else:
                change = f"trừ thêm {inv.format_qty(delta)}" if delta > 0 \
                    else f"cộng lại {inv.format_qty(-delta)}"
                flash(f"Đã lưu '{ing.name}': {change} {ing.unit}, tồn còn "
                      f"{inv.format_qty(ing.stock_qty)} {ing.unit}.", "success")
            if inv.is_low_stock(ing.stock_qty):
                flash(f"Cảnh báo: '{ing.name}' chỉ còn {inv.format_qty(ing.stock_qty)} {ing.unit} "
                      f"(dưới {inv.format_qty(inv.LOW_STOCK_THRESHOLD)}).", "warning")
        return redirect(url_for(".index", date=date_raw if len(date_raw) == 10 else None))
