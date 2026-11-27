(() => {
    const root = document.documentElement;
    root.classList.add("js");
    try {
        if (localStorage.getItem("recruiter-theme") === "light") {
            root.dataset.theme = "light";
        }
        if (localStorage.getItem("recruiter-nav") === "compact") {
            root.dataset.nav = "compact";
        }
    } catch {
        // The interface still works if browser storage is unavailable.
    }
})();
