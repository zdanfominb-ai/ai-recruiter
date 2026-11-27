(() => {
    const root = document.documentElement;
    const sidebar = document.getElementById("sidebar");
    const navToggle = document.getElementById("nav-toggle");
    const themeToggle = document.getElementById("theme-toggle");
    const mobile = window.matchMedia("(max-width: 850px)");

    function remember(key, value) {
        try {
            localStorage.setItem(key, value);
        } catch {
            // Keep the current choice even if it cannot be persisted.
        }
    }

    function syncTheme() {
        const isDark = root.dataset.theme !== "light";
        themeToggle.setAttribute("aria-label", isDark ? "Включить светлую тему" : "Включить тёмную тему");
    }

    function syncNavigation() {
        const expanded = mobile.matches ? root.dataset.mobileNav === "open" : root.dataset.nav !== "compact";
        navToggle.setAttribute("aria-expanded", String(expanded));
        const title = expanded ? "Свернуть меню" : "Развернуть меню";
        navToggle.setAttribute("aria-label", title);
        navToggle.title = title;
    }

    function closeMobileNavigation(restoreFocus = false) {
        delete root.dataset.mobileNav;
        syncNavigation();
        if (restoreFocus) navToggle.focus();
    }

    themeToggle.addEventListener("click", () => {
        root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light";
        remember("recruiter-theme", root.dataset.theme);
        syncTheme();
    });

    navToggle.addEventListener("click", () => {
        if (mobile.matches) {
            if (root.dataset.mobileNav === "open") {
                closeMobileNavigation();
            } else {
                root.dataset.mobileNav = "open";
                sidebar.querySelector("[aria-current], .nav-link").focus();
            }
        } else {
            root.dataset.nav = root.dataset.nav === "compact" ? "expanded" : "compact";
            remember("recruiter-nav", root.dataset.nav);
        }
        syncNavigation();
    });
    mobile.addEventListener("change", () => closeMobileNavigation());
    syncTheme();
    syncNavigation();

    let openMenu = null;

    function positionMenu() {
        if (!openMenu?.isConnected || !openMenu.open) return;
        const trigger = openMenu.querySelector("summary").getBoundingClientRect();
        const popup = openMenu.querySelector(".action-options");
        if (trigger.bottom < 0 || trigger.top > window.innerHeight) {
            openMenu.open = false;
            return;
        }
        const left = Math.max(8, Math.min(trigger.right - popup.offsetWidth, window.innerWidth - popup.offsetWidth - 8));
        const top = trigger.bottom + popup.offsetHeight + 8 > window.innerHeight
            ? Math.max(8, trigger.top - popup.offsetHeight - 4)
            : trigger.bottom + 4;
        popup.style.left = left + "px";
        popup.style.top = top + "px";
    }

    document.addEventListener("toggle", (event) => {
        const menu = event.target;
        if (menu instanceof HTMLElement && menu.matches(".action-menu")) {
            if (menu.open) {
                if (openMenu && openMenu !== menu) openMenu.open = false;
                openMenu = menu;
                positionMenu();
            } else if (openMenu === menu) {
                openMenu = null;
            }
        }
    }, true);
    window.addEventListener("resize", positionMenu);
    window.addEventListener("scroll", positionMenu, true);

    document.addEventListener("click", (event) => {
        if (mobile.matches && root.dataset.mobileNav === "open" &&
            !sidebar.contains(event.target) && !navToggle.contains(event.target)) {
            closeMobileNavigation();
        }
        if (openMenu && !openMenu.contains(event.target)) openMenu.open = false;
    });

    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape") return;
        if (openMenu?.open) {
            openMenu.querySelector("summary").focus();
            openMenu.open = false;
        } else if (root.dataset.mobileNav === "open") {
            closeMobileNavigation(true);
        }
    });

    for (const form of document.querySelectorAll("form[data-confirm]")) {
        form.addEventListener("submit", (event) => {
            if (!window.confirm(form.dataset.confirm)) event.preventDefault();
        });
    }

    for (const form of document.querySelectorAll("form[data-loading]")) {
        const indicator = document.getElementById(form.dataset.loading);
        const submit = form.querySelector('button[type="submit"]');
        form.addEventListener("submit", (event) => {
            if (event.defaultPrevented) return;
            submit.disabled = true;
            form.setAttribute("aria-busy", "true");
            indicator.hidden = false;
        });
        window.addEventListener("pageshow", (event) => {
            if (!event.persisted) return;
            submit.disabled = false;
            form.removeAttribute("aria-busy");
            indicator.hidden = true;
        });
    }

    for (const button of document.querySelectorAll("[data-dismiss-toast]")) {
        button.addEventListener("click", () => button.closest(".toast").remove());
    }
})();
