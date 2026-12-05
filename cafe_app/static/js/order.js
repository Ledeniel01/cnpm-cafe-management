// Lọc món trên cùng biểu mẫu, điều khiển hình chạy và mở hóa đơn tính trên máy chủ.
const orderForm = document.querySelector("#order-form");

if (orderForm) {
    const orderType = orderForm.querySelector("#order-type");
    const orderGroups = orderForm.querySelectorAll("[data-order-type]");
    const filters = orderForm.querySelector(".menu-filters");
    const rows = orderForm.querySelectorAll("[data-menu-row]");
    const summary = orderForm.querySelector("#order-summary");

    function showOrderFields() {
        for (const group of orderGroups) {
            const active = group.dataset.orderType === orderType.value;
            group.hidden = !active;
            for (const field of group.querySelectorAll("[data-order-required]")) {
                field.disabled = !active;
                field.required = active;
            }
        }
    }

    orderType.addEventListener("change", showOrderFields);
    showOrderFields();

    for (const row of rows) {
        const quantity = row.querySelector("[data-quantity]");
        const remove = row.querySelector("[data-remove]");
        function updateRemove() {
            remove.disabled = !(quantity.valueAsNumber > 0);
        }
        quantity.addEventListener("input", updateRemove);
        remove.addEventListener("click", () => {
            quantity.value = "";
            updateRemove();
            quantity.focus();
        });
        updateRemove();
    }

    filters.hidden = false;
    filters.addEventListener("click", (event) => {
        const button = event.target.closest(".menu-filter");
        if (!button) return;

        let anyVisible = false;
        for (const row of rows) {
            row.hidden = !button.hasAttribute("data-menu-all") &&
                         row.dataset.menuRow !== button.dataset.menuFilter;
            anyVisible ||= !row.hidden;
        }
        for (const filter of filters.querySelectorAll(".menu-filter")) {
            filter.setAttribute("aria-pressed", String(filter === button));
        }
        orderForm.querySelector("[data-no-items]").hidden = anyVisible;
    });

    if (summary?.showModal) {
        const quoteButton = orderForm.querySelector("#quote-button");
        const closeButton = summary.querySelector("[data-close-quote]");
        closeButton.hidden = false;
        closeButton.addEventListener("click", () => summary.close());
        summary.addEventListener("close", () => quoteButton.focus());
        summary.removeAttribute("open");
        summary.showModal();
    }

    const retryButton = !summary && orderForm.querySelector(".order-confirm");
    if (retryButton) {
        orderForm.addEventListener("input", () => {
            retryButton.disabled = true;
        });
    }
}

const carousel = document.querySelector("[data-carousel]");

if (carousel) {
    const slides = Array.from(carousel.querySelectorAll("[data-slide]"));
    const dots = Array.from(carousel.querySelectorAll("[data-slide-to]"));

    if (slides.length > 1) {
        const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
        const slideDuration = 580;
        const slideDelay = 5000;
        let index = 0;
        let timer;
        let animations = [];

        function finishTransition() {
            for (const animation of animations) animation.cancel();
            animations = [];
            slides.forEach((slide, position) => {
                slide.hidden = position !== index;
            });
        }

        function scheduleNext() {
            window.clearTimeout(timer);
            if (!document.hidden) {
                timer = window.setTimeout(() => showSlide(index + 1, 1), slideDelay);
            }
        }

        function showSlide(next, direction) {
            scheduleNext();
            const targetIndex = (next + slides.length) % slides.length;
            if (targetIndex === index) return;

            finishTransition();
            const outgoing = slides[index];
            const incoming = slides[targetIndex];
            index = targetIndex;
            dots.forEach((dot, position) => dot.setAttribute("aria-current", String(position === index)));
            incoming.hidden = false;

            if (reducedMotion.matches || !incoming.animate) {
                outgoing.hidden = true;
                return;
            }

            const options = { duration: slideDuration, easing: "cubic-bezier(.22, .65, .24, 1)", fill: "both" };
            const distance = direction * 100;
            const leaving = outgoing.animate(
                [{ transform: "translateX(0)" }, { transform: `translateX(${-distance}%)` }], options
            );
            const arriving = incoming.animate(
                [{ transform: `translateX(${distance}%)` }, { transform: "translateX(0)" }], options
            );
            animations = [leaving, arriving];
            arriving.onfinish = () => {
                if (animations[1] === arriving) finishTransition();
            };
        }

        for (const button of carousel.querySelectorAll("[data-slide-step]")) {
            button.hidden = false;
            button.addEventListener("click", () => {
                const step = Number(button.dataset.slideStep);
                showSlide(index + step, step);
            });
        }
        dots.forEach((dot, position) => {
            dot.addEventListener("click", () => showSlide(position, position < index ? -1 : 1));
        });
        carousel.querySelector("[data-slide-controls]").hidden = false;
        document.addEventListener("visibilitychange", scheduleNext);
        scheduleNext();
    }
}
