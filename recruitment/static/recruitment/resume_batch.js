(() => {
    const batch = document.getElementById("resume-batch");
    const token = document.querySelector('#batch-csrf [name="csrfmiddlewaretoken"]').value;
    const progress = document.getElementById("batch-progress");
    const label = document.getElementById("batch-progress-label");
    const summary = document.getElementById("batch-summary");
    const totals = document.getElementById("batch-totals");
    const retry = document.getElementById("batch-continue");
    const errorBox = document.getElementById("batch-error");
    const rows = new Map([...batch.querySelectorAll("[data-item-id]")].map(row => [Number(row.dataset.itemId), row]));
    let report = JSON.parse(document.getElementById("batch-initial-state").textContent);
    let running = false;

    function render(next) {
        const previousItems = new Map(report.items.map(item => [item.id, item]));
        if (report.processed !== next.processed) {
            label.textContent = "Обработано " + next.processed + " из " + next.total + " резюме";
            progress.value = next.processed;
        }
        for (const item of next.items) {
            if (JSON.stringify(previousItems.get(item.id)) === JSON.stringify(item)) continue;
            const row = rows.get(item.id);
            const status = row.querySelector("[data-item-status]");
            status.dataset.state = item.state;
            status.textContent = item.label;
            const message = row.querySelector("[data-item-message]");
            message.textContent = item.message;
            message.hidden = !item.message;
            const links = row.querySelector("[data-item-links]");
            links.replaceChildren(...item.links.map(link => {
                const anchor = document.createElement("a");
                anchor.href = link.url;
                anchor.textContent = "Открыть карточку № " + link.id;
                return anchor;
            }));
        }
        totals.textContent = "Добавлено: " + next.counts.success + " · Дубликаты: " + next.counts.duplicate +
            " · Ошибки: " + next.counts.error;
        summary.hidden = !next.finished;
        report = next;
    }

    async function request(method) {
        let response;
        try {
            response = await fetch(batch.dataset.stateUrl, {
                method,
                cache: "no-store",
                headers: method === "POST" ? { "X-CSRFToken": token } : {},
            });
        } catch {
            throw Error("Связь прервана. Повторите попытку.");
        }
        if (response.redirected || response.status === 403) {
            throw Error("Не удалось подтвердить сессию. Обновите страницу и войдите снова.");
        }
        if (!response.ok || !response.headers.get("content-type")?.includes("application/json")) {
            throw Error("Не удалось продолжить обработку. Попробуйте ещё раз.");
        }
        return response.json();
    }

    async function advance() {
        let waiting = true;
        let polling = false;
        const timer = window.setInterval(async () => {
            if (polling) return;
            polling = true;
            try {
                const snapshot = await request("GET");
                if (waiting) render(snapshot);
            } catch {
                // The POST response determines whether processing can continue.
            } finally {
                polling = false;
            }
        }, 650);
        try {
            return await request("POST");
        } finally {
            waiting = false;
            window.clearInterval(timer);
        }
    }

    async function run() {
        if (running || report.finished) return;
        running = true;
        errorBox.hidden = true;
        retry.hidden = true;
        try {
            render(await request("GET"));
            while (!report.finished) {
                if (report.active) {
                    await new Promise(resolve => window.setTimeout(resolve, 650));
                    render(await request("GET"));
                } else {
                    render(await advance());
                }
            }
        } catch (error) {
            errorBox.textContent = error.message || "Связь прервана. Повторите попытку.";
            errorBox.hidden = false;
            retry.hidden = false;
        } finally {
            running = false;
        }
    }

    retry.addEventListener("click", run);
    run();
})();
