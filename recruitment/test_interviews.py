from datetime import datetime, timezone
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse

from .models import Candidate, Interview, Vacancy


class InterviewTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.owner = users.objects.create_user(username="interview-owner")
        self.other = users.objects.create_user(username="other-recruiter")
        self.candidate = Candidate.objects.create(name="Кандидат")
        self.vacancy = Vacancy.objects.create(title="Backend", required_skills="Python, Django")
        self.client.force_login(self.owner)
        self.data = {
            "request_key": uuid4(), "candidate": self.candidate.pk, "vacancy": self.vacancy.pk,
            "starts_at": "2026-11-27T01:30", "duration": 45, "format": "online",
            "status": "scheduled", "location": "https://example.com/meeting",
        }
        clock = patch("recruitment.interview_forms.timezone.now", return_value=datetime(
            2026, 11, 26, 20, tzinfo=timezone.utc,
        ))
        clock.start()
        self.addCleanup(clock.stop)

    def test_create_retry_calendar_upcoming_and_overview(self):
        add = reverse("add_interview")
        response = self.client.post(add, self.data)
        meeting = Interview.objects.get()
        self.assertRedirects(response, reverse("edit_interview", args=[meeting.pk]))
        self.assertEqual(meeting.starts_at, datetime(2026, 11, 26, 22, 30, tzinfo=timezone.utc))
        self.assertRedirects(self.client.post(add, self.data), response.url)
        self.assertEqual(Interview.objects.count(), 1)
        calendar = self.client.get(reverse("interviews"), {"month": "2026-11"})
        day = next(day for week in calendar.context["weeks"] for day in week if day["meetings"])
        self.assertEqual(day["day"].day, 27)
        self.assertContains(calendar, "01:30")
        self.assertContains(self.client.get(reverse("interviews"), {"view": "list"}), "Backend")
        self.assertEqual(self.client.get(reverse("overview")).context["scheduled_interviews"], 1)

    def test_overlap_validation_cancellation_and_status_preservation(self):
        add = reverse("add_interview")
        self.client.post(add, self.data)
        overlapping = {**self.data, "request_key": uuid4(), "starts_at": "2026-11-27T02:00"}
        warning = self.client.post(add, overlapping)
        self.assertContains(warning, "Время пересекается")
        self.assertEqual(Interview.objects.count(), 1)
        self.assertEqual(self.client.post(add, {**overlapping, "allow_overlap": "1"}).status_code, 302)
        meeting = Interview.objects.order_by("starts_at").first()
        cancel = reverse("cancel_interview", args=[meeting.pk])
        self.assertEqual(self.client.get(cancel).status_code, 405)
        self.assertEqual(self.client.post(cancel).status_code, 302)
        meeting.refresh_from_db()
        self.assertEqual(meeting.status, Interview.Status.CANCELLED)
        calendar = self.client.get(reverse("interviews"), {"view": "list", "period": "past"})
        self.assertContains(calendar, "Отменено")
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.status, "Новый")
        self.assertIsNone(self.candidate.vacancy_id)

    def test_invalid_dates_duration_and_object_permissions(self):
        add = reverse("add_interview")
        for fields in ({"duration": 0}, {"starts_at": "2026-02-30T01:00"}, {"status": "completed"}):
            self.assertEqual(self.client.post(add, {**self.data, **fields}).status_code, 200)
        self.assertFalse(Interview.objects.exists())
        self.client.post(add, self.data)
        meeting = Interview.objects.get()
        edit = reverse("edit_interview", args=[meeting.pk])
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(edit).status_code, 404)
        for route in ("cancel_interview", "interview_questions"):
            self.assertEqual(self.client.post(reverse(route, args=[meeting.pk])).status_code, 404)
        self.assertEqual(self.client.post(add, self.data).status_code, 400)
        self.assertNotContains(self.client.get(reverse("interviews"), {"month": "2026-11"}), "01:30")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("interviews")).status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(csrf.post(add, self.data).status_code, 403)
        self.assertEqual(csrf.post(reverse("cancel_interview", args=[meeting.pk])).status_code, 403)

    def test_result_and_questions_use_vacancy_and_keep_previous_questions_on_error(self):
        self.client.post(reverse("add_interview"), self.data)
        meeting = Interview.objects.get()
        questions_url = reverse("interview_questions", args=[meeting.pk])
        edit = reverse("edit_interview", args=[meeting.pk])
        question = "<script>untrusted</script>"
        with patch("recruitment.interview_views.generate_analysis", return_value={"questions": [question]}) as send:
            self.assertRedirects(self.client.post(questions_url), edit, fetch_redirect_response=False)
        prompt = send.call_args.args[0]
        self.assertIn("Python, Django", prompt)
        self.assertNotIn(self.candidate.name, prompt)
        self.assertContains(self.client.get(edit), "&lt;script&gt;untrusted&lt;/script&gt;")
        with patch("recruitment.interview_views.generate_analysis", side_effect=OSError):
            self.assertContains(self.client.post(questions_url, follow=True), "Проверьте подключение к Ollama")
        with patch("recruitment.interview_forms.timezone.now", return_value=datetime(
            2026, 11, 27, 1, tzinfo=timezone.utc,
        )):
            self.assertRedirects(self.client.post(edit, {
                **self.data, "status": "completed", "result": "Сохранённый результат",
            }), edit)
        meeting.refresh_from_db()
        self.assertEqual(meeting.result, "Сохранённый результат")
        self.assertEqual(meeting.questions, [question])
        self.assertEqual(meeting.status, Interview.Status.COMPLETED)
