(() => {
    const storedSkills = document.getElementById("id_required_skills");
    const editor = document.getElementById("skill-editor-template").content.firstElementChild.cloneNode(true);
    const input = editor.querySelector("input");
    const tags = editor.querySelector(".skill-tags");
    const skills = new Map();
    const separator = /[,;\r\n]/;

    input.id = storedSkills.id;
    input.setAttribute("aria-describedby", [
        "skill-entry-help", storedSkills.getAttribute("aria-describedby")
    ].filter(Boolean).join(" "));
    if (storedSkills.hasAttribute("aria-invalid")) {
        input.setAttribute("aria-invalid", "true");
    }
    storedSkills.removeAttribute("id");
    storedSkills.hidden = true;
    storedSkills.required = false;
    storedSkills.after(editor);

    function syncSkills() {
        storedSkills.value = Array.from(skills.values()).join(", ");
    }

    function addSkills(value) {
        for (const item of value.split(separator)) {
            const skill = item.trim().replace(/\s+/g, " ");
            const key = skill.toLowerCase();
            if (!skill || skills.has(key)) continue;

            skills.set(key, skill);
            const tag = document.createElement("span");
            tag.className = "skill-tag";
            tag.textContent = skill;

            const remove = document.createElement("button");
            remove.type = "button";
            remove.textContent = "×";
            remove.setAttribute("aria-label", "Удалить навык " + skill);
            remove.addEventListener("click", () => {
                skills.delete(key);
                tag.remove();
                syncSkills();
                input.focus();
            });
            tag.append(remove);
            tags.append(tag);
        }
        syncSkills();
    }

    function commitInput() {
        addSkills(input.value);
        input.value = "";
    }

    addSkills(storedSkills.value);
    input.addEventListener("keydown", (event) => {
        if (event.key === "Enter" && !event.isComposing) {
            event.preventDefault();
            commitInput();
        }
    });
    input.addEventListener("input", (event) => {
        if (!event.isComposing && separator.test(input.value)) commitInput();
    });
    input.addEventListener("paste", (event) => {
        const pasted = event.clipboardData?.getData("text") ?? "";
        if (separator.test(pasted)) {
            event.preventDefault();
            const before = input.value.slice(0, input.selectionStart);
            const after = input.value.slice(input.selectionEnd);
            addSkills(before + pasted + after);
            input.value = "";
        }
    });
    storedSkills.form.addEventListener("submit", commitInput);
})();
