import os
import threading
from secrets import token_hex

import pytest
from sqlalchemy.engine import make_url

from cafe_app import constants as C
from cafe_app import create_app
from cafe_app.extensions import db
from cafe_app.models import DiningTable, Fee, MenuItem, Order, User
from cafe_app.services import orders as S
from cafe_app.services.orders import OrderError

URL = os.environ.get("CNPM_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="Chưa đặt CNPM_TEST_DATABASE_URL")
PASSWORD = "matkhau-test-1"


@pytest.fixture()
def app():
    database = make_url(URL).database or ""
    assert URL.startswith("mysql") and database.endswith("_test"), \
        "CNPM_TEST_DATABASE_URL phải trỏ tới CSDL MySQL có tên kết thúc bằng _test"
    app = create_app({
        "SECRET_KEY": "k" * 40, "SQLALCHEMY_DATABASE_URI": URL,
        "TESTING": True, "WTF_CSRF_ENABLED": False,
    })
    with app.app_context():
        db.drop_all()
        db.create_all()
        for username, role in (("staff", C.ROLE_STAFF), ("staff2", C.ROLE_STAFF),
                               ("cashier", C.ROLE_CASHIER)):
            user = User(username=username, role=role)
            user.set_password(PASSWORD)
            db.session.add(user)
        db.session.add_all([
            MenuItem(name="Cà phê sữa", price=25000, unit="ly"),
            MenuItem(name="Bánh bơ", price=30000, unit="cái"),
            DiningTable(code="B01", name="Bàn 1"),
            Fee(code=C.SERVICE_FEE_CODE, name="Phí phục vụ", kind=C.FEE_PERCENT, value=5),
        ])
        db.session.commit()
        yield app
        db.session.remove()
        db.drop_all()


def uid(name):
    return db.session.scalar(db.select(User.id).where(User.username == name))


def mid(name):
    return db.session.scalar(db.select(MenuItem.id).where(MenuItem.name == name))


def new_order(lines=(("Cà phê sữa", 2),), order_type=C.ORDER_DINE_IN):
    payload = {
        "order_type": order_type, "phone": "0901234567",
        "items": [{"menu_item_id": mid(n), "quantity": q} for n, q in lines],
    }
    if order_type == C.ORDER_DELIVERY:
        payload.update(customer_name="An", delivery_address="1 Lê Lợi")
    else:
        payload["table_id"] = db.session.scalar(db.select(DiningTable.id))
    return S.create_order(payload, submission_key=token_hex(12))


def ready_order(lines=None, **kw):
    if lines is not None:
        kw["lines"] = lines
    order = new_order(**kw)
    return S.confirm_order(order.id, actor_id=uid("staff"), expected_version=order.version)


def reload(order_id):
    db.session.expire_all()
    return db.session.get(Order, order_id)


def code_of(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except OrderError as e:
        return e.code
    return None


def lines(order):
    return {i.item_name: (i.quantity, int(i.unit_price)) for i in order.items}



def test_edit_unpaid_keeps_old_price_new_item_server_price(app):
    with app.app_context():
        order = new_order()  # 2 x 25.000
        cafe = db.session.get(MenuItem, mid("Cà phê sữa"))
        cafe.price = 99000  # đổi bảng giá sau khi đặt
        db.session.commit()
        edited = S.edit_order_items(order.id, actor_id=uid("staff"), expected_version=order.version,
                                    items=[{"menu_item_id": mid("Cà phê sữa"), "quantity": 3},
                                           {"menu_item_id": mid("Bánh bơ"), "quantity": 1}])
        order = reload(edited.id)
        assert lines(order) == {"Cà phê sữa": (3, 25000), "Bánh bơ": (1, 30000)}
        assert (int(order.subtotal), int(order.fee_amount), int(order.total)) == (105000, 5250, 110250)


def test_edit_fee_uses_rate_stored_on_order(app):
    with app.app_context():
        order = new_order()
        db.session.get(Fee, 1).value = 20
        db.session.commit()
        S.edit_order_items(order.id, actor_id=uid("staff"), expected_version=order.version,
                           items=[{"menu_item_id": mid("Cà phê sữa"), "quantity": 4}])
        order = reload(order.id)
        assert int(order.service_fee_rate) == 5 and int(order.fee_amount) == 5000


def test_edit_limits_and_unpaid_reason_visible(app):
    with app.app_context():
        for i in range(11):
            db.session.add(MenuItem(name=f"Món {i}", price=1000))
        db.session.commit()
        order = new_order()
        ids = [mid(f"Món {i}") for i in range(11)]
        assert code_of(S.edit_order_items, order.id, actor_id=uid("staff"), expected_version=order.version,
                       items=[{"menu_item_id": i, "quantity": 1} for i in ids]) == "TOO_MANY_ITEMS"
        assert code_of(S.edit_order_items, order.id, actor_id=uid("staff"), expected_version=order.version,
                       items=[]) == "EMPTY_CART"
        assert code_of(S.set_unpaid_reason, order.id, actor_id=uid("staff"),
                       expected_version=order.version, reason="  ") == "BAD_REASON"
        S.set_unpaid_reason(order.id, actor_id=uid("staff"), expected_version=order.version,
                            reason="Khách quên ví")
        assert reload(order.id).unpaid_reason == "Khách quên ví"



def test_cancel_stores_who_when_why_and_keeps_detail(app):
    with app.app_context():
        order = new_order([("Cà phê sữa", 2), ("Bánh bơ", 1)])
        assert code_of(S.cancel_order, order.id, actor_id=uid("staff"),
                       expected_version=order.version, reason="") == "BAD_REASON"
        S.cancel_order(order.id, actor_id=uid("staff"), expected_version=order.version,
                       reason="Khách đổi ý")
        order = reload(order.id)
        assert order.status == C.STATUS_CANCELLED and order.cancel_reason == "Khách đổi ý"
        assert order.cancelled_by_id == uid("staff") and order.cancelled_at is not None
        assert lines(order) == {"Cà phê sữa": (2, 25000), "Bánh bơ": (1, 30000)}
        v = order.version
        for fn, kw in ((S.edit_order_items, {"items": [{"menu_item_id": mid("Bánh bơ"), "quantity": 1}]}),
                       (S.cancel_order, {"reason": "lại"}), (S.set_unpaid_reason, {"reason": "x"})):
            assert code_of(fn, order.id, actor_id=uid("staff"), expected_version=v, **kw) == "BAD_STATUS"


def test_cancelled_order_cannot_be_paid(app):
    with app.app_context():
        order = ready_order()
        order = S.cancel_order(order.id, actor_id=uid("staff"), expected_version=order.version, reason="Hủy")
        assert code_of(S.mark_order_paid, order.id, actor_id=uid("cashier"),
                       expected_version=order.version) == "BAD_STATUS"


def test_cancelled_detail_page_shows_reason_items_quantities(app):
    with app.app_context():
        order = new_order([("Cà phê sữa", 2), ("Bánh bơ", 3)])
        S.cancel_order(order.id, actor_id=uid("staff"), expected_version=order.version, reason="Hết bánh")
        oid = order.id
    client = app.test_client()
    client.post("/auth/login", data={"username": "staff", "password": PASSWORD})
    html = client.get(f"/staff/orders/{oid}/").get_data(as_text=True)
    assert "Hết bánh" in html and "Cà phê sữa" in html and "Bánh bơ" in html and "3 cái" in html
    assert "Hết bánh" in client.get("/staff/").get_data(as_text=True)


def test_collection_rules_and_roles(app):
    with app.app_context():
        fresh = new_order()
        assert code_of(S.mark_order_paid, fresh.id, actor_id=uid("cashier"),
                       expected_version=fresh.version) == "BAD_STATUS"  # đơn mới
        delivery = new_order(order_type=C.ORDER_DELIVERY)
        delivery = S.confirm_order(delivery.id, actor_id=uid("staff"), expected_version=delivery.version)
        assert code_of(S.mark_order_paid, delivery.id, actor_id=uid("cashier"),
                       expected_version=delivery.version) == "BAD_STATUS"  # chưa giao
        delivery = S.fulfill_order(delivery.id, actor_id=uid("staff"), expected_version=delivery.version)
        assert code_of(S.mark_order_paid, delivery.id, actor_id=uid("staff"),
                       expected_version=delivery.version) == "FORBIDDEN"  # staff không thu
        assert S.mark_order_paid(delivery.id, actor_id=uid("cashier"),
                                 expected_version=delivery.version).payment_status == C.PAYMENT_PAID
        dine = ready_order()
        assert code_of(S.cancel_order, dine.id, actor_id=uid("cashier"),
                       expected_version=dine.version, reason="x") == "FORBIDDEN"
        assert code_of(S.edit_order_items, dine.id, actor_id=uid("cashier"), expected_version=dine.version,
                       items=[{"menu_item_id": mid("Bánh bơ"), "quantity": 1}]) == "FORBIDDEN"


def test_pay_twice_sequential_records_once(app):
    with app.app_context():
        order = ready_order()
        first = S.mark_order_paid(order.id, actor_id=uid("cashier"), expected_version=order.version)
        paid_at, version = first.paid_at, first.version
        again = S.mark_order_paid(order.id, actor_id=uid("cashier"), expected_version=order.version)  # tab cũ
        order = reload(order.id)
        assert again.payment_status == C.PAYMENT_PAID
        assert order.paid_at == paid_at and order.version == version


def test_paid_order_frozen_when_prices_change(app):
    with app.app_context():
        order = ready_order([("Cà phê sữa", 2), ("Bánh bơ", 1)])
        S.mark_order_paid(order.id, actor_id=uid("cashier"), expected_version=order.version)
        before = reload(order.id)
        snap = (lines(before), int(before.subtotal), int(before.fee_amount), int(before.total), before.version)
        db.session.get(MenuItem, mid("Cà phê sữa")).price = 1
        db.session.get(Fee, 1).value = 50
        db.session.commit()
        after = reload(order.id)
        assert (lines(after), int(after.subtotal), int(after.fee_amount), int(after.total), after.version) == snap
        assert code_of(S.edit_order_items, order.id, actor_id=uid("staff"), expected_version=after.version,
                       items=[{"menu_item_id": mid("Bánh bơ"), "quantity": 9}]) == "BAD_STATUS"
        assert code_of(S.cancel_order, order.id, actor_id=uid("staff"), expected_version=after.version,
                       reason="x") == "BAD_STATUS"



def test_two_tabs_stale_edit_and_stale_pay_are_reported(app):
    with app.app_context():
        order = ready_order()
        v = order.version  # cả hai tab cùng đang giữ v
        S.edit_order_items(order.id, actor_id=uid("staff"), expected_version=v,
                           items=[{"menu_item_id": mid("Bánh bơ"), "quantity": 2}])
        assert code_of(S.edit_order_items, order.id, actor_id=uid("staff2"), expected_version=v,
                       items=[{"menu_item_id": mid("Cà phê sữa"), "quantity": 9}]) == "ORDER_CHANGED"
        assert code_of(S.mark_order_paid, order.id, actor_id=uid("cashier"), expected_version=v) == "ORDER_CHANGED"
        order = reload(order.id)
        assert lines(order) == {"Bánh bơ": (2, 30000)} and order.payment_status == C.PAYMENT_UNPAID


def test_stale_cancel_after_pay_is_rejected_and_order_stays_paid(app):
    with app.app_context():
        order = ready_order()
        v = order.version
        S.mark_order_paid(order.id, actor_id=uid("cashier"), expected_version=v)
        assert code_of(S.cancel_order, order.id, actor_id=uid("staff"), expected_version=v,
                       reason="muộn") in ("ORDER_CHANGED", "BAD_STATUS")
        order = reload(order.id)
        assert order.payment_status == C.PAYMENT_PAID and order.status != C.STATUS_CANCELLED


def test_stale_view_post_shows_reload_message(app):
    with app.app_context():
        order = new_order()
        oid, v = order.id, order.version
        S.set_unpaid_reason(oid, actor_id=uid("staff"), expected_version=v, reason="Tab 1")
    client = app.test_client()
    client.post("/auth/login", data={"username": "staff", "password": PASSWORD})
    html = client.post(f"/staff/orders/{oid}/cancel/", data={"version": v, "reason": "Tab 2"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Đơn đã thay đổi" in html
    with app.app_context():
        assert reload(oid).status != C.STATUS_CANCELLED


def _race(app, order_id, version, jobs):
    """Chạy các job cùng lúc (mỗi job một app context + session riêng)."""
    barrier, results = threading.Barrier(len(jobs)), {}

    def run(name, fn):
        with app.app_context():
            barrier.wait()
            results[name] = code_of(fn, order_id, expected_version=version) or "OK"
            db.session.remove()

    threads = [threading.Thread(target=run, args=job) for job in jobs]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    return results


@pytest.mark.parametrize("round_no", range(5))
def test_pay_and_cancel_at_same_time_only_one_wins(app, round_no):
    with app.app_context():
        order = ready_order()
        oid, v = order.id, order.version
        staff, cashier = uid("staff"), uid("cashier")
    res = _race(app, oid, v, [
        ("pay", lambda i, expected_version: S.mark_order_paid(i, actor_id=cashier, expected_version=expected_version)),
        ("cancel", lambda i, expected_version: S.cancel_order(i, actor_id=staff, expected_version=expected_version, reason="Đua")),
    ])
    assert sorted(res.values()).count("OK") == 1, res
    with app.app_context():
        order = reload(oid)
        paid, cancelled = order.payment_status == C.PAYMENT_PAID, order.status == C.STATUS_CANCELLED
        assert paid != cancelled  # đúng một trạng thái hợp lệ
        assert (order.paid_at is not None) == paid and (order.cancelled_at is not None) == cancelled


@pytest.mark.parametrize("round_no", range(5))
def test_two_edits_at_same_time_only_one_wins(app, round_no):
    with app.app_context():
        order = new_order()
        oid, v, staff = order.id, order.version, uid("staff")
        cafe, banh = mid("Cà phê sữa"), mid("Bánh bơ")
    res = _race(app, oid, v, [
        ("a", lambda i, expected_version: S.edit_order_items(
            i, actor_id=staff, expected_version=expected_version, items=[{"menu_item_id": cafe, "quantity": 5}])),
        ("b", lambda i, expected_version: S.edit_order_items(
            i, actor_id=staff, expected_version=expected_version, items=[{"menu_item_id": banh, "quantity": 7}])),
    ])
    assert sorted(res.values()) == ["OK", "ORDER_CHANGED"], res
    with app.app_context():
        order = reload(oid)
        assert len(order.items) == 1 and int(order.total) == int(order.subtotal) + int(order.fee_amount)


@pytest.mark.parametrize("round_no", range(5))
def test_two_pays_at_same_time_record_once(app, round_no):
    with app.app_context():
        order = ready_order()
        oid, v, cashier = order.id, order.version, uid("cashier")
    pay = lambda i, expected_version: S.mark_order_paid(i, actor_id=cashier, expected_version=expected_version)
    res = _race(app, oid, v, [("p1", pay), ("p2", pay)])
    assert set(res.values()) == {"OK"}, res
    with app.app_context():
        order = reload(oid)
        assert order.payment_status == C.PAYMENT_PAID and order.version == v + 1  # chỉ ghi một lần