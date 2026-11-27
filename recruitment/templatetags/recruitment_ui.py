from django import template

from recruitment.ai_service import split_skills
from recruitment.statuses import status_tone


register = template.Library()


@register.filter
def skill_labels(value):
    return list(split_skills(value))


@register.filter
def initials(value):
    return "".join(word[:1] for word in value.split()[:2]).upper() or "?"


register.filter("status_tone", status_tone)


@register.filter
def experience_label(value):
    return f"{value} г." if value is not None and value != "" else "Не указано"


@register.filter
def report_sections(entry):
    headings = {
        "Соответствие требованиям",
        "Пробелы по указанным требованиям",
        "Уточнение по стажу",
        "Технические вопросы для собеседования",
    }
    quoted_lines = getattr(entry, "report_lines", [])
    lines = quoted_lines or [{"text": line, "quotes": []} for line in entry.result.splitlines()]
    if not quoted_lines and not any(line["text"] in headings for line in lines):
        return []
    sections = [{"heading": "", "lines": []}]
    for line in lines:
        if line["text"] in headings:
            sections.append({"heading": line["text"], "lines": []})
        elif line["text"] or line["quotes"]:
            sections[-1]["lines"].append(line)
    return [section for section in sections if section["heading"] or section["lines"]]
