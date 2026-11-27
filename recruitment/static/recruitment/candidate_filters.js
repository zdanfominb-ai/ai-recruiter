(() => {
    const form = document.getElementById("candidate-filters");
    const search = form.elements.q;
    const filters = [form.elements.vacancy, form.elements.status];
    const reset = document.getElementById("candidate-reset");
    const count = document.getElementById("directory-count");
    const error = document.getElementById("candidate-filter-error");
    const viewLinks = [...document.querySelectorAll("[data-candidate-view]")];
    let results = document.getElementById("candidate-results");
    let timer = null;
    let request = null;
    let applied = filterURL().href;

    function filterURL(mode = form.elements.view.value) {
        const url = new URL(form.action);
        url.searchParams.set("view", mode);
        for (const field of [search, ...filters]) {
            const value = field === search ? field.value.trim() : field.value;
            if (value) url.searchParams.set(field.name, value);
        }
        return url;
    }

    function syncViewLinks() {
        for (const link of viewLinks) link.href = filterURL(link.dataset.candidateView);
    }

    function kanbanBusy() {
        return results.querySelector('.kanban-card.is-dragging, .kanban-card[aria-busy="true"]');
    }

    function cancelRequest() {
        request?.abort();
        request = null;
        results.removeAttribute("aria-busy");
    }

    async function refresh() {
        timer = null;
        const url = filterURL();
        if (url.href === applied || kanbanBusy()) return;
        const controller = new AbortController();
        request = controller;
        results.setAttribute("aria-busy", "true");
        try {
            const response = await fetch(url, {
                headers: {"X-Candidate-Results": "1"},
                signal: controller.signal,
                cache: "no-store",
            });
            if (request !== controller) return;
            if (response.redirected) {
                error.textContent = "Сессия завершилась. Обновите страницу и войдите снова.";
                error.hidden = false;
                return;
            }
            if (!response.ok) throw Error("Filter request failed");
            const html = await response.text();
            if (request !== controller || kanbanBusy()) return;
            const fragment = new DOMParser().parseFromString(html, "text/html");
            const next = fragment.getElementById("candidate-results");
            if (!next) throw Error("Missing candidate results");

            const scrollLeft = results.querySelector("#kanban-board")?.scrollLeft;
            results.replaceWith(next);
            results = next;
            const board = results.querySelector("#kanban-board");
            if (board && scrollLeft) board.scrollLeft = scrollLeft;
            count.textContent = results.dataset.count;
            applied = url.href;
            window.history.replaceState(null, "", url);
            document.dispatchEvent(new Event("candidate-results:updated"));
        } catch (exception) {
            if (exception.name !== "AbortError" && request === controller) {
                error.textContent = "Не удалось обновить список кандидатов. Повторите поиск.";
                error.hidden = false;
            }
        } finally {
            if (request === controller) {
                request = null;
                results.removeAttribute("aria-busy");
            }
        }
    }

    function schedule(delay = 0) {
        window.clearTimeout(timer);
        timer = null;
        cancelRequest();
        error.hidden = true;
        syncViewLinks();
        if (delay) timer = window.setTimeout(refresh, delay);
        else refresh();
    }

    search.addEventListener("input", event => {
        if (!event.isComposing) schedule(search.value.trim() ? 300 : 0);
    });
    search.addEventListener("compositionend", () => schedule(search.value.trim() ? 300 : 0));
    for (const select of filters) select.addEventListener("change", () => schedule());
    form.addEventListener("submit", event => {
        event.preventDefault();
        schedule();
    });
    reset.addEventListener("click", event => {
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        search.value = "";
        for (const select of filters) select.value = "";
        schedule();
        search.focus();
    });
    document.addEventListener("candidate-kanban:busy", cancelRequest);
    document.addEventListener("candidate-kanban:idle", () => {
        if (timer === null && !request) refresh();
    });
})();
