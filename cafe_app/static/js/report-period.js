// Đồng bộ giới hạn chọn kỳ với ngày Việt Nam do máy chủ gửi.
const periodInput = document.querySelector("[data-report-period]");

if (periodInput) {
    periodInput.addEventListener("change", () => {
        if (periodInput.value > periodInput.max ||
            (periodInput.name === "month" && periodInput.value !== periodInput.max)) {
            periodInput.value = periodInput.max;
        }
    });
}
