from datetime import timedelta
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Candidate, RecruiterTask, Vacancy


class RecruiterTaskTests(TestCase):
    def setUp(self):
        users = get_user_model().objects
        self.creator = users.create_user(username="task-author")
        self.assignee = users.create_user(username="task-assignee")
        self.outsider = users.create_user(username="outsider")
        self.client.force_login(self.creator)
        self.add = reverse("add_task")
        self.vacancy = Vacancy.objects.create(title="Backend")
        self.candidate = Candidate.objects.create(name="Алексей")
        self.payload = {
            "request_key": uuid4(), "title": "Проверить резюме", "description": "Сверить навыки",
            "due_date": timezone.localdate() + timedelta(days=1), "priority": 3, "status": "todo",
            "assignee": self.assignee.pk, "candidate": self.candidate.pk, "vacancy": self.vacancy.pk,
        }

    def create_task(self):
        response = self.client.post(self.add, self.payload)
        task = RecruiterTask.objects.get()
        self.assertRedirects(response, reverse("edit_task", args=[task.pk]))
        return task

    def test_create_retry_overview_and_quick_completion(self):
        self.assertEqual(self.client.get(self.add).context["form"]["assignee"].value(), self.creator.pk)
        task = self.create_task()
        self.assertRedirects(self.client.post(self.add, self.payload), reverse("edit_task", args=[task.pk]))
        self.assertEqual(RecruiterTask.objects.count(), 1)
        self.client.force_login(self.assignee)
        overview = self.client.get(reverse("overview"))
        self.assertContains(overview, "Проверить резюме")
        self.assertContains(overview, "Мои незавершённые задачи: 1")
        complete = reverse("complete_task", args=[task.pk])
        self.assertEqual(self.client.get(complete).status_code, 405)
        self.assertRedirects(self.client.post(complete), reverse("tasks"))
        task.refresh_from_db()
        self.assertEqual(task.status, RecruiterTask.Status.DONE)
        self.assertNotContains(self.client.get(reverse("overview")), "Мои незавершённые задачи:")

    def test_search_filters_sorting_and_overdue(self):
        task = self.create_task()
        RecruiterTask.objects.filter(pk=task.pk).update(due_date=timezone.localdate() - timedelta(days=1))
        urgent = RecruiterTask.objects.create(
            title="Проверить вакансию", creator=self.creator, assignee=self.creator,
            priority=RecruiterTask.Priority.URGENT, due_date=self.payload["due_date"],
        )
        url = reverse("tasks")
        result = self.client.get(url, {"q": "СВЕРИТЬ", "status": "todo", "priority": 3})
        self.assertEqual(list(result.context["page"]), [task])
        self.assertContains(result, "Просрочено")
        result = self.client.get(url, {"q": "ПРОВЕРИТЬ", "sort": "priority"})
        self.assertEqual(list(result.context["page"]), [urgent, task])
        self.assertEqual(list(self.client.get(url).context["page"]), [task, urgent])

    def test_validation_authentication_csrf_and_object_permissions(self):
        for fields in ({"title": ""}, {"priority": 99}, {"status": "unknown"}, {"due_date": "2026-02-30"}):
            response = self.client.post(self.add, {**self.payload, **fields})
            self.assertTrue(response.context["form"].errors)
        self.assertFalse(RecruiterTask.objects.exists())
        task = self.create_task()
        edit, delete, complete = (reverse(name, args=[task.pk]) for name in ("edit_task", "delete_task", "complete_task"))
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(edit).status_code, 404)
        self.assertEqual(self.client.post(complete).status_code, 404)
        self.assertNotContains(self.client.get(reverse("tasks")), task.title)
        self.client.force_login(self.assignee)
        self.assertEqual(self.client.post(delete).status_code, 403)
        edit_payload = {**self.payload, "assignee": self.outsider.pk, "status": "in_progress"}
        self.assertRedirects(self.client.post(edit, edit_payload), edit)
        task.refresh_from_db()
        self.assertEqual(task.assignee, self.assignee)
        self.assertEqual(task.status, RecruiterTask.Status.IN_PROGRESS)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("tasks")).status_code, 302)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.creator)
        self.assertEqual(csrf.post(delete).status_code, 403)
        self.client.force_login(self.creator)
        self.assertContains(self.client.get(delete), "Удалить задачу")
        self.assertTrue(RecruiterTask.objects.filter(pk=task.pk).exists())
        self.assertRedirects(self.client.post(delete), reverse("tasks"))
        self.assertFalse(RecruiterTask.objects.filter(pk=task.pk).exists())
