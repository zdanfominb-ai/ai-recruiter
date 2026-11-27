
from django.contrib import admin
from .models import Candidate, Vacancy, CandidateAnalysis


@admin.register(Candidate)
class CandidateAdmin(admin.ModelAdmin):
    list_display = ("name", "position", "experience", "status", "vacancy")
    search_fields = ("name", "position", "skills")
    list_filter = ("status", "position", "vacancy")


@admin.register(Vacancy)
class VacancyAdmin(admin.ModelAdmin):
    list_display = ("title", "min_experience", "is_active", "created_at")
    search_fields = ("title", "required_skills")
    list_filter = ("is_active",)


@admin.register(CandidateAnalysis)
class CandidateAnalysisAdmin(admin.ModelAdmin):
    list_display = ("candidate", "vacancy_title", "created_at")
    readonly_fields = ("candidate", "vacancy_title", "snapshot", "result", "created_at")
    def has_add_permission(self, request):
        return False
