// Điều hướng mobile. Tất cả liên kết vẫn dùng được khi JavaScript tắt.
const adminNav = document.querySelector("#admin-navigation");
const adminNavToggle = document.querySelector("[data-admin-nav-toggle]");

if (adminNav && adminNavToggle) {
    document.documentElement.lang = "vi";
    const compact = window.matchMedia("(max-width: 880px)");

    function setNavigation(open) {
        adminNav.hidden = !open;
        adminNavToggle.setAttribute("aria-expanded", String(open));
    }

    function syncLayout() {
        adminNavToggle.hidden = !compact.matches;
        setNavigation(!compact.matches);
    }

    adminNavToggle.addEventListener("click", () => setNavigation(adminNav.hidden));
    adminNav.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && compact.matches) {
            setNavigation(false);
            adminNavToggle.focus();
        }
    });
    compact.addEventListener("change", syncLayout);
    syncLayout();
}
