import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from threading import Event
from unittest.mock import patch
from urllib.error import URLError
from uuid import uuid4

from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone as django_timezone
from django.test import Client, SimpleTestCase, TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from docx import Document

from .ai_service import WORK_RANGE, analyze_candidate, parse_resume, resume_facts
from .models import Candidate, CandidateAnalysis, ResumeBatch, ResumeBatchItem, Vacancy
from .ollama_lock import ollama_slot
from .resume_service import MAX_RESUME_SIZE
from .resume_service import declared_commercial_experience, extract_resume_text
from .statuses import DEFAULT_STATUS, LEGACY_HIRED_STATUS, REVIEW_STATUS


class VacancySkillsTests(TestCase):
    def test_create_and_reopen_vacancy_with_normalized_skill_list(self):
        user = get_user_model().objects.create_user(username="vacancy-recruiter")
        self.client.force_login(user)
        fields = {"title": "Backend", "description": "Разработка", "min_experience": 3}

        response = self.client.post(
            reverse("add_vacancy"), {**fields, "required_skills": "Python, RabbitMQ, Kubernetes"}
        )
        self.assertRedirects(response, reverse("vacancies"))
        vacancy = Vacancy.objects.get()
        edit_url = reverse("edit_vacancy", args=[vacancy.pk])
        self.assertEqual(
            self.client.get(edit_url).context["form"]["required_skills"].value(),
            "Python, RabbitMQ, Kubernetes",
        )

        response = self.client.post(edit_url, {
            **fields,
            "required_skills": " Python, RabbitMQ; Kubernetes\n Docker   Compose, docker compose ,, ",
        })
        self.assertRedirects(response, reverse("vacancies"))
        self.assertEqual(
            self.client.get(edit_url).context["form"]["required_skills"].value(),
            "Python, RabbitMQ, Kubernetes, Docker Compose",
        )


def uploadable_docx(*lines):
    document = Document()
    for line in lines:
        document.add_paragraph(line)
    buffer = BytesIO()
    document.save(buffer)
    return SimpleUploadedFile("resume.docx", buffer.getvalue())


class ResumeImportTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="resume-recruiter")
        self.client.force_login(user)

    def upload(self, email):
        with patch("recruitment.views.parse_resume", return_value={
            "name": "Тестовый кандидат", "email": email, "position": "Разработчик", "experience": 4,
        }):
            return self.client.post(reverse("upload_resume"), {
                "resume": uploadable_docx("Тестовый кандидат", email.lower(), "Разработчик"),
            })

    def test_reupload_lists_all_email_matches_and_preserves_candidates(self):
        vacancy = Vacancy.objects.create(title="Backend")
        first = Candidate.objects.create(
            name="Тестовый кандидат", email=" fixture.candidate@example.com ",
            vacancy=vacancy, status="Собеседование",
        )
        second = Candidate.objects.create(name="Тестовый кандидат", email="FIXTURE.CANDIDATE@EXAMPLE.COM")
        analysis = CandidateAnalysis.objects.create(candidate=first, result="Сохранённый анализ")

        response = self.upload("  Fixture.Candidate@example.com  ")
        self.assertContains(response, "Кандидат с такой почтой уже есть")
        self.assertContains(response, "Отменить загрузку")
        for candidate in (first, second):
            self.assertContains(response, reverse("edit_candidate", args=[candidate.pk]))
        self.assertEqual(Candidate.objects.count(), 2)
        first.refresh_from_db()
        self.assertEqual(first.vacancy, vacancy)
        self.assertEqual(first.status, "Собеседование")
        self.assertEqual(first.analyses.get(), analysis)

    def test_import_creates_one_candidate_and_redirects_with_notice(self):
        Candidate.objects.create(name="Тестовый кандидат", email="old@example.com")
        response = self.upload("  new@example.com  ")
        self.assertRedirects(response, reverse("dashboard"), fetch_redirect_response=False)
        self.assertContains(
            self.client.get(reverse("dashboard")),
            "Резюме успешно обработано. Кандидат добавлен со статусом «Новый».",
        )
        candidate = Candidate.objects.get(email="new@example.com")
        self.assertEqual(candidate.status, DEFAULT_STATUS)
        board = self.client.get(reverse("dashboard"), {"view": "board"})
        column = next(column for column in board.context["board_columns"] if column["status"] == DEFAULT_STATUS)
        self.assertIn(candidate, column["candidates"])
        self.assertEqual(candidate.experience, 4)
        self.assertIsNone(candidate.vacancy_id)
        self.assertFalse(candidate.analyses.exists())
        self.assertContains(self.upload("NEW@example.com"), "Кандидат с такой почтой уже есть")
        self.assertEqual(Candidate.objects.filter(email="new@example.com").count(), 1)

    def test_incomplete_resume_keeps_unknown_experience_and_other_fields_empty(self):
        Candidate.objects.create(name="Другая карточка без почты")
        parsed = {
            "name": "Вероятное имя", "email": None, "position": None, "experience": None,
            "skills": "Python",
        }
        with patch("recruitment.views.parse_resume", return_value=parsed):
            response = self.client.post(reverse("upload_resume"), {
                "resume": uploadable_docx("Использовал Python в проекте."),
            })
        self.assertRedirects(response, reverse("dashboard"))
        candidate = Candidate.objects.get(skills="Python")
        self.assertEqual(candidate.status, DEFAULT_STATUS)
        self.assertEqual((candidate.name, candidate.email, candidate.position), ("", "", ""))
        self.assertEqual(candidate.skills, "Python")
        self.assertIsNone(candidate.experience)
        self.assertIsNone(candidate.commercial_experience)
        self.assertIsNone(candidate.vacancy_id)
        edit_url = reverse("edit_candidate", args=[candidate.pk])
        self.assertContains(self.client.get(edit_url), 'placeholder="Не указано"')
        self.assertRedirects(self.client.post(edit_url, {
            "name": "Имя уточнено", "position": "Разработчик", "experience": 0,
            "status": candidate.status, "skills": candidate.skills,
        }), reverse("dashboard"))
        candidate.refresh_from_db()
        self.assertEqual(candidate.name, "Имя уточнено")
        self.assertEqual(candidate.experience, 0)

    def test_reading_or_processing_errors_do_not_create_a_candidate(self):
        url = reverse("upload_resume")
        with patch("recruitment.views.parse_resume") as parse:
            broken = self.client.post(url, {"resume": SimpleUploadedFile("broken.pdf", b"invalid")})
            self.assertContains(broken, "Не удалось обработать резюме.")
            parse.assert_not_called()
        with patch("recruitment.views.parse_resume", side_effect=URLError("offline")):
            error = self.client.post(url, {"resume": uploadable_docx("Резюме")})
            self.assertContains(error, "Проверьте файл и работу Ollama.")
        with patch("recruitment.views.parse_resume", return_value={}):
            empty = self.client.post(url, {"resume": uploadable_docx("Не распознано")})
            self.assertContains(empty, "В резюме не удалось распознать данные кандидата.")
        self.assertFalse(Candidate.objects.exists())


class ResumeBatchTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="batch-owner")
        self.client.force_login(self.owner)
        self.create_url = reverse("create_resume_batch")

    def create(self, files, token=None):
        token = token or uuid4()
        response = self.client.post(self.create_url, {"batch_token": token, "resume": files})
        return token, response

    def test_processes_in_order_continues_after_error_and_tracks_duplicates(self):
        existing = Candidate.objects.create(name="Existing", email="existing@example.com")
        first = uploadable_docx("Candidate", "new@example.com")
        identical = SimpleUploadedFile("copy.docx", first.read())
        first.seek(0)
        token, response = self.create([
            first, uploadable_docx("Second document", "new@example.com"),
            SimpleUploadedFile("broken.pdf", b"broken"),
            uploadable_docx("Existing", "existing@example.com"),
            uploadable_docx("Uses Python"), identical,
        ])
        url = reverse("resume_batch", args=[token])
        state_url = reverse("resume_batch_state", args=[token])
        self.assertRedirects(response, url)
        self.assertContains(self.client.get(url), "Обработано 1 из 6 резюме")

        def parse(text):
            if "existing@example.com" in text:
                return {"email": "existing@example.com"}
            if "new@example.com" in text:
                return {"email": "new@example.com"}
            return {"skills": "Python"}

        with patch("recruitment.views.parse_resume", side_effect=parse) as parser:
            for index in range(5):
                report = self.client.post(state_url).json()
                self.assertEqual(report["processed"], index + 2)
            self.assertEqual(self.client.post(state_url).json(), report)
            self.assertEqual(parser.call_count, 4)
        self.assertEqual([item["state"] for item in report["items"]], [
            "success", "duplicate", "error", "duplicate", "success", "duplicate",
        ])
        self.assertEqual(report["items"][3]["links"][0]["id"], existing.pk)
        self.assertEqual(report["counts"]["success"], 2)
        self.assertTrue(report["finished"])
        self.assertContains(self.client.get(url), "К базе кандидатов")
        added = Candidate.objects.exclude(pk=existing.pk)
        self.assertEqual(added.filter(status=DEFAULT_STATUS, vacancy=None, experience=None).count(), 2)
        board = self.client.get(reverse("dashboard"), {"view": "board"})
        column = next(column for column in board.context["board_columns"] if column["status"] == DEFAULT_STATUS)
        self.assertCountEqual(column["candidates"], [existing, *added])
        self.assertFalse(ResumeBatchItem.objects.filter(content__isnull=False).exists())

    def test_retry_and_identical_file_without_email_do_not_create_duplicates(self):
        first = uploadable_docx("Uses Python")
        contents = first.read()
        first.seek(0)
        token, response = self.create([first])
        self.assertEqual(response.status_code, 302)
        _, retry = self.create([uploadable_docx("Another file")], token)
        self.assertEqual(retry.url, response.url)
        self.assertEqual(ResumeBatch.objects.get().items.count(), 1)
        state_url = reverse("resume_batch_state", args=[token])
        self.assertEqual(self.client.get(state_url).json()["processed"], 0)

        item = ResumeBatchItem.objects.get()
        item.state = ResumeBatchItem.State.PROCESSING
        item.started_at = django_timezone.now()
        item.save(update_fields=["state", "started_at"])
        with patch("recruitment.views.parse_resume", return_value={"skills": "Python"}) as parser:
            self.assertTrue(self.client.post(state_url).json()["active"])
            parser.assert_not_called()
            ResumeBatchItem.objects.update(started_at=django_timezone.now() - timedelta(minutes=11))
            self.assertEqual(self.client.post(state_url).json()["counts"]["success"], 1)
            second, _ = self.create([SimpleUploadedFile("same.docx", contents)])
            duplicate = self.client.post(reverse("resume_batch_state", args=[second])).json()
            self.assertEqual(duplicate["counts"]["duplicate"], 1)
            parser.assert_called_once()
        self.assertEqual(Candidate.objects.count(), 1)

    def test_validates_file_limits_csrf_and_batch_ownership(self):
        _, too_many = self.create([SimpleUploadedFile(f"{i}.pdf", b"data") for i in range(21)])
        self.assertEqual(too_many.status_code, 400)
        self.assertFalse(ResumeBatch.objects.exists())
        token, response = self.create([
            SimpleUploadedFile("too-big.pdf", b"x" * (MAX_RESUME_SIZE + 1)),
            SimpleUploadedFile("unsupported.txt", b"data"),
            SimpleUploadedFile("empty.docx", b""),
        ])
        self.assertEqual(response.status_code, 302)
        state_url = reverse("resume_batch_state", args=[token])
        report = self.client.get(state_url).json()
        self.assertEqual(report["counts"]["error"], 3)
        self.assertTrue(report["finished"])
        self.assertFalse(ResumeBatchItem.objects.filter(content__isnull=False).exists())
        other = get_user_model().objects.create_user(username="other-owner")
        self.client.force_login(other)
        self.assertEqual(self.client.get(response.url).status_code, 404)
        self.assertEqual(self.client.post(state_url).status_code, 404)
        self.assertEqual(self.create([], token)[1].status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(state_url).status_code, 302)
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        self.assertEqual(csrf_client.post(self.create_url).status_code, 403)
        self.assertEqual(csrf_client.post(state_url).status_code, 403)


class OllamaLockTests(SimpleTestCase):
    def test_two_threads_cannot_hold_the_ollama_slot_together(self):
        first_entered, release_first, second_waiting, second_entered = (Event() for _ in range(4))

        def first():
            with ollama_slot():
                first_entered.set()
                self.assertTrue(release_first.wait(5))

        def second():
            second_waiting.set()
            with ollama_slot():
                second_entered.set()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first_result = pool.submit(first)
            try:
                self.assertTrue(first_entered.wait(5))
                second_result = pool.submit(second)
                self.assertTrue(second_waiting.wait(5))
                self.assertFalse(second_entered.wait(.1))
            finally:
                release_first.set()
            first_result.result(timeout=5)
            second_result.result(timeout=5)
        self.assertTrue(second_entered.is_set())


class OverviewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="overview")
        self.url = reverse("overview")

    def test_overview_requires_authentication_and_has_working_routes(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.user)
        page = self.client.get(self.url)
        self.assertContains(page, "Распределение по статусам")
        self.assertContains(page, "За выбранный период файлов в массовом импорте нет.")
        self.assertNotContains(page, reverse("admin:index"))
        for name in ("dashboard", "upload_resume", "add_candidate", "add_vacancy"):
            url = reverse(name)
            self.assertContains(page, f'href="{url}"')
            self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(self.url).status_code, 405)
        self.assertRedirects(self.client.get(self.url, {"view": "board"}), reverse("dashboard") + "?view=board")
        self.user.is_staff = True
        self.user.save(update_fields=["is_staff"])
        self.assertContains(self.client.get(self.url), reverse("admin:index"))

    def test_overview_counts_real_records_and_uses_moscow_dates(self):
        self.client.force_login(self.user)
        now = datetime(2026, 11, 26, 22, 30, tzinfo=timezone.utc)
        vacancy = Vacancy.objects.create(title="Platform")
        Vacancy.objects.create(title="Closed", is_active=False)
        candidate = Candidate.objects.create(name="Candidate", vacancy=vacancy)
        Candidate.objects.create(status=REVIEW_STATUS)
        CandidateAnalysis.objects.create(candidate=candidate, vacancy_title=vacancy.title)
        for delta in (0, 10):
            batch = ResumeBatch.objects.create(owner=self.user)
            ResumeBatch.objects.filter(pk=batch.pk).update(created_at=now - timedelta(days=delta))
            ResumeBatchItem.objects.create(batch=batch, filename="resume.docx", size=8)
        with patch("recruitment.overview_views.timezone.now", return_value=now):
            week = self.client.get(self.url, {"period": 7})
            month = self.client.get(self.url, {"period": 30})
        self.assertEqual(week.context["total_candidates"], 2)
        self.assertEqual(week.context["new_candidates"], 1)
        self.assertEqual(week.context["active_vacancies"], 1)
        self.assertEqual(week.context["trend"][-1], {"day": date(2026, 11, 27), "count": 1})
        self.assertEqual(month.context["trend_total"], 2)
        self.assertEqual(len(month.context["trend"]), 30)
        self.assertContains(week, reverse("candidate_analysis", args=[candidate.pk]))


class CandidateDashboardTests(TestCase):
    def test_fragment_combines_filters_and_returns_counts_in_both_modes(self):
        user = get_user_model().objects.create_user(username="live-filters")
        self.client.force_login(user)
        vacancy = Vacancy.objects.create(title="Backend")
        found = Candidate.objects.create(
            name="Алексей", email="alex@example.com", vacancy=vacancy, status="Новый",
        )
        Candidate.objects.create(name="Алексей 2", email="alex2@example.com", vacancy=vacancy, status="Отказ")
        Candidate.objects.create(name="Алексей 3", email="alex3@example.com", status="Новый")
        url = reverse("dashboard")
        for mode, query in (("table", "АЛЕКСЕЙ"), ("board", "ALEX@EXAMPLE.COM")):
            with self.subTest(mode=mode):
                filters = {"view": mode, "q": query, "vacancy": vacancy.pk, "status": "Новый"}
                result = self.client.get(url, filters, HTTP_X_CANDIDATE_RESULTS="1")
                self.assertTemplateUsed(result, "recruitment/components/candidate_results.html")
                self.assertNotContains(result, 'id="candidate-filters"')
                self.assertEqual(list(result.context["candidates"]), [found])
                self.assertContains(result, 'data-count="1"')
                if mode == "board":
                    columns = {column["status"]: column["candidates"] for column in result.context["board_columns"]}
                    self.assertEqual(columns["Новый"], [found])
                    self.assertEqual(columns["Отказ"], [])
                empty = self.client.get(url, {**filters, "q": "none"}, HTTP_X_CANDIDATE_RESULTS="1")
                self.assertContains(empty, "Кандидаты не найдены")
                self.assertContains(empty, 'data-count="0"')

    def test_search_combines_with_vacancy_and_status_and_shows_latest_analysis(self):
        user = get_user_model().objects.create_user(username="dashboard-recruiter")
        self.client.force_login(user)
        backend = Vacancy.objects.create(title="Python Backend")
        other = Vacancy.objects.create(title="Другая вакансия")
        alex = Candidate.objects.create(
            name="Алексей Тестовый", email="Alex@example.com", vacancy=backend, status="Новый"
        )
        maria = Candidate.objects.create(name="Мария", vacancy=backend, status="Собеседование")
        Candidate.objects.create(name="Алексей Петров", vacancy=other, status="Новый")
        Candidate.objects.create(name="Алексей Соколов", vacancy=backend, status="Собеседование")
        for day in (26, 25):
            with patch("django.utils.timezone.now", return_value=datetime(2026, 11, day, 22, 30, tzinfo=timezone.utc)):
                CandidateAnalysis.objects.create(candidate=alex, vacancy_title=backend.title)

        url = reverse("dashboard")
        filters = {"vacancy": backend.pk, "status": "Новый"}
        response = self.client.get(url, {**filters, "q": "АЛЕКСЕЙ"})
        self.assertEqual(list(response.context["candidates"]), [alex])
        self.assertContains(response, "27.11.2026 01:30")
        self.assertNotContains(response, "26.11.2026 01:30")
        self.assertContains(response, reverse("edit_candidate", args=[alex.pk]))
        self.assertEqual(response.context["total_candidates"], 4)

        response = self.client.get(url, {**filters, "q": "ALEX@EXAMPLE.COM"})
        self.assertEqual(list(response.context["candidates"]), [alex])
        response = self.client.get(url, {"q": maria.name})
        self.assertContains(response, "Анализа пока нет")
        response = self.client.get(url, {**filters, "q": maria.name})
        self.assertContains(response, f'href="{url}">Сбросить фильтры</a>')


class CandidateStatusTests(TestCase):
    def setUp(self):
        users = get_user_model()
        self.recruiter = users.objects.create_user(username="kanban-recruiter")
        self.recruiter.user_permissions.add(Permission.objects.get(
            content_type__app_label="recruitment", codename="change_candidate",
        ))
        self.reader = users.objects.create_user(username="kanban-reader")
        self.vacancy = Vacancy.objects.create(title="Python Backend")
        self.candidate = Candidate.objects.create(
            name="Алексей", position="Разработчик", vacancy=self.vacancy, skills="Python",
        )
        self.url = reverse("update_candidate_status", args=[self.candidate.pk])
        self.dashboard = reverse("dashboard")
        self.client.force_login(self.recruiter)

    def move(self, status="Собеседование", previous="Новый", url=None, **headers):
        return self.client.post(url or self.url, {"status": status, "previous_status": previous},
                                content_type="application/json", **headers)

    def test_candidate_forms_share_statuses_with_filter_and_board(self):
        legacy_status = "Тестовое задание"
        Candidate.objects.filter(pk=self.candidate.pk).update(status=legacy_status)
        add_url = reverse("add_candidate")
        edit_url = reverse("edit_candidate", args=[self.candidate.pk])
        add = self.client.get(add_url)
        edit = self.client.get(edit_url)
        self.assertContains(add, '<select name="status"', html=False)
        self.assertEqual(add.context["form"]["status"].value(), DEFAULT_STATUS)
        self.assertEqual(edit.context["form"]["status"].value(), legacy_status)
        self.assertContains(edit, f'<option value="{legacy_status}" selected>{legacy_status}</option>', html=True)
        board = self.client.get(self.dashboard, {"view": "board"})
        self.assertEqual(
            [value for value, _ in add.context["form"].fields["status"].choices],
            board.context["status_options"],
        )
        fields = {"name": "Алексей", "position": "Разработчик", "experience": 0}
        for url in (add_url, edit_url):
            for invalid in ("", "Неизвестный этап"):
                with self.subTest(url=url, status=invalid):
                    response = self.client.post(url, {**fields, "status": invalid})
                    self.assertEqual(response.status_code, 200)
                    self.assertIn("status", response.context["form"].errors)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.status, legacy_status)
        self.assertEqual(Candidate.objects.count(), 1)

        self.assertRedirects(self.client.post(add_url, {**fields, "status": DEFAULT_STATUS}), self.dashboard)
        self.assertTrue(Candidate.objects.exclude(pk=self.candidate.pk).filter(status=DEFAULT_STATUS).exists())
        self.assertRedirects(self.client.post(edit_url, {**fields, "status": "Принят"}), self.dashboard)
        table = self.client.get(self.dashboard, {"view": "table", "status": "Принят"})
        self.assertEqual([candidate.pk for candidate in table.context["candidates"]], [self.candidate.pk])
        board = self.client.get(self.dashboard, {"view": "board"})
        hired = next(column for column in board.context["board_columns"] if column["status"] == "Принят")
        self.assertEqual([candidate.pk for candidate in hired["candidates"]], [self.candidate.pk])
        self.assertEqual(self.move(previous="Принят").status_code, 200)
        self.assertEqual(self.client.get(edit_url).context["form"]["status"].value(), "Собеседование")

    def test_kanban_has_six_stages_and_preserves_legacy_hired_records(self):
        session = self.client.session
        session["candidate_board_statuses"] = [LEGACY_HIRED_STATUS]
        session.save()
        board = self.client.get(self.dashboard, {"view": "board"})
        self.assertEqual(board.context["status_options"], [
            "Новый", "На рассмотрении", "Собеседование", "Оффер", "Принят", "Отказ",
        ])

        old_candidate = Candidate.objects.create(name="Старая запись", status=LEGACY_HIRED_STATUS)
        board = self.client.get(self.dashboard, {"view": "board"})
        old_column = next(column for column in board.context["board_columns"] if column["status"] == LEGACY_HIRED_STATUS)
        self.assertEqual(old_column["candidates"], [old_candidate])
        for previous, status in ((DEFAULT_STATUS, REVIEW_STATUS), (REVIEW_STATUS, "Оффер"), ("Оффер", "Принят")):
            self.assertEqual(self.move(status=status, previous=previous).status_code, 200)
        old_candidate.refresh_from_db()
        self.assertEqual(old_candidate.status, LEGACY_HIRED_STATUS)

    def test_move_and_stale_request_preserve_other_candidate_data(self):
        history = self.candidate.analyses.create(result="Existing report")
        response = self.move()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "Собеседование"})
        self.assertEqual(self.move(status="Отказ").status_code, 409)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.status, "Собеседование")
        self.assertEqual(self.candidate.vacancy, self.vacancy)
        self.assertEqual(self.candidate.analyses.get(), history)

    def test_rejects_wrong_method_unknown_status_and_malformed_payload(self):
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.client.post(self.url, {"status": "Новый"}).status_code, 415)
        self.assertEqual(self.client.post(self.url, "{", content_type="application/json").status_code, 400)
        for invalid in ("", "придуманный этап", "x" * 51, ["Новый"], None):
            with self.subTest(status=invalid):
                self.assertEqual(self.move(status=invalid).status_code, 400)
        self.assertEqual(self.move(previous=None).status_code, 400)
        self.assertEqual(self.move(url=reverse("update_candidate_status", args=[999])).status_code, 404)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.status, "Новый")

    def test_authentication_permission_and_csrf(self):
        self.client.logout()
        self.assertEqual(self.move().status_code, 302)
        self.client.force_login(self.reader)
        self.assertEqual(self.move().status_code, 403)
        self.assertNotContains(self.client.get(self.dashboard, {"view": "board"}), 'data-status-url=')
        edit_url = reverse("edit_candidate", args=[self.candidate.pk])
        form = {
            "name": self.candidate.name, "position": self.candidate.position,
            "vacancy": self.vacancy.pk, "experience": 0, "status": "Отказ",
        }
        self.assertEqual(self.client.post(edit_url, form).status_code, 403)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.status, "Новый")
        self.client = Client(enforce_csrf_checks=True)
        self.client.force_login(self.recruiter)
        self.client.get(self.dashboard, {"view": "board"})
        self.assertEqual(self.move().status_code, 403)
        self.assertEqual(self.move(HTTP_X_CSRFTOKEN=self.client.cookies["csrftoken"].value).status_code, 200)

    def test_board_remembers_view_and_existing_statuses_and_combines_filters(self):
        other = Candidate.objects.create(name="Мария", status="Тестовое задание")
        response = self.client.get(self.dashboard, {"view": "board", "vacancy": self.vacancy.pk, "q": "АЛЕКСЕЙ"})
        self.assertContains(response, 'id="kanban-board"')
        self.assertContains(response, "Алексей")
        self.assertNotContains(response, "Мария")
        self.assertContains(response, 'data-status="Тестовое задание"')
        self.assertContains(self.client.get(self.dashboard), 'id="kanban-board"')
        self.assertEqual(self.move(previous=other.status, url=reverse(
            "update_candidate_status", args=[other.pk],
        )).status_code, 200)
        self.assertEqual(self.move(status=other.status).status_code, 200)
        self.assertNotContains(self.client.get(self.dashboard, {"view": "table"}), 'id="kanban-board"')
        self.assertNotContains(self.client.get(self.dashboard), 'id="kanban-board"')


class AnalysisHistoryTests(TestCase):
    def test_retry_when_ollama_is_unavailable_preserves_history_and_recovers(self):
        user = get_user_model().objects.create_user(username="retry-recruiter")
        self.client.force_login(user)
        vacancy = Vacancy.objects.create(
            title="Backend", description="Нужен коммерческий опыт.",
            required_skills="Python", min_experience=3,
        )
        commercial_quote = "Общий коммерческий опыт — 4 года"
        skill_quote = "Разрабатывал сервисы на Python."
        candidate = Candidate.objects.create(
            name="Кандидат", vacancy=vacancy, skills="Python", experience=4,
            commercial_experience=4, status=DEFAULT_STATUS,
            resume_evidence={
                "commercial": {"years": 4, "quote": commercial_quote},
                "skills": {"python": skill_quote},
            },
        )
        url = reverse("candidate_analysis", args=[candidate.pk])
        for result, label, quote in (
            ("Предыдущий вывод о стаже", "Коммерческий опыт", commercial_quote),
            ("Предыдущий вывод о навыке", "Python", skill_quote),
        ):
            candidate.analyses.create(
                vacancy_title=vacancy.title, result=result,
                snapshot={"quotes": {"0": [{"label": label, "text": quote}]}},
            )
        old_entries = list(candidate.analyses.values())
        self.assertContains(self.client.get(url), "Повторить ИИ-анализ")

        with patch(
            "recruitment.ai_service.urllib.request.urlopen",
            side_effect=URLError(ConnectionRefusedError("Ollama is unavailable")),
        ) as send:
            failed = self.client.post(url)

        send.assert_called_once()
        self.assertContains(failed, "Не удалось получить ответ от ИИ. Проверьте Ollama.")
        self.assertEqual(list(candidate.analyses.values()), old_entries)
        for entry in old_entries:
            quote = entry["snapshot"]["quotes"]["0"][0]
            self.assertContains(failed, entry["result"])
            self.assertContains(failed, (
                '<details class="resume-quote">'
                f'<summary>Цитата из резюме · {quote["label"]}</summary>'
                f'<blockquote>{quote["text"]}</blockquote></details>'
            ), html=True)

        questions = ["Как проверить API?", "Как протестировать сервис?", "Как найти причину сбоя?"]
        ollama_reply = json.dumps({"response": json.dumps({"questions": questions})}).encode()
        with patch(
            "recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(ollama_reply),
        ) as send:
            recovered = self.client.post(url)

        send.assert_called_once()
        self.assertRedirects(recovered, url)
        candidate.refresh_from_db()
        self.assertEqual(candidate.status, DEFAULT_STATUS)
        entries = list(candidate.analyses.values())
        self.assertEqual(len(entries), len(old_entries) + 1)
        self.assertEqual(entries[1:], old_entries)
        self.assertIn(questions[0], entries[0]["result"])
        self.assertContains(self.client.get(url), questions[0])

    def test_imported_quotes_are_literal_and_saved_with_analysis(self):
        user = get_user_model().objects.create_user(username="quote-recruiter")
        self.client.force_login(user)
        vacancy = Vacancy.objects.create(
            title="Backend", description="Нужен коммерческий опыт.",
            required_skills="Python, Django, Docker Compose", min_experience=3,
        )
        document = Document()
        document.add_paragraph("Кандидат, Разработчик, quote@example.com")
        document.add_paragraph("Общий коммерческий опыт — 4 года.")
        document.add_paragraph("Планирую изучить Docker Compose.")
        document.add_paragraph("Разрабатывал сервисы на Django.")
        buffer = BytesIO()
        document.save(buffer)
        parsed = {
            "name": "Кандидат", "email": "quote@example.com", "position": "Разработчик",
            "experience": 4, "skills": "Python, Django",
            "skill_quotes": {
                "python": "Выдуманная цитата про Python.",
                "django": "Разрабатывал сервисы на Django.",
            },
        }
        with patch("recruitment.views.parse_resume", return_value=parsed):
            upload = self.client.post(reverse("upload_resume"), {
                "resume": SimpleUploadedFile("quotes.docx", buffer.getvalue())
            })
        self.assertRedirects(upload, reverse("dashboard"))
        candidate = Candidate.objects.get()
        candidate.vacancy = vacancy
        candidate.save(update_fields=["vacancy"])
        url = reverse("candidate_analysis", args=[candidate.pk])
        result = (
            "Совпадения: Python, Django.\nВ резюме указаны 4 года коммерческого опыта при требуемых 3.\n"
            "Практический опыт не подтверждён: Docker Compose."
        )
        with patch("recruitment.views.analyze_candidate", return_value=result):
            self.assertRedirects(self.client.post(url), url)

        quotes = CandidateAnalysis.objects.get().snapshot["quotes"]
        self.assertEqual(quotes["0"], [{"label": "Django", "text": "Разрабатывал сервисы на Django."}])
        self.assertEqual(quotes["1"][0]["text"], "Общий коммерческий опыт — 4 года")
        self.assertEqual(quotes["2"][0]["text"], "Планирую изучить Docker Compose")
        Candidate.objects.filter(pk=candidate.pk).update(resume_evidence={})
        history = self.client.get(url)
        self.assertContains(history, "<blockquote>Общий коммерческий опыт — 4 года</blockquote>", html=True)
        self.assertContains(history, "<blockquote>Планирую изучить Docker Compose</blockquote>", html=True)
        self.assertNotContains(history, "Выдуманная цитата")

    def test_history_displays_saved_utc_timestamp_in_moscow(self):
        user = get_user_model().objects.create_user(username="recruiter")
        self.client.force_login(user)
        vacancy = Vacancy.objects.create(title="Разработчик")
        candidate = Candidate.objects.create(name="Кандидат", vacancy=vacancy)
        url = reverse("candidate_analysis", args=[candidate.pk])
        saved_at = datetime(2026, 11, 26, 22, 30, tzinfo=timezone.utc)

        with (
            patch("recruitment.views.analyze_candidate", return_value="Результат анализа"),
            patch("django.utils.timezone.now", return_value=saved_at),
        ):
            response = self.client.post(url)

        self.assertRedirects(response, url)
        self.assertEqual(CandidateAnalysis.objects.get().created_at, saved_at)
        self.assertContains(self.client.get(url), "27.11.2026 01:30")


class VacancyOverviewTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(username="overview-recruiter")
        self.client.force_login(user)
        self.candidate = Candidate.objects.create(
            name="Персональное имя", email="private@example.com", experience=4,
            status=DEFAULT_STATUS, skills="Python, postgres",
            resume_evidence={
                "skills": {"python": "Разрабатывал сервисы на Python."},
                "plans": {"rabbitmq": "Планирую изучить RabbitMQ"},
            },
        )
        self.url = reverse("candidate_analysis", args=[self.candidate.pk])

    def test_unassigned_overview_batches_active_vacancies_and_preserves_history(self):
        commercial = Vacancy.objects.create(
            title="Backend", description="Нужны очереди сообщений и опыт коммерческой разработки.",
            required_skills="Python, PostgreSQL, RabbitMQ, Kubernetes", min_experience=3,
        )
        general = Vacancy.objects.create(
            title="Platform", description="Разработка сервисов.", required_skills="Python", min_experience=5,
        )
        Vacancy.objects.create(title="Closed role", is_active=False)
        raw = {"focus": [
            {"id": commercial.pk, "option": "evidence_2"},
            {"id": general.pk, "option": "Выдуманное утверждение"},
        ]}
        response = json.dumps({"response": json.dumps(raw)}).encode()
        with patch("recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(response)) as send:
            self.assertContains(self.client.get(self.url), "Подходящие вакансии")
            send.assert_not_called()
            self.assertRedirects(self.client.post(self.url), self.url)
            send.assert_called_once()
        prompt = json.loads(send.call_args.args[0].data)["prompt"]
        self.assertIn(commercial.description, prompt)
        self.assertIn(general.description, prompt)
        self.assertNotIn("Closed role", prompt)
        self.assertNotIn(self.candidate.name, prompt)
        self.assertNotIn(self.candidate.email, prompt)

        entry = self.candidate.analyses.get()
        self.assertEqual(entry.snapshot["kind"], "vacancy_overview")
        results = {item["id"]: item for item in entry.snapshot["vacancies"]}
        backend = results[commercial.pk]
        self.assertEqual(backend["matched"], ["Python", "PostgreSQL"])
        self.assertEqual(backend["unlisted"], ["Kubernetes"])
        self.assertEqual(backend["unconfirmed"], ["PostgreSQL", "RabbitMQ"])
        self.assertIsNone(backend["experience_shortfall"])
        self.assertIn("Коммерческий стаж не указан", backend["experience_note"])
        self.assertIn("упомянут в планах обучения", backend["explanation"])
        self.assertEqual(results[general.pk]["experience_shortfall"], 1)
        self.assertNotIn("Выдуманное утверждение", results[general.pk]["explanation"])
        self.assertContains(self.client.get(self.url), "Планирую изучить RabbitMQ")
        self.candidate.refresh_from_db()
        self.assertIsNone(self.candidate.vacancy_id)
        self.assertEqual(self.candidate.status, DEFAULT_STATUS)

        commercial.is_active = False
        commercial.save(update_fields=["is_active"])
        current = self.client.get(self.url)
        self.assertEqual([item["id"] for item in current.context["comparisons"]], [general.pk])
        self.assertContains(current, "Планирую изучить RabbitMQ")

    def test_empty_overview_and_manual_assignment_then_detailed_analysis(self):
        with patch("recruitment.ai_service.urllib.request.urlopen") as send:
            self.assertContains(self.client.get(self.url), "Активных вакансий пока нет.")
            self.assertContains(self.client.post(self.url), "Активных вакансий пока нет.")
            send.assert_not_called()
        self.assertFalse(self.candidate.analyses.exists())

        vacancy = Vacancy.objects.create(title="Backend", required_skills="Python")
        assignment = reverse("candidate_matching", args=[self.candidate.pk])
        self.assertRedirects(
            self.client.post(assignment, {"vacancy_id": vacancy.pk, "return_to": "analysis"}), self.url,
        )
        with patch("recruitment.views.analyze_candidate", return_value="Подробный результат") as analyze:
            self.assertRedirects(self.client.post(self.url, {"analysis_mode": "detail"}), self.url)
            analyze.assert_called_once()
        self.assertEqual(self.candidate.analyses.get().vacancy_title, vacancy.title)
        self.candidate.refresh_from_db()
        self.assertEqual(self.candidate.vacancy_id, vacancy.pk)
        self.assertEqual(self.candidate.status, DEFAULT_STATUS)


class CandidateAnalysisTests(SimpleTestCase):
    def test_unknown_experience_is_reported_without_a_numeric_shortfall(self):
        candidate = Candidate(
            skills="Python",
            vacancy=Vacancy(required_skills="Python", min_experience=3),
        )
        response = json.dumps({"response": '{"questions": []}'}).encode()
        with patch("recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(response)):
            report = analyze_candidate(candidate)
        self.assertIn("Стаж не указан. Требуемый стаж: 3 г.", report)
        self.assertIn("Соответствие требованию по стажу пока нельзя проверить.", report)
        self.assertNotIn("не хватает", report)

    def test_report_uses_commercial_experience_declared_in_resume(self):
        declaration = "Общий коммерческий опыт — 4 года."
        self.assertEqual(declared_commercial_experience(declaration), 4)
        self.assertIsNone(declared_commercial_experience("Общий опыт — 4 года."))
        self.assertIsNone(declared_commercial_experience("Коммерческий стаж — 4 года и 3 месяца."))
        candidate = Candidate(
            experience=8,
            commercial_experience=declared_commercial_experience(declaration),
            skills="Python",
        )
        vacancy = Vacancy(
            description="Требуется коммерческий опыт.",
            required_skills="Python",
            min_experience=3,
        )
        candidate.vacancy = vacancy
        for minimum in (3, 5):
            with self.subTest(minimum=minimum):
                vacancy.min_experience = minimum
                response = json.dumps({"response": '{"questions": []}'}).encode()
                with patch("recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(response)):
                    report = analyze_candidate(candidate)
                self.assertIn(f"В резюме указаны 4 года коммерческого опыта при требуемых {minimum}.", report)
                self.assertNotIn("Какая часть указанного стажа", report)
                self.assertEqual("До минимального стажа не хватает 1 г." in report, minimum == 5)

    def test_report_uses_comparison_for_skills_and_experience_gaps(self):
        candidate = Candidate(
            experience=4,
            commercial_experience=4,
            skills="Python, Django, Git, Docker Compose, PostgreSQL, Redis, Celery",
        )
        cases = (
            ("Python, Django, Git, Docker Compose", 3, "4 из 4", [], 0),
            ("Python, RabbitMQ, Kubernetes", 5, "1 из 3", ["RabbitMQ", "Kubernetes"], 1),
        )
        questions = ["Как тестируете код?", "Как находите ошибки?", "Как проверяете результат?"]
        response = json.dumps({"response": json.dumps({"questions": questions})}).encode()
        for required, years, count, missing, shortfall in cases:
            with self.subTest(required=required):
                candidate.vacancy = Vacancy(
                    required_skills=required, min_experience=years,
                    description="Требуется коммерческий опыт.",
                )
                with patch("recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(response)) as send:
                    report = analyze_candidate(candidate)

                payload = json.loads(send.call_args.args[0].data)
                self.assertIn(f'"missing": {json.dumps(missing)}', payload["prompt"])
                self.assertIn(f'"experience_shortfall": {shortfall}', payload["prompt"])
                self.assertIn(count, report)
                self.assertNotIn("Какая часть указанного стажа относится к коммерческой работе?", report)
                for unrelated in ("PostgreSQL", "Redis", "Celery"):
                    self.assertNotIn(unrelated, report)
                if missing:
                    self.assertIn("Практический опыт не подтверждён: RabbitMQ, Kubernetes.", report)
                    self.assertIn("До минимального стажа не хватает 1 г.", report)
                else:
                    self.assertIn("По указанным требованиям пробелов не выявлено.", report)


def sample_resume():
    document = Document()
    document.add_paragraph("Рабочие заметки")
    table = document.add_table(rows=3, cols=1)
    table.cell(0, 0).text = "Студия А, разработчик | январь 2019 — декабрь 2020"
    table.cell(1, 0).text = "Команда Б, разработчик | 07.2020 – 06.2021"
    table.cell(2, 0).text = "Бюро В, фриланс | 2022-01 — 2023-06"
    document.add_paragraph("Инструменты в деле")
    document.add_paragraph("Использовал Docker в проекте и писал сервисы на Python.")
    document.add_paragraph("Планирую изучить Docker и Kubernetes.")
    document.add_paragraph("Учёба | 09.2014 — 06.2018")
    buffer = BytesIO()
    document.save(buffer)
    return SimpleUploadedFile("sample.docx", buffer.getvalue())


class ResumeParsingTests(SimpleTestCase):
    def test_import_recovers_stack_skills_omitted_or_miscited_by_ollama(self):
        document = Document()
        for line in (
            "Локально поднимал сервисы через Docker Compose.",
            "В команде использовал Git.",
            "Разрабатывал интеграции через HTTP API.",
            "В учебном проекте использовал SQLite.",
            "Технический стек",
            "Docker, Docker Compose, Git, SQLite.",
            "Планы обучения",
            "Планирую изучить Kubernetes и RabbitMQ.",
        ):
            document.add_paragraph(line)
        buffer = BytesIO()
        document.save(buffer)
        text = extract_resume_text(SimpleUploadedFile("complex_test_resume.docx", buffer.getvalue()))
        extracted = {
            "name": "",
            "email": "",
            "position": "",
            "work_period_ids": [],
            "skill_evidence": [
                {"skill": "Docker", "quote": "Локально поднимал сервисы через Docker Compose."},
                {"skill": "Git", "quote": "Разрабатывал интеграции через HTTP API."},
                {"skill": "SQLite", "quote": "В учебном проекте использовал SQLite."},
                {"skill": "Kubernetes", "quote": "изучить Kubernetes и RabbitMQ"},
                {"skill": "RabbitMQ", "quote": "изучить Kubernetes и RabbitMQ"},
            ],
        }
        response = json.dumps({"response": json.dumps(extracted)}).encode()
        with patch("recruitment.ai_service.urllib.request.urlopen", return_value=BytesIO(response)):
            result = parse_resume(text)

        self.assertCountEqual(
            result["skills"].split(", "), ["Docker", "Docker Compose", "Git", "SQLite"]
        )

    def test_document_order_and_work_months(self):
        text = extract_resume_text(sample_resume())
        self.assertLess(text.index("Бюро В"), text.index("Инструменты в деле"))
        periods = [
            {**match.groupdict(), "text": match.group()}
            for match in WORK_RANGE.finditer(text)
        ]
        self.assertEqual(len(periods), 4)
        evidence = {
            "work_period_ids": [1, 2, 3, 2, 99],
            "skill_evidence": [
                {"skill": "Docker", "quote": "Использовал Docker в проекте"},
                {"skill": "Python", "quote": "писал сервисы на Python"},
                {"skill": "Kubernetes", "quote": "изучить Docker и Kubernetes"},
                {"skill": "Redis", "quote": "использовал Redis"},
            ],
        }
        facts = resume_facts(text, periods, evidence, date(2026, 11, 26))
        self.assertEqual(facts["experience_months"], 48)
        self.assertEqual(facts["experience"], 4)
        self.assertEqual(facts["work_periods"], [period["text"] for period in periods[:3]])
        self.assertEqual(facts["skills"], "Docker, Python")

    def test_open_and_invalid_periods(self):
        text = "Jun 2026 – present\n12.2026 – 01.2027\n12.2025 – 01.2025"
        periods = [
            {**match.groupdict(), "text": match.group()}
            for match in WORK_RANGE.finditer(text)
        ]
        facts = resume_facts(text, periods, {"work_period_ids": [1, 2, 3]}, date(2026, 11, 26))
        self.assertEqual(facts["experience_months"], 6)
        self.assertEqual(facts["experience"], 0)
        self.assertEqual(facts["work_periods"], ["Jun 2026 – present"])
        self.assertIsNone(resume_facts("", [], {}, date(2026, 11, 26))["experience"])
