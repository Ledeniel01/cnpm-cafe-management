Bài tập lớn Flask + MySQL, thực hiện 16/11-06/12/2026.

## Phân công

- Long: giao diện/đặt món, khung Flask, review và tích hợp.
- Thái: CSDL, nghiệp vụ đơn, tài khoản/quyền, thu ngân.
- Huy: quản trị, kho và báo cáo.

## Luồng Tuần 1

Khách chọn món từ MySQL, xem tổng tiền và đặt món tại bàn hoặc giao tận nơi.
Nhân viên xem đơn ở `/staff/`, xác nhận hóa đơn và ghi nhận đã giao khi cần.
Thu ngân ghi nhận thanh toán. Quản lý dùng `/admin/` để quản lý món, bàn và phí.
Sửa/hủy đơn, kho và báo cáo thuộc Tuần 2.

## Môi trường

Tạo .venv riêng, không dùng môi trường hoặc DB travel-app.
Cài các thư viện từ `requirements.txt`.

.env dùng hai biến riêng CNPM_SECRET_KEY và CNPM_DATABASE_URL.
File .env.example chỉ là mẫu. URI CHANGE_ME chưa chứng minh MySQL đã kết nối.
SECRET_KEY là cấu hình Flask nhận từ CNPM_SECRET_KEY; SQLALCHEMY_DATABASE_URI
nhận từ CNPM_DATABASE_URL. Không commit .env hoặc chia sẻ secret lên Issue.

## Chuẩn bị MySQL và chạy local

Dùng CSDL demo riêng ghi trong `CNPM_DATABASE_URL`. Thay `cnpm_cafe` bằng đúng tên CSDL demo nếu khác. Tạo CSDL ở MySQL trước khi chạy lệnh tạo bảng. Dừng Flask trong lúc cập nhật bảng.

```powershell
.\.venv\Scripts\python.exe -m flask --app cafe_app init-cafe-db --database cnpm_cafe
.\.venv\Scripts\python.exe -m flask --app cafe_app seed-cafe-demo --database cnpm_cafe
```

Lệnh chuẩn bị schema chỉ nâng các bảng phiên bản cũ khi chúng còn rỗng. Nếu bảng đã có dữ liệu và lệnh yêu cầu kế hoạch nâng riêng, dừng tại đó để kiểm tra. Seed bổ sung dữ liệu mẫu còn thiếu và giữ món, bàn hoặc phí đã được sửa.

Tạo những tài khoản demo còn thiếu. Lệnh hỏi mật khẩu trong terminal.

```powershell
.\.venv\Scripts\python.exe -m flask --app cafe_app create-user --username cafe_staff --role STAFF
.\.venv\Scripts\python.exe -m flask --app cafe_app create-user --username cafe_cashier --role CASHIER
.\.venv\Scripts\python.exe -m flask --app cafe_app create-user --username cafe_admin --role ADMIN
```

Sau khi chuẩn bị MySQL xong, mở web.

```powershell
.\.venv\Scripts\python.exe -m flask --app cafe_app run --port 5001
```

Mở `http://127.0.0.1:5001/` để đặt món và `http://127.0.0.1:5001/auth/login` để vào nội bộ.
Với giá và phí seed ban đầu, 2 ly cà phê sữa và 1 bánh bơ có tiền món 80.000 đồng, phí 4.000 đồng, tổng 84.000 đồng.

## Quy định nghiệp vụ

Khách không cần tài khoản; mọi đơn bắt buộc số điện thoại, cả tại quán lẫn giao hàng.
Tại quán chọn bàn; giao hàng thêm tên/địa chỉ, trả khi nhận, không phí giao hàng.
Tối đa 10 loại món mỗi đơn. Phí phục vụ ban đầu 5%. Server tính tiền và giữ giá, phí đã dùng trên từng hóa đơn.

## Quy ước code và Git

Đầu file ghi sơ nhiệm vụ, không comment từng dòng. Điểm chưa hiểu ghi riêng để hỏi/học.
PR trong tuần vào nhánh tích hợp tương ứng. Main nhận bản tổng sau khi đã chạy luồng nghiệm thu trên MySQL.
Báo cáo/sơ đồ được quản lý ngoài source app. Không thêm source Phát/travel-app vào đây.
