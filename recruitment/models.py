
import uuid

from django.conf import settings
from django.db import models

from .statuses import DEFAULT_STATUS


class Candidate(models.Model):
    name = models.CharField(max_length=150, blank=True)
    email = models.EmailField(blank=True)
    position = models.CharField(max_length=150, blank=True)

    vacancy = models.ForeignKey(
        "Vacancy",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="candidates"
    )

    experience = models.PositiveIntegerField(null=True, blank=True)
    commercial_experience = models.PositiveIntegerField(null=True, blank=True)
    resume_evidence = models.JSONField(default=dict, blank=True, editable=False)
    skills = models.TextField(blank=True)
    status = models.CharField(max_length=50, default=DEFAULT_STATUS)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name or "Не указано"

class Vacancy(models.Model):
    title = models.CharField(max_length=150)
    description = models.TextField()
    required_skills = models.TextField()
    min_experience = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


class CandidateAnalysis(models.Model):
    candidate = models.ForeignKey(Candidate, on_delete=models.CASCADE, related_name="analyses")
    vacancy_title = models.CharField(max_length=150)
    snapshot = models.JSONField(default=dict)
    result = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.vacancy_title} — {self.created_at}"


class ResumeBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)


class ResumeBatchItem(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "В очереди"
        PROCESSING = "processing", "Обрабатывается"
        SUCCESS = "success", "Успешно"
        DUPLICATE = "duplicate", "Дубликат"
        ERROR = "error", "Ошибка"

    batch = models.ForeignKey(ResumeBatch, on_delete=models.CASCADE, related_name="items")
    filename = models.CharField(max_length=255)
    size = models.PositiveIntegerField()
    content = models.BinaryField(null=True)
    fingerprint = models.CharField(max_length=64, blank=True, db_index=True)
    state = models.CharField(max_length=12, choices=State.choices, default=State.QUEUED)
    started_at = models.DateTimeField(null=True)
    message = models.TextField(blank=True)
    candidate = models.ForeignKey(Candidate, null=True, on_delete=models.SET_NULL)
    duplicate_ids = models.JSONField(default=list)

    class Meta:
        ordering = ["pk"]


class Interview(models.Model):
    class Status(models.TextChoices):
        SCHEDULED = "scheduled", "Запланировано"
        COMPLETED = "completed", "Проведено"
        RESCHEDULED = "rescheduled", "Перенесено"
        CANCELLED = "cancelled", "Отменено"

    class Format(models.TextChoices):
        ONLINE = "online", "Онлайн"
        IN_PERSON = "in_person", "Очно"
        PHONE = "phone", "Телефон"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    candidate = models.ForeignKey(Candidate, null=True, on_delete=models.SET_NULL)
    vacancy = models.ForeignKey(Vacancy, null=True, on_delete=models.SET_NULL)
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField()
    duration = models.PositiveSmallIntegerField(default=60)
    format = models.CharField(max_length=12, choices=Format.choices)
    location = models.CharField(max_length=500, blank=True)
    comments = models.TextField(blank=True)
    result = models.TextField(blank=True)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.SCHEDULED)
    questions = models.JSONField(default=list, blank=True, editable=False)

    class Meta:
        ordering = ["starts_at", "pk"]
        constraints = [
            models.CheckConstraint(condition=models.Q(ends_at__gt=models.F("starts_at")), name="interview_positive_slot"),
            models.CheckConstraint(condition=models.Q(duration__gte=1, duration__lte=480), name="interview_duration_range"),
        ]


class RecruiterTask(models.Model):
    class Priority(models.IntegerChoices):
        LOW = 1, "Низкий"
        NORMAL = 2, "Обычный"
        HIGH = 3, "Высокий"
        URGENT = 4, "Срочный"

    class Status(models.TextChoices):
        TODO = "todo", "К выполнению"
        IN_PROGRESS = "in_progress", "В процессе"
        DONE = "done", "Выполнено"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True)
    due_date = models.DateField()
    priority = models.PositiveSmallIntegerField(choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.TODO)
    candidate = models.ForeignKey(Candidate, null=True, blank=True, on_delete=models.SET_NULL)
    vacancy = models.ForeignKey(Vacancy, null=True, blank=True, on_delete=models.SET_NULL)
    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_recruiter_tasks")
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assigned_recruiter_tasks")

    class Meta:
        ordering = ["due_date", "-priority", "pk"]
        indexes = [models.Index(fields=["assignee", "status", "due_date"], name="task_assignee_status_due_idx")]
