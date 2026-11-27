from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from .models import RecruiterTask


class RecruiterTaskForm(forms.ModelForm):
    class Meta:
        model = RecruiterTask
        fields = ("title", "description", "due_date", "priority", "status", "candidate", "vacancy", "assignee")
        widgets = {"due_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})}
        labels = {
            "title": "Название", "description": "Описание", "due_date": "Срок выполнения",
            "priority": "Приоритет", "status": "Статус", "candidate": "Кандидат",
            "vacancy": "Вакансия", "assignee": "Ответственный",
        }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        users = get_user_model().objects.filter(Q(is_active=True) | Q(pk=self.instance.assignee_id))
        self.fields["assignee"].queryset = users.order_by("username")
        if self.instance._state.adding:
            if self.initial.get("assignee") is None:
                self.initial["assignee"] = user.pk
        elif self.instance.creator_id != user.pk and not user.is_superuser:
            self.fields["assignee"].disabled = True
        self.fields["candidate"].queryset = self.fields["candidate"].queryset.order_by("name", "pk")
        self.fields["vacancy"].queryset = self.fields["vacancy"].queryset.order_by("title", "pk")
