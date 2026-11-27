from uuid import UUID

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseBadRequest, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.functional import SimpleLazyObject
from django.views.decorators.http import require_POST, require_http_methods, require_safe

from .models import RecruiterTask
from .task_forms import RecruiterTaskForm


def assigned_open_tasks(user):
    return RecruiterTask.objects.filter(assignee=user).exclude(status=RecruiterTask.Status.DONE)


def task_navigation(request):
    if request.user.is_authenticated:
        return {"unfinished_task_count": SimpleLazyObject(lambda: assigned_open_tasks(request.user).count())}
    return {}


def visible_tasks(user):
    tasks = RecruiterTask.objects.all()
    return tasks if user.is_superuser else tasks.filter(Q(creator=user) | Q(assignee=user))


@login_required
@require_safe
def tasks(request):
    rows = visible_tasks(request.user).select_related("assignee", "candidate", "vacancy")
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "")
    priority = request.GET.get("priority", "")
    order = request.GET.get("sort", "due")
    if status in RecruiterTask.Status.values:
        rows = rows.filter(status=status)
    if priority in {str(value) for value in RecruiterTask.Priority.values}:
        rows = rows.filter(priority=int(priority))
    if order == "priority":
        rows = rows.order_by("-priority", "due_date", "pk")
    if query:
        needle = query.casefold()
        rows = [
            task for task in rows
            if any(needle in value.casefold() for value in (
                task.title, task.description, str(task.candidate or ""),
                str(task.vacancy or ""), task.assignee.get_username(),
            ))
        ]
    return render(request, "recruitment/tasks.html", {
        "page": Paginator(rows, 25).get_page(request.GET.get("page")),
        "today": timezone.localdate(), "query": query, "status_filter": status,
        "priority_filter": priority, "sort": order,
        "statuses": RecruiterTask.Status.choices, "priorities": RecruiterTask.Priority.choices,
    })


@login_required
@require_http_methods(["GET", "POST"])
def task_form(request, task_id=None):
    if request.method == "POST":
        with transaction.atomic():
            if task_id:
                task = get_object_or_404(visible_tasks(request.user), pk=task_id)
            else:
                try:
                    token = UUID(request.POST.get("request_key", ""))
                except ValueError:
                    return HttpResponseBadRequest("Обновите форму и повторите попытку.")
                existing = RecruiterTask.objects.filter(pk=token).first()
                if existing:
                    if existing.creator_id != request.user.pk:
                        return HttpResponseBadRequest("Обновите форму и повторите попытку.")
                    return redirect("edit_task", task_id=existing.pk)
                task = RecruiterTask(id=token, creator=request.user)
            form = RecruiterTaskForm(request.POST, instance=task, user=request.user)
            if form.is_valid():
                form.save()
                messages.success(request, "Задача сохранена.")
                return redirect("edit_task", task_id=task.pk)
    else:
        task = get_object_or_404(visible_tasks(request.user), pk=task_id) if task_id else RecruiterTask()
        form = RecruiterTaskForm(instance=task, user=request.user)
    return render(request, "recruitment/task_form.html", {
        "form": form, "task": task, "editing": task_id is not None,
        "can_delete": request.user.is_superuser or task.creator_id == request.user.pk,
    })


@login_required
@require_POST
def complete_task(request, task_id):
    task = get_object_or_404(visible_tasks(request.user).only("id"), pk=task_id)
    updated = visible_tasks(request.user).filter(pk=task.pk).exclude(
        status=RecruiterTask.Status.DONE,
    ).update(status=RecruiterTask.Status.DONE)
    if updated:
        messages.success(request, "Задача выполнена.")
    return redirect("tasks")


@login_required
@require_http_methods(["GET", "POST"])
def delete_task(request, task_id):
    task = get_object_or_404(visible_tasks(request.user), pk=task_id)
    if task.creator_id != request.user.pk and not request.user.is_superuser:
        return HttpResponseForbidden("Удалить задачу может её автор или администратор.")
    if request.method == "POST":
        task.delete()
        messages.success(request, "Задача удалена.")
        return redirect("tasks")
    return render(request, "recruitment/delete_task.html", {"task": task})
