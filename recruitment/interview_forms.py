from datetime import timedelta

from django import forms
from django.utils import timezone

from .models import Interview


class InterviewForm(forms.ModelForm):
    starts_at = forms.DateTimeField(
        label="Дата и время (Москва)",
        widget=forms.DateTimeInput(format="%Y-%m-%dT%H:%M", attrs={"type": "datetime-local"}),
    )
    duration = forms.IntegerField(label="Продолжительность в минутах", min_value=1, max_value=480)
    allow_overlap = forms.BooleanField(label="Сохранить, несмотря на пересечение", required=False)

    class Meta:
        model = Interview
        fields = ("candidate", "vacancy", "starts_at", "duration", "format", "location", "comments", "result", "status")
        labels = {
            "candidate": "Кандидат", "vacancy": "Вакансия", "format": "Формат",
            "location": "Адрес или ссылка", "comments": "Комментарии",
            "result": "Результат собеседования", "status": "Статус встречи",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["candidate"].queryset = self.fields["candidate"].queryset.order_by("name", "pk")
        self.fields["vacancy"].queryset = self.fields["vacancy"].queryset.order_by("title", "pk")
        if self.instance._state.adding or self.instance.candidate_id:
            self.fields["candidate"].required = True
        if self.instance._state.adding or self.instance.vacancy_id:
            self.fields["vacancy"].required = True

    def clean(self):
        data = super().clean()
        start = data.get("starts_at")
        if start is None:
            return data
        if not 2000 <= start.year <= 9998:
            self.add_error("starts_at", "Дата вне допустимого диапазона.")
            return data
        status = data.get("status")
        if status in (Interview.Status.SCHEDULED, Interview.Status.RESCHEDULED):
            if start < timezone.now() and (self.instance._state.adding or "starts_at" in self.changed_data):
                self.add_error("starts_at", "Выберите время в будущем.")
        elif status == Interview.Status.COMPLETED and start > timezone.now():
            self.add_error("status", "Будущую встречу нельзя отметить как проведённую.")
        return data

    def proposed_end(self):
        return self.cleaned_data["starts_at"] + timedelta(minutes=self.cleaned_data["duration"])
