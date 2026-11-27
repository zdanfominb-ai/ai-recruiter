
import re
from pathlib import Path

from pypdf import PdfReader
from docx import Document
from docx.text.paragraph import Paragraph


MAX_RESUME_SIZE = 10 * 1024 * 1024


def validate_resume_file(uploaded_file):
    extension = Path(uploaded_file.name).suffix.lower()
    if extension not in (".pdf", ".docx"):
        raise ValueError("Поддерживаются только PDF и DOCX.")
    if uploaded_file.size > MAX_RESUME_SIZE:
        raise ValueError("Размер файла превышает 10 МБ.")
    if not uploaded_file.size:
        raise ValueError("Файл пуст.")
    return extension


def commercial_experience_evidence(text):
    amounts = {
        int(match[1]): match[0]
        for match in re.finditer(
            r"\b(?:общий\s+)?коммерческий\s+(?:опыт|стаж)\s*"
            r"(?:составляет\s+|[—–:-]\s*)?(\d{1,3})\s*(?:год(?:а)?|лет)\b"
            r"(?!\s*(?:и\s+)?\d)",
            text,
            re.IGNORECASE,
        )
    }
    if len(amounts) == 1:
        years, quote = amounts.popitem()
        return {"years": years, "quote": quote}
    return {}


def declared_commercial_experience(text):
    return commercial_experience_evidence(text).get("years")


def resume_evidence(text, parsed):
    plans = {}
    for match in re.finditer(
        r"\b(?:планирую\s+изучить|хочу\s+изучить|(?:i\s+)?plan\s+to\s+learn)"
        r"\s+([^.!?\r\n;]+)",
        text,
        re.IGNORECASE,
    ):
        for label in re.split(r",|\s+(?:и|and)\s+", match[1], flags=re.IGNORECASE):
            key = " ".join(label.split()).casefold()
            if key:
                plans.setdefault(key, match[0])
    return {
        "commercial": commercial_experience_evidence(text),
        "experience": {
            "years": parsed.get("experience"),
            "quotes": [period for period in parsed.get("work_periods", []) if period in text],
        },
        "skills": {
            skill: quote for skill, quote in parsed.get("skill_quotes", {}).items() if quote in text
        },
        "plans": plans,
    }


def _document_lines(container):
    for block in container.iter_inner_content():
        if isinstance(block, Paragraph):
            yield block.text
        else:
            for row in block.rows:
                cells = {cell._tc: cell for cell in row.cells}
                for cell in cells.values():
                    yield from _document_lines(cell)


def extract_resume_text(uploaded_file):

    extension = validate_resume_file(uploaded_file)

    if extension == ".pdf":

        reader = PdfReader(uploaded_file)

        if reader.is_encrypted:
            raise ValueError("PDF защищен паролем.")

        text = "\n".join(
            page.extract_text(extraction_mode="layout") or page.extract_text() or ""
            for page in reader.pages
        )

    elif extension == ".docx":

        document = Document(uploaded_file)

        text = "\n".join(_document_lines(document))

    text = "\n".join(
        (re.sub(r"[^\S\n]+", " ", line) if extension == ".pdf" else line).strip()
        for line in text.splitlines()
        if line.strip()
    )

    if not text:
        raise ValueError(
            "Не удалось извлечь текст из документа."
        )

    return text
