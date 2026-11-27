from datetime import timedelta
from hashlib import sha256
from uuid import UUID, uuid4

from django.contrib.auth.decorators import login_required
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .models import ResumeBatch, ResumeBatchItem
from .resume_service import validate_resume_file
from .statuses import DEFAULT_STATUS
from .views import RESUME_PROCESSING_ERROR, parse_candidate_form, save_candidate_if_new


MAX_BATCH_FILES = 20
STALE_AFTER = timedelta(minutes=10)
State = ResumeBatchItem.State


def batch_report(batch):
    items = list(batch.items.values(
        "id", "filename", "size", "state", "started_at", "message", "candidate_id", "duplicate_ids",
    ))
    counts = {state: 0 for state in State.values}
    active = False
    cutoff = timezone.now() - STALE_AFTER
    for item in items:
        state = item["state"]
        counts[state] += 1
        item["label"] = State(state).label
        started_at = item.pop("started_at")
        if state == State.PROCESSING and started_at and started_at > cutoff:
            active = True
        ids = item.pop("duplicate_ids") or [item["candidate_id"]]
        item["links"] = [
            {"id": pk, "url": reverse("edit_candidate", args=[pk])} for pk in ids if pk
        ]
    processed = counts[State.SUCCESS] + counts[State.DUPLICATE] + counts[State.ERROR]
    return {
        "items": items, "counts": counts, "processed": processed, "total": len(items),
        "finished": processed == len(items), "active": active,
    }


@login_required
@require_POST
def create_resume_batch(request):
    token = request.POST.get("batch_token", "")
    files = request.FILES.getlist("resume")
    try:
        batch_id = UUID(token)
    except ValueError:
        batch_id = None

    with transaction.atomic():
        existing = ResumeBatch.objects.filter(pk=batch_id).first() if batch_id else None
        if existing:
            if existing.owner_id != request.user.pk:
                raise Http404
            return redirect("resume_batch", batch_id=existing.pk)

        if batch_id is None or not 1 <= len(files) <= MAX_BATCH_FILES:
            return render(request, "recruitment/upload_resume.html", {
                "error": "Выберите от 1 до 20 резюме." if batch_id else "Обновите страницу и загрузите файлы снова.",
                "batch_token": batch_id or uuid4(),
                "default_status": DEFAULT_STATUS,
            }, status=400)

        batch = ResumeBatch.objects.create(pk=batch_id, owner=request.user)
        seen = set()
        for uploaded in files:
            item = ResumeBatchItem(batch=batch, filename=uploaded.name, size=uploaded.size)
            try:
                validate_resume_file(uploaded)
            except ValueError as error:
                item.state = State.ERROR
                item.message = str(error)
            else:
                content = uploaded.read()
                item.fingerprint = sha256(content).hexdigest()
                if item.fingerprint in seen:
                    item.state = State.DUPLICATE
                    item.message = "Такой же файл уже есть в этой загрузке."
                else:
                    seen.add(item.fingerprint)
                    item.content = content
            item.save()

    return redirect("resume_batch", batch_id=batch.pk)


def claim_next_item(batch):
    with transaction.atomic():
        current = batch.items.filter(state=State.PROCESSING).only("started_at").first()
        now = timezone.now()
        if current and current.started_at and current.started_at > now - STALE_AFTER:
            return None
        item = (
            batch.items.filter(pk=current.pk).first() if current
            else batch.items.filter(state=State.QUEUED).first()
        )
        if item is None:
            return None
        item.state = State.PROCESSING
        item.started_at = now
        item.save(update_fields=["state", "started_at"])
        return item


def matching_fingerprint(item):
    return ResumeBatchItem.objects.filter(
        fingerprint=item.fingerprint, state=State.SUCCESS, candidate__isnull=False,
    ).values_list("candidate_id", flat=True).first()


def process_batch_item(item, session):
    form = evidence = None
    error = ""
    # Recheck under the write transaction after reading and parsing the file.
    known_candidate = matching_fingerprint(item)
    if known_candidate is None:
        try:
            uploaded = SimpleUploadedFile(item.filename, bytes(item.content))
            form, evidence = parse_candidate_form(uploaded, session)
        except ValueError as exc:
            error = str(exc) or RESUME_PROCESSING_ERROR
        except Exception:
            error = RESUME_PROCESSING_ERROR

    with transaction.atomic():
        current = ResumeBatchItem.objects.filter(
            pk=item.pk, state=State.PROCESSING, started_at=item.started_at,
        ).defer("content").first()
        if current is None:
            return
        candidate_id = matching_fingerprint(item)
        if candidate_id:
            current.state = State.DUPLICATE
            current.message = "Этот файл уже был импортирован."
            current.duplicate_ids = [candidate_id]
        elif error or form is None:
            current.state = State.ERROR
            current.message = error or "Повторите загрузку файла."
        else:
            candidate, matches = save_candidate_if_new(form, evidence)
            if matches:
                current.state = State.DUPLICATE
                current.message = "Кандидат с такой почтой уже есть."
                current.duplicate_ids = [match.pk for match in matches]
            else:
                current.state = State.SUCCESS
                current.candidate = candidate
        current.content = None
        current.save(update_fields=["state", "message", "duplicate_ids", "candidate", "content"])


@login_required
@require_GET
def resume_batch(request, batch_id):
    batch = get_object_or_404(ResumeBatch, pk=batch_id, owner=request.user)
    return render(request, "recruitment/resume_batch.html", {
        "batch": batch, "report": batch_report(batch), "default_status": DEFAULT_STATUS,
    })


@login_required
@require_http_methods(["GET", "POST"])
@never_cache
def resume_batch_state(request, batch_id):
    batch = get_object_or_404(ResumeBatch, pk=batch_id, owner=request.user)
    if request.method == "POST":
        item = claim_next_item(batch)
        if item is not None:
            process_batch_item(item, request.session)
        if request.POST.get("next_file") == "1":
            return redirect("resume_batch", batch_id=batch.pk)
    return JsonResponse(batch_report(batch))
