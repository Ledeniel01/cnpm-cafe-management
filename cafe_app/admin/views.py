"""
View quản trị: Thực đơn, Bàn, Phí dịch vụ (tuần 1) và lớp phân quyền dùng chung.
Kho ở inventory_views.py, báo cáo ở report_views.py (tuần 2).

- Phân quyền chặn ở is_accessible() (cả khi gõ URL trực tiếp), không chỉ ẩn menu.
- Dùng current_user/role của Thái (auth.py), không có hệ login riêng.
- KHÔNG có view cho Order/OrderItem: sửa đơn/thu tiền đi qua trang của Thái.
"""
import re
from decimal import Decimal, InvalidOperation

from flask import abort, flash, redirect, request, url_for
from flask_admin import AdminIndexView, expose
from flask_admin.contrib.sqla import ModelView
from flask_admin.contrib.sqla.validators import Unique
from flask_login import current_user
from flask_wtf import FlaskForm
from sqlalchemy import select
from wtforms import BooleanField, DecimalField, FileField, IntegerField, SelectField, validators
from wtforms.fields.core import UnboundField

from ..constants import DEFAULT_SERVICE_RATE, FEE_PERCENT, ROLE_ADMIN, SERVICE_FEE_CODE
from ..extensions import db
from ..models import DailyUsage, DiningTable, Fee, Ingredient, MenuItem
from ..services import catalog, reports

# Giới hạn kỹ thuật theo cột Money = Numeric(12, 0) trong models.py
MAX_VND = 999_999_999_999


def _is_admin():
    return current_user.is_authenticated and current_user.role == ROLE_ADMIN


def _deny():
    """Guest -> trang đăng nhập (kèm next); sai role -> 403."""
    if not current_user.is_authenticated:
        flash("Vui lòng đăng nhập bằng tài khoản quản lý.", "warning")
        return redirect(url_for("auth.login", next=request.full_path))
    abort(403)


# ---------------------------------------------------------------------------
# Field nhập liệu thân thiện tiếng Việt
# ---------------------------------------------------------------------------

class VndField(IntegerField):
    """Tiền VND nguyên; chấp nhận '25000', '25.000', '25,000', '25 000'."""

    def process_formdata(self, valuelist):
        if not valuelist:
            return
        raw = (valuelist[0] or "").strip()
        if raw.endswith("₫"):
            raw = raw[:-1].rstrip()
        if not raw:
            self.data = None
            return
        if re.fullmatch(r"[0-9]+", raw):
            digits = raw
        elif re.fullmatch(r"[0-9]{1,3}([., ])[0-9]{3}(?:\1[0-9]{3})*", raw):
            digits = re.sub(r"[., ]", "", raw)
        else:
            self.data = None
            raise ValueError("Giá phải là số nguyên VND (vd: 25000 hoặc 25.000).")
        if len(digits.lstrip("0")) > 12:
            self.data = None
            raise ValueError("Giá không được vượt quá 999.999.999.999 VND.")
        self.data = int(digits.lstrip("0") or "0")


class PercentField(DecimalField):
    """Phần trăm 0–100, chấp nhận dấu phẩy thập phân (vd: 5 hoặc 7,5)."""

    def process_formdata(self, valuelist):
        if not valuelist:
            return
        raw = (valuelist[0] or "").strip().replace("%", "").replace(",", ".")
        if raw == "":
            self.data = None
            return
        try:
            self.data = Decimal(raw)
        except InvalidOperation:
            self.data = None
            raise ValueError("Phí phải là số từ 0 đến 100 (vd: 5 hoặc 7,5).")
        if not self.data.is_finite():
            self.data = None
            raise ValueError("Phí phải là số từ 0 đến 100 (vd: 5 hoặc 7,5).")


def _vnd(value):
    return "—" if value is None else f"{int(value):,} ₫".replace(",", ".")


def _yes_no(value):
    return "Có" if value else "Không"


# ---------------------------------------------------------------------------
# Base view
# ---------------------------------------------------------------------------

class AdminAccessMixin:
    """Dùng chung cho mọi view Admin (ModelView lẫn BaseView): chỉ ROLE_ADMIN."""

    def is_accessible(self):
        return _is_admin()

    def inaccessible_callback(self, name, **kwargs):
        return _deny()


class AdminHomeView(AdminAccessMixin, AdminIndexView):
    """Trang /admin/ — cũng kiểm quyền."""

    @expose("/")
    def index(self):
        from ..services.inventory import LOW_STOCK_THRESHOLD, format_qty, low_stock_ingredients, vn_today

        today = vn_today()
        fee = db.session.scalar(select(Fee).where(Fee.code == SERVICE_FEE_CODE))
        fee_rate = DEFAULT_SERVICE_RATE if fee is None else (fee.value if fee.is_active else 0)
        return self.render(
            "admin/index.html",
            low_stock=low_stock_ingredients(), low_stock_threshold=format_qty(LOW_STOCK_THRESHOLD),
            format_qty=format_qty, vnd=_vnd, today=today,
            menu=db.session.scalars(select(MenuItem).order_by(MenuItem.sort_order, MenuItem.name).limit(5)).all(),
            tables=db.session.scalars(select(DiningTable).order_by(DiningTable.code).limit(5)).all(),
            fee_rate=fee_rate,
            ingredients=db.session.scalars(select(Ingredient).order_by(Ingredient.name).limit(5)).all(),
            daily_usage=db.session.scalars(
                select(DailyUsage).where(DailyUsage.usage_date == today)
                .order_by(DailyUsage.id.desc()).limit(5)
            ).all(),
            revenue=reports.revenue_summary(reports.day_period(today)),
        )


class AdminForm(FlaskForm):
    """
    FlaskForm (có csrf_token khớp CSRFProtect toàn cục) + giữ `_obj` như BaseForm
    của Flask-Admin, để validator Unique không báo trùng chính bản ghi đang sửa.
    """

    def __init__(self, formdata=None, obj=None, prefix="", **kwargs):
        self._obj = obj
        super().__init__(formdata=formdata, obj=obj, prefix=prefix, **kwargs)


class AdminModelView(AdminAccessMixin, ModelView):
    """ModelView gốc: chỉ ROLE_ADMIN, form có CSRF của Flask-WTF."""

    # CSRFProtect toàn cục của Long chặn POST không có token -> dùng FlaskForm
    form_base_class = AdminForm
    # Không có nút xóa hàng loạt (bỏ qua kiểm tra lịch sử)
    action_disallowed_list = ["delete"]
    can_view_details = False
    can_export = False
    page_size = 50
    unique_message = "Giá trị này đã tồn tại."

    def scaffold_form(self):
        """Việt hóa thông báo trùng lặp do Flask-Admin tự sinh."""
        form_class = super().scaffold_form()
        for attr in dir(form_class):
            field = getattr(form_class, attr, None)
            if isinstance(field, UnboundField):
                for v in field.kwargs.get("validators") or []:
                    if isinstance(v, Unique):
                        v.message = self.unique_message
        return form_class


# ---------------------------------------------------------------------------
# Thực đơn
# ---------------------------------------------------------------------------

class MenuItemView(AdminModelView):
    """
    CRUD món. Món đã có trong đơn (hoặc có công thức kho) không được xóa;
    dùng "Đang bán" = Không để ngừng bán. Đổi giá chỉ ảnh hưởng đơn mới vì
    OrderItem lưu item_name/unit_price snapshot.
    """

    unique_message = "Tên món đã tồn tại."

    column_list = ["name", "category", "unit", "price", "is_active", "sort_order"]
    column_labels = {
        "name": "Tên món",
        "category": "Nhóm",
        "unit": "Đơn vị",
        "price": "Giá (VND)",
        "is_active": "Đang bán",
        "sort_order": "Thứ tự",
    }
    column_searchable_list = ["name", "category"]
    column_filters = ["is_active", "category"]
    column_sortable_list = ["name", "category", "price", "sort_order", "is_active"]
    column_default_sort = [("sort_order", False), ("name", False)]
    column_formatters = {
        "price": lambda v, c, m, p: _vnd(m.price),
        "is_active": lambda v, c, m, p: _yes_no(m.is_active),
    }

    form_columns = ["name", "category", "unit", "price", "photo_upload", "is_active", "sort_order"]
    form_overrides = {"price": VndField, "is_active": BooleanField, "category": SelectField}
    form_extra_fields = {
        "photo_upload": FileField("Ảnh món (JPG, PNG hoặc WebP)",
                                  render_kw={"accept": "image/jpeg,image/png,image/webp"}),
    }
    form_args = {
        "name": {
            "label": "Tên món",
            "filters": [lambda s: s.strip() if isinstance(s, str) else s],
            "validators": [
                validators.InputRequired(message="Vui lòng nhập tên món."),
                validators.Length(max=100, message="Tên món tối đa 100 ký tự."),
            ],
        },
        "category": {
            "label": "Loại món",
            "validators": [validators.InputRequired(message="Vui lòng chọn loại món.")],
        },
        "unit": {
            "label": "Đơn vị (vd: ly, phần, chai)",
            "default": "ly",
            "filters": [lambda s: s.strip() if isinstance(s, str) else s],
            "validators": [
                validators.InputRequired(message="Vui lòng nhập đơn vị."),
                validators.Length(max=20, message="Đơn vị tối đa 20 ký tự."),
            ],
        },
        "price": {
            "label": "Giá (VND, số nguyên)",
            "validators": [
                validators.InputRequired(message="Vui lòng nhập giá."),
                validators.NumberRange(min=0, max=MAX_VND,
                                       message="Giá phải từ 0 đến 999.999.999.999 VND."),
            ],
        },
        "is_active": {"label": "Đang bán", "default": True},
        "sort_order": {
            "label": "Thứ tự hiển thị (số nhỏ lên trước)",
            "default": 0,
            "validators": [
                validators.Optional(),
                validators.NumberRange(min=0, max=100000,
                                       message="Thứ tự phải từ 0 đến 100000."),
            ],
        },
    }

    def _set_categories(self, form):
        form.category.choices = [("", "Chọn loại món")] + [
            (category.name, category.name) for category in catalog.menu_categories()
        ]
        return form

    def create_form(self, obj=None):
        return self._set_categories(super().create_form(obj))

    def edit_form(self, obj=None):
        return self._set_categories(super().edit_form(obj))

    def create_model(self, form):
        try:
            return super().create_model(form)
        finally:
            catalog.discard_image(getattr(form, "uncommitted_photo", None))

    def update_model(self, form, model):
        try:
            return super().update_model(form, model)
        finally:
            catalog.discard_image(getattr(form, "uncommitted_photo", None))

    def on_model_change(self, form, model, is_created):
        if not model.name:
            raise validators.ValidationError("Vui lòng nhập tên món.")
        if not model.unit:
            raise validators.ValidationError("Vui lòng nhập đơn vị.")
        if model.sort_order is None:
            model.sort_order = 0
        if form.photo_upload.data:
            form.previous_photo = model.image_filename
            try:
                form.uncommitted_photo = catalog.save_image(catalog.read_image(form.photo_upload.data))
            except (ValueError, OSError) as error:
                message = str(error) if isinstance(error, ValueError) else "Không ghi được ảnh món."
                raise validators.ValidationError(message) from None
            model.image_filename = form.uncommitted_photo

    def after_model_change(self, form, model, is_created):
        form.uncommitted_photo = None
        catalog.discard_image(getattr(form, "previous_photo", None))

    def after_model_delete(self, model):
        catalog.discard_image(model.image_filename)

    def on_model_delete(self, model):
        from ..models import MenuIngredientUsage, OrderItem

        if OrderItem.query.filter_by(menu_item_id=model.id).first():
            raise validators.ValidationError(
                f"Món '{model.name}' đã có trong đơn hàng nên không thể xóa "
                "(để giữ lịch sử). Hãy sửa món và bỏ chọn 'Đang bán'."
            )
        if MenuIngredientUsage.query.filter_by(menu_item_id=model.id).first():
            raise validators.ValidationError(
                f"Món '{model.name}' đang có công thức nguyên liệu nên không thể xóa. "
                "Hãy bỏ chọn 'Đang bán'."
            )


# ---------------------------------------------------------------------------
# Bàn
# ---------------------------------------------------------------------------

class DiningTableView(AdminModelView):
    """CRUD bàn. Tắt bàn chỉ ẩn khỏi đơn mới, không sửa đơn đã có."""

    unique_message = "Mã bàn đã tồn tại."

    column_list = ["code", "name", "is_active"]
    column_labels = {"code": "Mã bàn", "name": "Tên bàn", "is_active": "Đang dùng"}
    column_searchable_list = ["code", "name"]
    column_filters = ["is_active"]
    column_sortable_list = ["code", "name", "is_active"]
    column_default_sort = "code"
    column_formatters = {"is_active": lambda v, c, m, p: _yes_no(m.is_active)}

    form_columns = ["code", "name", "is_active"]
    form_overrides = {"is_active": BooleanField}
    form_args = {
        "code": {
            "label": "Mã bàn (vd: B01)",
            "filters": [lambda s: s.strip().upper() if isinstance(s, str) else s],
            "validators": [
                validators.InputRequired(message="Vui lòng nhập mã bàn."),
                validators.Length(max=20, message="Mã bàn tối đa 20 ký tự."),
            ],
        },
        "name": {
            "label": "Tên bàn (vd: Bàn 1)",
            "filters": [lambda s: s.strip() if isinstance(s, str) else s],
            "validators": [
                validators.InputRequired(message="Vui lòng nhập tên bàn."),
                validators.Length(max=50, message="Tên bàn tối đa 50 ký tự."),
            ],
        },
        "is_active": {"label": "Đang dùng", "default": True},
    }

    def on_model_change(self, form, model, is_created):
        if not model.code:
            raise validators.ValidationError("Vui lòng nhập mã bàn.")
        if not model.name:
            raise validators.ValidationError("Vui lòng nhập tên bàn.")

    def on_model_delete(self, model):
        from ..models import Order

        if Order.query.filter_by(table_id=model.id).first():
            raise validators.ValidationError(
                f"Bàn '{model.code}' đã có đơn hàng nên không thể xóa. "
                "Hãy sửa bàn và bỏ chọn 'Đang dùng'."
            )


# ---------------------------------------------------------------------------
# Phí dịch vụ
# ---------------------------------------------------------------------------

class FeeView(AdminModelView):
    """Quản lý mức phần trăm duy nhất áp dụng cho đơn mới."""

    can_create = False
    can_delete = False
    column_list = ["name", "value", "is_active"]
    column_labels = {"name": "Tên phí", "value": "Mức phí", "is_active": "Áp dụng"}
    column_formatters = {
        "value": lambda v, c, m, p: f"{m.value.normalize():f}%",
        "is_active": lambda v, c, m, p: _yes_no(m.is_active),
    }
    form_columns = ["value", "is_active"]
    form_overrides = {"value": PercentField, "is_active": BooleanField}
    form_args = {
        "value": {
            "label": "Mức phí (%)",
            "places": 2,
            "validators": [
                validators.InputRequired(message="Vui lòng nhập mức phí."),
                validators.NumberRange(min=0, max=100, message="Phí phải từ 0 đến 100%%."),
            ],
        },
        "is_active": {"label": "Áp dụng cho đơn mới"},
    }

    def get_query(self):
        return super().get_query().filter(self.model.code == SERVICE_FEE_CODE)

    def get_count_query(self):
        return super().get_count_query().filter(self.model.code == SERVICE_FEE_CODE)

    def get_one(self, id):
        fee = super().get_one(id)
        return fee if fee is not None and fee.code == SERVICE_FEE_CODE else None

    def on_model_change(self, form, model, is_created):
        if model.code != SERVICE_FEE_CODE:
            raise validators.ValidationError("Chỉ được sửa phí phục vụ.")
        if not Decimal(model.value).is_finite() or not 0 <= model.value <= 100:
            raise validators.ValidationError("Phí phải nằm trong khoảng 0–100%.")
        model.kind = FEE_PERCENT
        model.value = Decimal(model.value).quantize(Decimal("0.01"))
