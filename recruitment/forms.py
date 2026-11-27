
from django import forms
from .ai_service import split_skills
from .models import Candidate, Vacancy
from .statuses import DEFAULT_STATUS, candidate_statuses


class CandidateForm(forms.ModelForm):
    status = forms.ChoiceField(
        label="Статус",
        initial=DEFAULT_STATUS,
        error_messages={
            "required": "Выберите статус кандидата.",
            "invalid_choice": "Выберите статус из списка.",
        },
    )

    def __init__(self, *args, status_session=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vacancy"].empty_label = "Выберите вакансию"
        choices = [(status, status) for status in candidate_statuses(status_session)]
        if self.instance.pk and not self.instance.status.strip():
            choices.insert(0, ("", "Выберите статус"))
        self.fields["status"].choices = choices
        if self.instance.pk:
            for name in ("name", "email", "position", "experience", "commercial_experience", "skills"):
                self.fields[name].widget.attrs["placeholder"] = "Не указано"
            if self.instance.vacancy_id is None:
                self.fields["vacancy"].help_text = "Не указано"

    class Meta:
        model = Candidate

        fields = [
            "name",
            "email",
            "position",
            "vacancy",
            "experience",
            "commercial_experience",
            "skills",
            "status"
        ]

        labels = {
            "name": "Имя кандидата",
            "email": "Электронная почта",
            "position": "Должность",
            "vacancy": "Вакансия",
            "experience": "Опыт работы (лет)",
            "commercial_experience": "Коммерческий опыт по резюме (лет)",
            "skills": "Навыки",
        }

class VacancyForm(forms.ModelForm):
    def clean_required_skills(self):
        skills = {}
        for skill in split_skills(self.cleaned_data["required_skills"]):
            skills.setdefault(skill.casefold(), skill)
        if not skills:
            raise forms.ValidationError("Введите хотя бы один обязательный навык.")
        return ", ".join(skills.values())

    class Meta:
        model = Vacancy

        fields = [
            "title",
            "description",
            "required_skills",
            "min_experience",
            "is_active"
        ]

        labels = {
            "title": "Название вакансии",
            "description": "Описание вакансии",
            "required_skills": "Требуемые навыки",
            "min_experience": "Минимальный опыт работы (лет)",
            "is_active": "Активная вакансия"
        }

