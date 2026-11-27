DEFAULT_STATUS = "Новый"
REVIEW_STATUS = "На рассмотрении"
LEGACY_HIRED_STATUS = "Нанят"

STATUS_TONES = {
    DEFAULT_STATUS: "accent",
    REVIEW_STATUS: "warning",
    "Собеседование": "info",
    "Оффер": "accent",
    "Принят": "success",
    "Отказ": "danger",
}

_TONES_BY_NAME = {name.casefold(): tone for name, tone in STATUS_TONES.items()}
_TONES_BY_NAME[LEGACY_HIRED_STATUS.casefold()] = STATUS_TONES["Принят"]


def candidate_statuses(session=None):
    from .models import Candidate

    saved = Candidate.objects.exclude(status="").order_by("status").values_list(
        "status", flat=True,
    ).distinct()
    remembered = session.get("candidate_board_statuses", []) if session is not None else []
    remembered = (status for status in remembered if status != LEGACY_HIRED_STATUS)
    return list(dict.fromkeys(
        status for status in (*STATUS_TONES, *saved, *remembered) if status.strip()
    ))


def status_tone(value):
    return _TONES_BY_NAME.get(value.strip().casefold(), "neutral")
