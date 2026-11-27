(() => {
    const input = document.getElementById("resume-file");
    if (!input) return;

    const zone = document.getElementById("drop-zone");
    const list = document.getElementById("selected-files");
    const count = document.getElementById("selected-count");
    const fileTemplate = document.getElementById("selected-file-template");
    const submit = document.getElementById("upload-submit");
    const validation = document.getElementById("upload-error");
    const formatSize = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
    const maxSize = 10 * 1024 * 1024;
    const maxFiles = 20;
    let files = [...input.files];

    function render(error = "") {
        const transfer = new DataTransfer();
        for (const file of files) transfer.items.add(file);
        input.files = transfer.files;
        validation.textContent = error;
        validation.hidden = !error;
        if (error) input.setAttribute("aria-invalid", "true");
        else input.removeAttribute("aria-invalid");
        submit.disabled = !files.length;
        count.textContent = "Выбрано файлов: " + files.length + " из " + maxFiles;
        count.hidden = !files.length;
        list.replaceChildren();
        for (const [index, file] of files.entries()) {
            const row = fileTemplate.content.firstElementChild.cloneNode(true);
            row.querySelector("[data-file-name]").textContent = file.name;
            row.querySelector("[data-file-size]").textContent = file.size >= 1024 * 1024
                ? formatSize.format(file.size / (1024 * 1024)) + " МБ"
                : formatSize.format(file.size / 1024) + " КБ";
            const remove = row.querySelector("[data-remove-file]");
            remove.setAttribute("aria-label", "Удалить файл " + file.name);
            remove.addEventListener("click", () => {
                files.splice(index, 1);
                render();
                const buttons = list.querySelectorAll("[data-remove-file]");
                (buttons[Math.min(index, buttons.length - 1)] || input).focus();
            });
            list.append(row);
        }
    }

    function addFiles(selected) {
        const errors = new Set();
        for (const file of selected) {
            if (!/\.(pdf|docx)$/i.test(file.name)) {
                errors.add(file.name + ": выберите PDF или DOCX.");
            } else if (!file.size || file.size > maxSize) {
                errors.add(file.name + ": размер должен быть больше нуля и не превышать 10 МБ.");
            } else if (files.length >= maxFiles) {
                errors.add("За один раз можно загрузить до 20 файлов.");
            } else {
                files.push(file);
            }
        }
        render([...errors].join(" "));
    }

    input.addEventListener("change", () => addFiles([...input.files]));
    window.addEventListener("pageshow", () => render());
    zone.addEventListener("dragover", event => {
        event.preventDefault();
        zone.classList.add("dragover");
    });
    zone.addEventListener("dragleave", event => {
        if (!zone.contains(event.relatedTarget)) zone.classList.remove("dragover");
    });
    zone.addEventListener("drop", event => {
        event.preventDefault();
        zone.classList.remove("dragover");
        addFiles([...event.dataTransfer.files]);
    });
    render();
})();
