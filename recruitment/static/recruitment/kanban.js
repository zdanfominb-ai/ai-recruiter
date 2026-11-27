function initCandidateKanban() {
    const board = document.getElementById("kanban-board");
    if (!board) return;
    const columns = [...board.querySelectorAll(".kanban-column")];
    const getColumn = status => columns.find(column => column.dataset.status === status);
    const directoryCount = document.getElementById("directory-count");
    const interviewCount = document.getElementById("interview-count");
    const token = document.querySelector('#kanban-csrf [name="csrfmiddlewaretoken"]')?.value;
    if (!token) return;

    let draggedCard = null;
    let dropTarget = null;

    function notify(message, error = false) {
        const announcements = document.getElementById(error ? "kanban-error" : "kanban-announcement");
        announcements.textContent = message;
        const container = document.querySelector(".toasts:not(#kanban-notifications)") ||
            document.getElementById("kanban-notifications");
        const toast = document.createElement("div");
        toast.className = error ? "toast kanban-feedback is-error" : "toast kanban-feedback";
        const text = document.createElement("span");
        text.textContent = message;
        const dismiss = document.createElement("button");
        dismiss.type = "button";
        dismiss.className = "icon-button";
        dismiss.textContent = "×";
        dismiss.setAttribute("aria-label", "Закрыть уведомление");
        dismiss.addEventListener("click", () => toast.remove());
        toast.append(text, dismiss);
        container.append(toast);
        if (!error) window.setTimeout(() => toast.remove(), 5000);
    }

    function updateCounts() {
        let total = 0;
        for (const column of columns) {
            const count = column.querySelector(".kanban-cards").childElementCount;
            const counter = column.querySelector("[data-column-count]");
            counter.textContent = count;
            counter.setAttribute("aria-label", "Кандидатов: " + count);
            column.querySelector(".kanban-empty").hidden = count > 0;
            total += count;
        }
        directoryCount.textContent = total;
        const empty = document.getElementById("kanban-empty-filter");
        if (empty) empty.hidden = total > 0;
    }

    function clearDropTarget() {
        dropTarget?.classList.remove("is-drop-target");
        dropTarget = null;
    }

    function refreshMoveButton(card) {
        const form = card.querySelector(".kanban-move");
        const destination = getColumn(form.querySelector("select").value);
        form.querySelector('button[type="submit"]').disabled = card.hasAttribute("aria-busy") ||
            !destination?.dataset.status || destination === card.closest(".kanban-column");
    }

    function setMovePending(card, pending) {
        card.querySelector(".kanban-move select").disabled = pending;
        card.querySelector(".kanban-grip").draggable = !pending;
        if (pending) card.setAttribute("aria-busy", "true");
        else card.removeAttribute("aria-busy");
        refreshMoveButton(card);
    }

    async function move(card, destination) {
        const source = card.closest(".kanban-column");
        if (!destination || !destination.dataset.status || source === destination ||
            card.hasAttribute("aria-busy")) return;

        const previousStatus = source.dataset.status;
        const status = destination.dataset.status;
        const origin = card.parentElement;
        const next = card.nextElementSibling;
        const form = card.querySelector(".kanban-move");
        const select = form.querySelector("select");
        const restoreFocus = form.contains(document.activeElement);
        const name = card.querySelector(".person-name").textContent.trim();
        select.value = status;
        setMovePending(card, true);
        board.dispatchEvent(new Event("candidate-kanban:busy", {bubbles: true}));
        destination.querySelector(".kanban-cards").append(card);
        updateCounts();

        let message = "Не удалось сохранить статус. Попробуйте ещё раз.";
        try {
            let response;
            try {
                response = await fetch(card.dataset.statusUrl, {
                    method: "POST",
                    headers: {"Content-Type": "application/json", "X-CSRFToken": token},
                    body: JSON.stringify({status, previous_status: previousStatus}),
                });
            } catch {
                message = "Не удалось связаться с сервером. Проверьте подключение и повторите попытку.";
                throw Error(message);
            }
            if (response.redirected) {
                message = "Сессия завершилась. Войдите снова и повторите попытку.";
                throw Error(message);
            }
            const data = response.headers.get("content-type")?.includes("application/json")
                ? await response.json() : {};
            if (!response.ok || data.status !== status) {
                message = data.error || (response.status === 403
                    ? "Не удалось подтвердить запрос. Обновите страницу и повторите попытку." : message);
                throw Error(message);
            }
            const interviewing = "Собеседование";
            const delta = Number(status === interviewing) - Number(previousStatus === interviewing);
            if (delta) interviewCount.textContent = Math.max(0, Number(interviewCount.textContent) + delta);
            const outsideFilter = board.dataset.statusFilter && status !== board.dataset.statusFilter;
            if (outsideFilter) {
                card.remove();
                if (restoreFocus) board.focus();
            } else {
                setMovePending(card, false);
                if (restoreFocus) select.focus();
            }
            notify(name + " → " + status);
        } catch {
            origin.insertBefore(card, next?.parentElement === origin ? next : null);
            select.value = previousStatus;
            setMovePending(card, false);
            if (restoreFocus) select.focus();
            notify(message, true);
        }
        updateCounts();
        board.dispatchEvent(new Event("candidate-kanban:idle", {bubbles: true}));
    }

    for (const card of board.querySelectorAll(".kanban-card[data-status-url]")) {
        const form = card.querySelector(".kanban-move");
        const select = form.querySelector("select");
        const grip = card.querySelector(".kanban-grip");
        form.hidden = false;
        setMovePending(card, false);
        select.addEventListener("input", () => refreshMoveButton(card));
        select.addEventListener("change", () => refreshMoveButton(card));
        form.addEventListener("submit", event => {
            event.preventDefault();
            move(card, getColumn(select.value));
        });
        grip.addEventListener("dragstart", event => {
            if (card.hasAttribute("aria-busy")) {
                event.preventDefault();
                return;
            }
            event.dataTransfer.effectAllowed = "move";
            event.dataTransfer.setData("text/plain", card.dataset.statusUrl);
            draggedCard = card;
            card.classList.add("is-dragging");
            board.dispatchEvent(new Event("candidate-kanban:busy", {bubbles: true}));
        });
        grip.addEventListener("dragend", () => {
            card.classList.remove("is-dragging");
            draggedCard = null;
            clearDropTarget();
            board.dispatchEvent(new Event("candidate-kanban:idle", {bubbles: true}));
        });
    }

    for (const column of columns) {
        column.addEventListener("dragover", event => {
            if (!draggedCard || !column.dataset.status || draggedCard.closest(".kanban-column") === column) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "move";
            if (dropTarget !== column) clearDropTarget();
            dropTarget = column;
            column.classList.add("is-drop-target");
        });
        column.addEventListener("dragleave", event => {
            if (dropTarget === column && !column.contains(event.relatedTarget)) clearDropTarget();
        });
        column.addEventListener("drop", event => {
            if (!draggedCard) return;
            event.preventDefault();
            const card = draggedCard;
            draggedCard = null;
            card.classList.remove("is-dragging");
            clearDropTarget();
            move(card, column);
            board.dispatchEvent(new Event("candidate-kanban:idle", {bubbles: true}));
        });
    }

    board.addEventListener("dragover", event => {
        if (!draggedCard || board.scrollWidth <= board.clientWidth) return;
        const rect = board.getBoundingClientRect();
        if (event.clientX < rect.left + 36) board.scrollLeft -= 18;
        if (event.clientX > rect.right - 36) board.scrollLeft += 18;
    });
}

initCandidateKanban();
document.addEventListener("candidate-results:updated", initCandidateKanban);
