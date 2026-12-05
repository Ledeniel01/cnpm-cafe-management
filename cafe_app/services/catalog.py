"""Nhóm thực đơn và ảnh do quản lý quán đưa lên."""
import re
from pathlib import Path
from uuid import uuid4

from flask import current_app
from sqlalchemy import select

from ..extensions import db
from ..models import HomeSlide, MenuCategory, MenuItem


DEFAULT_CATEGORIES = ("Cafe", "Bánh", "Trà", "Nước Ngọt", "Trà Sữa")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_MIMES = {"jpg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
IMAGE_NAME = re.compile(r"[0-9a-f]{32}\.(jpg|png|webp)")


def menu_categories():
    return db.session.scalars(
        select(MenuCategory).order_by(MenuCategory.sort_order, MenuCategory.name)
    ).all()


def sync_menu_categories():
    names = {category.name.casefold(): category.name for category in menu_categories()}
    for position, name in enumerate(DEFAULT_CATEGORIES):
        if name.casefold() not in names:
            db.session.add(MenuCategory(name=name, sort_order=position))
            names[name.casefold()] = name

    for item in db.session.scalars(select(MenuItem)):
        name = item.category.strip()
        if name.casefold() in {"cà phê", "cafe", "café"}:
            name = "Cafe"
        if not name:
            continue
        if name.casefold() not in names:
            db.session.add(MenuCategory(name=name, sort_order=len(names)))
            names[name.casefold()] = name
        item.category = names[name.casefold()]


def home_slides():
    return db.session.scalars(select(HomeSlide).order_by(HomeSlide.sort_order, HomeSlide.id)).all()


def image_directory():
    configured = current_app.config.get("CAFE_IMAGE_DIR")
    return Path(configured) if configured else Path(current_app.instance_path) / "images"


def logo_filename():
    filename = "kitty-logo.png"
    return filename if (Path(current_app.static_folder) / filename).is_file() else None


def read_image(upload):
    data = upload.stream.read(MAX_IMAGE_BYTES + 1)
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Chọn ảnh có dung lượng từ 1 byte đến 8 MB.")
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "jpg", data
    if data.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in data[-12:]:
        return "png", data
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp", data
    raise ValueError("Chọn ảnh JPG, PNG hoặc WebP.")


def save_image(image):
    ext, data = image
    directory = image_directory()
    directory.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}.{ext}"
    path = directory / filename
    try:
        with path.open("xb") as stream:
            stream.write(data)
    except FileExistsError:
        raise
    except OSError:
        discard_image(filename)
        raise
    return filename


def discard_image(filename):
    if filename and IMAGE_NAME.fullmatch(filename):
        try:
            (image_directory() / filename).unlink(missing_ok=True)
        except OSError:
            current_app.logger.warning("Không dọn được ảnh Cafe %s.", filename)
