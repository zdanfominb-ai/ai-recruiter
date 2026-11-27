from datetime import timedelta
from itertools import chain

from django.contrib.auth.decorators import login_required
from django.db.models import Count
from django.db.models.functions import TruncDate
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_safe

from .interview_views import ACTIVE_STATUSES, visible_interviews
from .models import Candidate, CandidateAnalysis, ResumeBatchItem, Vacancy
from .statuses import DEFAULT_STATUS, STATUS_TONES
from .task_views import assigned_open_tasks


@login_required
@require_safe
def overview(request):
    if {"view", "q", "vacancy", "status"}.intersection(request.GET):
        return redirect(f"{reverse('dashboard')}?{request.GET.urlencode()}")

    period = 7 if request.GET.get("period") == "7" else 30
    today = timezone.localdate()
    first_day = today - timedelta(days=period - 1)
    status_counts = dict(Candidate.objects.order_by().values("status").annotate(
        total=Count("pk"),
    ).values_list("status", "total"))
    total_candidates = sum(status_counts.values())
    distribution = [
        {"name": status or "Без статуса", "tone": status, "count": status_counts.get(status, 0)}
        for status in dict.fromkeys((*STATUS_TONES, *sorted(status_counts)))
    ]
    # Only batch import currently records the receipt of each document.
    daily_counts = dict(
        ResumeBatchItem.objects.filter(batch__created_at__date__range=(first_day, today))
        .annotate(day=TruncDate("batch__created_at"))
        .order_by().values("day").annotate(total=Count("pk")).values_list("day", "total")
    )
    trend = [
        {"day": first_day + timedelta(days=offset),
         "count": daily_counts.get(first_day + timedelta(days=offset), 0)}
        for offset in range(period)
    ]

    candidates = list(Candidate.objects.select_related("vacancy").only(
        "name", "created_at", "vacancy__title",
    ).order_by("-created_at", "-pk")[:5])
    vacancies = list(Vacancy.objects.only("title", "created_at").order_by("-created_at", "-pk")[:5])
    analyses = list(CandidateAnalysis.objects.select_related("candidate").only(
        "candidate__name", "vacancy_title", "created_at",
    ).order_by("-created_at", "-pk")[:5])
    activity = sorted(chain(
        ((row.created_at, "Добавлен кандидат", str(row), reverse("edit_candidate", args=[row.pk])) for row in candidates),
        ((row.created_at, "Создана вакансия", row.title, reverse("edit_vacancy", args=[row.pk])) for row in vacancies),
        ((row.created_at, "Сохранён ИИ-анализ", str(row.candidate),
          reverse("candidate_analysis", args=[row.candidate_id])) for row in analyses),
    ), key=lambda event: event[0], reverse=True)[:5]
    upcoming = visible_interviews(request.user).filter(
        status__in=ACTIVE_STATUSES, starts_at__gte=timezone.now(),
    ).select_related("candidate", "vacancy")

    return render(request, "recruitment/overview.html", {
        "total_candidates": total_candidates,
        "new_candidates": status_counts.get(DEFAULT_STATUS, 0),
        "active_vacancies": Vacancy.objects.filter(is_active=True).count(),
        "distribution": distribution,
        "period": period,
        "trend": trend,
        "trend_max": max(daily_counts.values(), default=1),
        "trend_total": sum(daily_counts.values()),
        "recent_candidates": candidates,
        "recent_analyses": analyses,
        "activity": activity,
        "scheduled_interviews": upcoming.count(),
        "upcoming_interviews": upcoming[:5],
        "upcoming_tasks": assigned_open_tasks(request.user).filter(due_date__gte=today)[:5],
    })
