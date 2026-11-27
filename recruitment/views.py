import json
from uuid import uuid4

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Max
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from .ai_service import analysis_quotes, analyze_candidate, compare_requirements, parse_resume
from .forms import CandidateForm, VacancyForm
from .models import Candidate, CandidateAnalysis, Vacancy
from .resume_service import extract_resume_text, resume_evidence
from .statuses import DEFAULT_STATUS, candidate_statuses
from .vacancy_overview import explain_vacancies, vacancy_overview


def matching_candidate_emails(email):
    normalized = email.strip().casefold()
    if not normalized:
        return []
    return [
        candidate
        for candidate in Candidate.objects.exclude(email="").only("name", "email").order_by("pk").iterator()
        if candidate.email.strip().casefold() == normalized
    ]


def save_candidate_if_new(form, evidence=None):
    with transaction.atomic():
        matches = matching_candidate_emails(form.cleaned_data["email"])
        if matches:
            return None, matches
        candidate = form.save(commit=False)
        if evidence is not None:
            candidate.resume_evidence = evidence
        candidate.save()
    return candidate, []


@login_required
@vary_on_headers("X-Candidate-Results")
def dashboard(request):
    all_candidates = Candidate.objects.all()
    view_mode = request.session.get("candidate_view", "table")
    requested_view = request.GET.get("view")
    if requested_view in ("table", "board") and requested_view != view_mode:
        view_mode = requested_view
        request.session["candidate_view"] = view_mode
    status_options = candidate_statuses(request.session)
    candidates = all_candidates.select_related("vacancy").annotate(
        last_analysis_at=Max("analyses__created_at")
    ).order_by("name", "pk")
    query = request.GET.get("q", "").strip()
    vacancy_filter = request.GET.get("vacancy", "")
    status_filter = request.GET.get("status", "")
    if vacancy_filter:
        if vacancy_filter.isascii() and vacancy_filter.isdecimal() and len(vacancy_filter) <= 18:
            candidates = candidates.filter(vacancy_id=int(vacancy_filter))
        else:
            candidates = candidates.none()
    if status_filter:
        candidates = candidates.filter(status=status_filter)
    if query:
        # SQLite's case-insensitive LIKE does not fold Cyrillic letters.
        folded_query = query.casefold()
        candidates = [
            candidate for candidate in candidates
            if folded_query in candidate.name.casefold() or folded_query in candidate.email.casefold()
        ]

    board_columns = []
    remembered_statuses = request.session.get("candidate_board_statuses", [])
    if view_mode == "board":
        if status_options != remembered_statuses:
            request.session["candidate_board_statuses"] = status_options
        groups = {status: [] for status in status_options}
        for candidate in candidates:
            groups.setdefault(candidate.status, []).append(candidate)
        board_columns = [{"status": status, "candidates": items} for status, items in groups.items()]

    context = {
        "candidates": candidates,
        "query": query,
        "vacancy_filter": vacancy_filter,
        "status_filter": status_filter,
        "has_filters": bool(query or vacancy_filter or status_filter),
        "vacancy_options": Vacancy.objects.order_by("title", "pk"),
        "status_options": status_options,
        "view_mode": view_mode,
        "board_columns": board_columns,
        "can_change_status": request.user.has_perm("recruitment.change_candidate"),
    }
    if request.headers.get("X-Candidate-Results") == "1":
        return render(request, "recruitment/components/candidate_results.html", context)

    context.update({
        "total_candidates": all_candidates.count(),
        "total_vacancies": Vacancy.objects.count(),
        "active_vacancies": Vacancy.objects.filter(is_active=True).count(),
        "interview_candidates": all_candidates.filter(status="Собеседование").count()
    })

    return render(request, "recruitment/dashboard.html", context)


@login_required
@require_POST
def update_candidate_status(request, candidate_id):
    if not request.user.has_perm("recruitment.change_candidate"):
        return JsonResponse({"error": "У вас нет права менять статус кандидата."}, status=403)
    if request.content_type != "application/json":
        return JsonResponse({"error": "Ожидается запрос в формате JSON."}, status=415)
    try:
        data = json.loads(request.body)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return JsonResponse({"error": "Некорректный запрос."}, status=400)

    status = data.get("status")
    previous_status = data.get("previous_status")
    max_length = Candidate._meta.get_field("status").max_length
    if (
        not isinstance(status, str) or not status.strip() or len(status) > max_length
        or not isinstance(previous_status, str) or len(previous_status) > max_length
    ):
        return JsonResponse({"error": "Выберите допустимый статус."}, status=400)

    with transaction.atomic():
        candidate = Candidate.objects.filter(pk=candidate_id).only("status").first()
        if candidate is None:
            return JsonResponse({"error": "Карточка кандидата не найдена."}, status=404)
        if candidate.status != previous_status:
            return JsonResponse({"error": "Статус уже изменился. Обновите доску и повторите попытку."}, status=409)
        if status not in candidate_statuses(request.session):
            return JsonResponse({"error": "Такого статуса нет на доске."}, status=400)
        if status != candidate.status:
            candidate.status = status
            candidate.save(update_fields=["status"])
    return JsonResponse({"status": status})


@login_required
def add_candidate(request):
    if request.method == "POST":
        form = CandidateForm(request.POST, status_session=request.session)

        if form.is_valid():
            _, matches = save_candidate_if_new(form)
            if matches:
                return render(request, "recruitment/upload_resume.html", {"matches": matches})
            messages.success(request, "Карточка кандидата создана.")
            return redirect("dashboard")
    else:
        form = CandidateForm(status_session=request.session)

    return render(request, "recruitment/add_candidate.html", {
        "form": form,
    })


@login_required
def edit_candidate(request, candidate_id):
    candidate = get_object_or_404(Candidate, id=candidate_id)

    if request.method == "POST":
        source_email = candidate.email.strip().casefold()
        form = CandidateForm(request.POST, instance=candidate, status_session=request.session)

        if form.is_valid():
            changed_fields = set(form.changed_data)
            if "status" in changed_fields and not request.user.has_perm(
                "recruitment.change_candidate"
            ):
                return HttpResponseForbidden("У вас нет права менять статус кандидата.")
            if form.cleaned_data["email"].casefold() != source_email:
                candidate.resume_evidence = {}
                changed_fields.add("resume_evidence")
            if changed_fields:
                form.save(commit=False).save(update_fields=changed_fields)
            messages.success(request, "Изменения в карточке сохранены.")
            return redirect("dashboard")
    else:
        form = CandidateForm(instance=candidate, status_session=request.session)

    return render(request, "recruitment/edit_candidate.html", {
        "form": form,
        "candidate": candidate
    })


@login_required
def delete_candidate(request, candidate_id):
    candidate = get_object_or_404(Candidate, id=candidate_id)

    if request.method == "POST":
        candidate.delete()
        messages.success(request, "Карточка кандидата удалена.")
        return redirect("dashboard")

    return render(request, "recruitment/delete_candidate.html", {
        "candidate": candidate
    })


@login_required
def vacancies(request):
    vacancies = Vacancy.objects.annotate(candidate_count=Count("candidates"))

    context = {
        "vacancies": vacancies,
        "total_vacancies": vacancies.count(),
        "active_vacancies": vacancies.filter(is_active=True).count()
    }

    return render(request, "recruitment/vacancies.html", context)


@login_required
def add_vacancy(request):
    if request.method == "POST":
        form = VacancyForm(request.POST)

        if form.is_valid():
            form.save()
            messages.success(request, "Вакансия создана.")
            return redirect("vacancies")
    else:
        form = VacancyForm()

    return render(request, "recruitment/add_vacancy.html", {
        "form": form,
        "page_title": "Добавление вакансии"
    })


@login_required
def edit_vacancy(request, vacancy_id):
    vacancy = get_object_or_404(Vacancy, id=vacancy_id)

    if request.method == "POST":
        form = VacancyForm(request.POST, instance=vacancy)

        if form.is_valid():
            form.save()
            messages.success(request, "Изменения вакансии сохранены.")
            return redirect("vacancies")
    else:
        form = VacancyForm(instance=vacancy)

    return render(request, "recruitment/add_vacancy.html", {
        "form": form,
        "page_title": "Редактирование вакансии"
    })


@login_required
def delete_vacancy(request, vacancy_id):
    vacancy = get_object_or_404(Vacancy, id=vacancy_id)

    if request.method == "POST":
        vacancy.delete()
        messages.success(request, "Вакансия удалена.")

    return redirect("vacancies")

@login_required
@require_http_methods(["GET", "POST"])
def candidate_analysis(request, candidate_id):
    candidate = get_object_or_404(Candidate.objects.select_related("vacancy"), id=candidate_id)
    comparisons = vacancy_overview(candidate, Vacancy.objects.filter(is_active=True))
    error = None
    if request.method == "POST":
        vacancy = candidate.vacancy
        mode = request.POST.get("analysis_mode", "detail" if vacancy else "overview")
        if mode == "overview":
            if not comparisons:
                error = "Активных вакансий пока нет."
            else:
                try:
                    explained = explain_vacancies(comparisons)
                except Exception:
                    error = "Не удалось получить пояснения от ИИ. Проверьте Ollama."
                else:
                    CandidateAnalysis.objects.create(
                        candidate=candidate,
                        vacancy_title="Подбор активных вакансий",
                        snapshot={
                            "kind": "vacancy_overview",
                            "position": candidate.position,
                            "experience": candidate.experience,
                            "commercial_experience": candidate.commercial_experience,
                            "skills": candidate.skills,
                            "vacancies": explained,
                        },
                        result=f"Сопоставлено активных вакансий: {len(explained)}.",
                    )
                    messages.success(request, "Подбор вакансий сохранён в истории.")
                    return redirect("candidate_analysis", candidate_id=candidate.id)
        elif mode != "detail" or not vacancy:
            error = "Для подробного анализа назначьте вакансию или запустите подбор."
        else:
            snapshot = {
                "position": candidate.position, "experience": candidate.experience,
                "commercial_experience": candidate.commercial_experience,
                "skills": candidate.skills, "description": vacancy.description,
                "required_skills": vacancy.required_skills, "min_experience": vacancy.min_experience,
            }
            try:
                result = analyze_candidate(candidate)
                if not isinstance(result, str) or not result.strip():
                    raise ValueError("Empty analysis")
                quotes = analysis_quotes(candidate, vacancy, result)
                if quotes:
                    snapshot["quotes"] = quotes
            except Exception:
                error = "Не удалось получить ответ от ИИ. Проверьте Ollama."
            else:
                CandidateAnalysis.objects.create(candidate=candidate, vacancy_title=vacancy.title,
                                                 snapshot=snapshot, result=result)
                messages.success(request, "ИИ-анализ сохранён в истории.")
                return redirect("candidate_analysis", candidate_id=candidate.id)
    history = candidate.analyses.all()
    latest_overview = None
    for entry in history:
        if latest_overview is None and entry.snapshot.get("kind") == "vacancy_overview":
            latest_overview = {item["id"]: item for item in entry.snapshot["vacancies"]}
        quotes = entry.snapshot.get("quotes")
        if quotes:
            entry.report_lines = [
                {"text": line, "quotes": quotes.get(str(number), [])}
                for number, line in enumerate(entry.result.splitlines())
            ]
    if latest_overview:
        for item in comparisons:
            saved = latest_overview.get(item["id"], {})
            if all(saved.get(key) == value for key, value in item.items() if key != "explanation"):
                item["explanation"] = saved["explanation"]
    return render(request, "recruitment/analysis.html", {
        "candidate": candidate, "history": history, "error": error, "comparisons": comparisons,
    })

RESUME_PROCESSING_ERROR = "Не удалось обработать резюме. Проверьте файл и работу Ollama."


def parse_candidate_form(uploaded_file, session):
    text = extract_resume_text(uploaded_file)
    if len(text) > 12000:
        raise ValueError("Резюме слишком длинное.")

    data = parse_resume(text)
    if not isinstance(data, dict):
        raise ValueError("Некорректный ответ нейросети.")

    experience = data.get("experience")
    if type(experience) is not int or experience < 0:
        experience = None

    evidence = resume_evidence(text, data)
    source = " ".join(text.split()).casefold()
    fields = {}
    for field in ("name", "email", "position"):
        value = data.get(field)
        if isinstance(value, str) and " ".join(value.split()).casefold() in source:
            fields[field] = value.strip()
    fields.update(
        experience=experience,
        commercial_experience=evidence["commercial"].get("years"),
        skills=data.get("skills") or "",
        status=DEFAULT_STATUS,
    )
    form = CandidateForm(fields, status_session=session)
    if not form.is_valid():
        raise ValueError("Не удалось проверить данные, извлечённые из резюме.")
    cleaned = form.cleaned_data
    if not (
        any(cleaned[field] for field in ("name", "email", "position", "skills"))
        or cleaned["experience"] is not None
        or cleaned["commercial_experience"] is not None
    ):
        raise ValueError("В резюме не удалось распознать данные кандидата.")
    return form, evidence


@login_required
def upload_resume(request):
    error = None
    if request.method == "POST":
        files = request.FILES.getlist("resume")
        if len(files) != 1:
            error = "Выберите один файл резюме для одиночного импорта."
        else:
            try:
                form, evidence = parse_candidate_form(files[0], request.session)
                _, matches = save_candidate_if_new(form, evidence)
                if matches:
                    return render(request, "recruitment/upload_resume.html", {"matches": matches})
                messages.success(request, f"Резюме успешно обработано. Кандидат добавлен со статусом «{DEFAULT_STATUS}».")
                return redirect("dashboard")
            except ValueError as exc:
                error = str(exc)
            except Exception:
                error = RESUME_PROCESSING_ERROR
    return render(request, "recruitment/upload_resume.html", {
        "error": error, "batch_token": uuid4(), "default_status": DEFAULT_STATUS,
    })


@login_required
@require_http_methods(["GET", "POST"])
def candidate_matching(request, candidate_id):
    candidate = get_object_or_404(Candidate, id=candidate_id)
    active = Vacancy.objects.filter(is_active=True).order_by("title", "id")
    if request.method == "POST":
        vacancy_id = request.POST.get("vacancy_id", "")
        if not vacancy_id.isascii() or not vacancy_id.isdecimal() or len(vacancy_id) > 18:
            from django.http import HttpResponseBadRequest
            return HttpResponseBadRequest("Некорректная вакансия.")
        vacancy = get_object_or_404(active, pk=int(vacancy_id))
        candidate.vacancy = vacancy
        candidate.save(update_fields=["vacancy"])
        messages.success(request, "Вакансия назначена кандидату.")
        if request.POST.get("return_to") == "analysis":
            return redirect("candidate_analysis", candidate_id=candidate.id)
        return redirect("candidate_matching", candidate_id=candidate.id)

    comparisons = [
        {"vacancy": vacancy, **compare_requirements(candidate, vacancy)}
        for vacancy in active
    ]
    return render(request, "recruitment/matching.html", {
        "candidate": candidate, "comparisons": comparisons,
    })
