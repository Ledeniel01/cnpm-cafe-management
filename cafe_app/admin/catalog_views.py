"""Quản lý danh mục món và ảnh chạy trên trang chủ."""
from flask import flash, redirect, request, url_for
from flask_admin import BaseView, expose
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import HomeSlide, MenuCategory
from ..services import catalog
from .views import AdminAccessMixin


class CatalogView(AdminAccessMixin, BaseView):
    @expose("/")
    def index(self):
        return self.render("admin/catalog.html", categories=catalog.menu_categories(),
                           slides=catalog.home_slides())

    @expose("/category/", methods=["POST"])
    def create_category(self):
        name = request.form.get("name", "").strip()
        categories = catalog.menu_categories()
        if not 1 <= len(name) <= 50:
            flash("Tên loại món phải có từ 1 đến 50 ký tự.", "error")
        elif any(category.name.casefold() == name.casefold() for category in categories):
            flash("Loại món này đã có.", "error")
        else:
            db.session.add(MenuCategory(name=name, sort_order=len(categories)))
            try:
                db.session.commit()
            except SQLAlchemyError:
                db.session.rollback()
                flash("Chưa lưu được loại món. Vui lòng thử lại.", "error")
            else:
                flash("Đã thêm loại món.", "success")
        return redirect(url_for(".index"), code=303)

    @expose("/slide/", methods=["POST"])
    def create_slide(self):
        upload = request.files.get("photo")
        description = request.form.get("alt_text", "").strip()
        if not upload or len(description) > 120:
            flash("Chọn ảnh và nhập mô tả tối đa 120 ký tự.", "error")
            return redirect(url_for(".index"), code=303)
        filename = None
        try:
            filename = catalog.save_image(catalog.read_image(upload))
            db.session.add(HomeSlide(filename=filename, alt_text=description))
            db.session.commit()
        except ValueError as error:
            flash(str(error), "error")
        except (OSError, SQLAlchemyError):
            db.session.rollback()
            catalog.discard_image(filename)
            flash("Chưa lưu được ảnh. Vui lòng thử lại.", "error")
        else:
            flash("Đã thêm ảnh trang chủ.", "success")
        return redirect(url_for(".index"), code=303)

    @expose("/slide/<int:slide_id>/delete/", methods=["POST"])
    def delete_slide(self, slide_id):
        slide = db.get_or_404(HomeSlide, slide_id)
        filename = slide.filename
        db.session.delete(slide)
        try:
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            flash("Chưa xóa được ảnh. Vui lòng thử lại.", "error")
        else:
            catalog.discard_image(filename)
            flash("Đã bỏ ảnh khỏi trang chủ.", "success")
        return redirect(url_for(".index"), code=303)
