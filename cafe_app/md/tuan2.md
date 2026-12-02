# [Cafe][Tuần 2][Thái] Sửa, hủy và theo dõi đơn chưa thanh toán

Nhánh: `feat/w2-thai-order-rules` (rẽ từ `origin/int/cnpm-w2`) → base: `int/cnpm-w2`

## File đã đổi

- `cafe_app/services/orders.py`
- `cafe_app/staff.py`
- `cafe_app/templates/staff/orders.html`
- `cafe_app/templates/staff/order_detail.html`
- `cafe_app/models.py`, `cafe_app/constants.py`, `cafe_app/cli.py` (xem mục Schema)
- `cafe_app/tests/test_order_rules.py` (test mới, 27 ca)

## Thay đổi hàm và route

**`services/orders.py`**

| Hàm | Việc làm |
| --- | --- |
| `edit_order_items(order_id, *, actor_id, expected_version, items)` | Sửa món và số lượng trên đơn chưa trả, tối đa 10 loại món. Dòng cũ giữ `unit_price` đã lưu, món thêm mới lấy giá hiện tại của server, món không còn trong danh sách thì xóa. Phí tính theo `service_fee_rate` đã chốt trên đơn, làm tròn nửa lên. |
| `set_unpaid_reason(..., reason)` | Lưu lý do chưa trả vào `unpaid_reason` (bắt buộc, tối đa 255 ký tự). |
| `cancel_order(..., reason)` | Chuyển `status` sang `CANCELLED`, lưu `cancel_reason`, `cancelled_at`, `cancelled_by_id`. Giữ nguyên các dòng món để xem lại. |
| `_mutate_order(...)` | Hàm chung cho sửa, lý do, hủy: kiểm quyền (STAFF hoặc ADMIN), khóa dòng `SELECT ... FOR UPDATE`, so `version`, chặn đơn đã hủy hoặc đã trả. |
| `_change_order(...)` | Giữ nguyên quy tắc xác nhận, giao, thu tiền. Thu lại đơn đã trả trả về đơn hiện có, không ghi lần hai. |

**`staff.py`**: thêm route POST `/staff/orders/<id>/edit/`, `/unpaid-reason/`, `/cancel/`. View chi tiết đơn truyền thêm `can_edit`, `edit_lines`, `new_items`, `cancelled`, `max_items` cho template.

**Template**: `order_detail.html` có form sửa món, form lý do chưa trả, form hủy kèm lý do; hiển thị lý do hủy, người hủy, thời điểm hủy và danh sách món của đơn đã hủy. `orders.html` hiển thị trạng thái đã hủy.

## Quy tắc thu tiền (giữ nguyên)

- Đơn mới (`NEW`) và đơn đã hủy chưa đủ điều kiện thu.
- Tại quán: thu được khi đã xác nhận hoặc đã phục vụ.
- Giao tận nơi: chỉ thu được sau khi đã giao (`FULFILLED`).
- Chỉ `CASHIER` hoặc `ADMIN` được thu. Chỉ `STAFF` hoặc `ADMIN` được sửa và hủy.
- Đơn đã trả (`PAID`) bị khóa sửa và hủy.

## Xử lý hai người cùng thao tác

- Mỗi đơn có cột `version` (optimistic lock, `version_id_col` của SQLAlchemy). Form gửi kèm `version` đã thấy.
- Lần lưu sau thấy thông báo **"Đơn đã thay đổi. Hãy tải lại trang."** khi bản đã đổi.
- Thu và hủy cùng lúc: dòng đơn bị khóa bằng `FOR UPDATE`, chỉ một thao tác thắng, thao tác còn lại nhận lỗi `ORDER_CHANGED` hoặc `BAD_STATUS`.

## Schema và cách nâng DB MySQL đang có dữ liệu

Cột liên quan đến PR này trên bảng `orders`:

| Cột | Kiểu | Ghi chú |
| --- | --- | --- |
| `cancelled_at` | `DATETIME NULL` | UTC, không múi giờ |
| `cancelled_by_id` | `INT NULL`, FK `users.id` | người hủy |
| `cancel_reason` | `VARCHAR(255) NULL` | lý do hủy |
| `edit_reason` | `VARCHAR(255) NULL` | khai báo ở model, **chưa dùng trong code** |
| `version` | `INT NOT NULL` (mặc định 1) | khóa lạc quan |

> ⚠ **Cần kiểm lại trước khi gửi PR.** Lệnh `init-cafe-db` hiện chỉ nâng được DB **rỗng** từ schema tuần 1 cũ (`OLD_SCHEMA_UPDATES` trong `cli.py` không có các cột trên) và báo lỗi nếu bảng đã có dữ liệu. Vì vậy DB đang có dữ liệu cần chạy tay trước.

**Bước nâng (app đang dừng, nên sao lưu trước):**

```bash
mysqldump -u <user> -p <ten_db> > backup_truoc_w2.sql
```

1. Xem cột đang có, chỉ thêm cột nào còn thiếu:
```sql
SHOW COLUMNS FROM orders;
```
2. Thêm cột còn thiếu (đơn cũ nhận giá trị mặc định, không mất dữ liệu):
```sql
ALTER TABLE orders
  ADD COLUMN cancelled_at DATETIME NULL,
  ADD COLUMN cancelled_by_id INT NULL,
  ADD COLUMN cancel_reason VARCHAR(255) NULL,
  ADD COLUMN edit_reason VARCHAR(255) NULL,
  ADD COLUMN version INT NOT NULL DEFAULT 1,
  ADD FOREIGN KEY (cancelled_by_id) REFERENCES users (id);
```
3. Chạy lại để đồng bộ phần còn lại:
```bash
flask --app cafe_app init-cafe-db --database <ten_db>
```

Đơn cũ không có thay đổi ý nghĩa: `version = 1`, các cột hủy để `NULL`.

## Thống nhất với Huy về đọc báo cáo


| Trường | Giá trị / ý nghĩa |
| --- | --- |
| `status` | `NEW`, `CONFIRMED`, `FULFILLED`, `CANCELLED` |
| `payment_status` | `UNPAID`, `PAID`. **Đơn hủy vẫn là `UNPAID`**, báo cáo doanh thu cần lọc `status != 'CANCELLED'` |
| `paid_at` | thời điểm thu, UTC (cộng 7 giờ để ra giờ Việt Nam), `NULL` nếu chưa trả |
| `subtotal`, `fee_amount`, `total` | số nguyên VND. `total = subtotal + fee_amount`. Được tính lại khi sửa đơn chưa trả, đơn đã trả không đổi |
| `unpaid_reason` | lý do chưa trả, luôn có giá trị |
| `cancel_reason`, `cancelled_at`, `cancelled_by_id` | chỉ có khi `status = 'CANCELLED'` |

Kết quả chốt với Huy: _(điền vào đây)_

## Cách chạy

```bash
export CNPM_TEST_DATABASE_URL="mysql+pymysql://<user>:<pass>@127.0.0.1:3306/<ten_db>_test"
pytest cafe_app/tests/test_order_rules.py -v
```

Tên DB test phải kết thúc bằng `_test` (fixture có kiểm tra để tránh xóa nhầm dữ liệu thật). Nếu chưa đặt biến, toàn bộ test bị bỏ qua (skip).


**Tự động trên MySQL:** `27 passed` (gồm các ca chạy đồng thời lặp 5 lần).

## Điều còn vướng

- Cột `edit_reason` có trong model nhưng chưa có code dùng. Cần bỏ hoặc nối vào chức năng sửa. -> đã bỏ edit_resion
- Cách nâng DB có dữ liệu đang là bước chạy tay, `init-cafe-db` chưa tự làm được.

## Checklist theo đề bài

- [x] Sửa món và số lượng đơn chưa trả, tối đa 10 loại, giữ đơn giá cũ, món mới lấy giá server, phí theo tỷ lệ đã chốt
- [x] Nhập lý do chưa trả, hủy đơn có lý do, lưu người hủy, thời điểm hủy, giữ chi tiết
- [x] Giữ quy tắc thu tiền, đơn đã trả khóa sửa và hủy
- [x] Hai người cùng mở một đơn: báo tải lại, chỉ một kết quả khi thu và hủy cùng lúc
- [ ] Ghi cách nâng DB MySQL có dữ liệu (đã soạn ở trên, cần kiểm lại cột thực tế)