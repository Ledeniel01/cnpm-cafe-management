// Đổi trường theo hình thức đặt và yêu cầu xem lại tiền khi giỏ thay đổi.
const orderForm = document.querySelector("#order-form");

if (orderForm) {
    const type = orderForm.querySelector("#order-type");
    const groups = orderForm.querySelectorAll("[data-order-type]");
    const confirm = orderForm.querySelector(".order-confirm");
    const summary = orderForm.querySelector("#order-summary");
    const changed = orderForm.querySelector("#cart-changed");

    function showOrderFields() {
        for (const group of groups) {
            const active = group.dataset.orderType === type.value;
            group.hidden = !active;
            for (const field of group.querySelectorAll("input, select")) {
                field.disabled = !active;
            }
        }
    }

    type.addEventListener("change", showOrderFields);
    showOrderFields();

    orderForm.addEventListener("input", (event) => {
        if (confirm && event.target.matches("[data-quantity]")) {
            confirm.disabled = true;
            if (summary) summary.hidden = true;
            changed.hidden = false;
        }
    });
}
