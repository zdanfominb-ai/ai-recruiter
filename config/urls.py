
from django.contrib import admin
from django.urls import path
from recruitment.batch_views import create_resume_batch, resume_batch, resume_batch_state
from recruitment.overview_views import overview
from recruitment.task_views import complete_task, delete_task, task_form, tasks
from recruitment.interview_views import cancel_interview, interview_form, interview_questions, interviews
from recruitment.views import (
    dashboard,
    add_candidate,
    edit_candidate,
    delete_candidate,
    vacancies,
    add_vacancy,
    edit_vacancy,
    delete_vacancy,
    candidate_analysis,
    upload_resume,
    candidate_matching,
    update_candidate_status,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', overview, name='overview'),
    path('candidates/', dashboard, name='dashboard'),
    path('tasks/', tasks, name='tasks'),
    path('tasks/add/', task_form, name='add_task'),
    path('tasks/<uuid:task_id>/', task_form, name='edit_task'),
    path('tasks/<uuid:task_id>/complete/', complete_task, name='complete_task'),
    path('tasks/<uuid:task_id>/delete/', delete_task, name='delete_task'),
    path('interviews/', interviews, name='interviews'),
    path('interviews/add/', interview_form, name='add_interview'),
    path('interviews/<uuid:interview_id>/', interview_form, name='edit_interview'),
    path('interviews/<uuid:interview_id>/cancel/', cancel_interview, name='cancel_interview'),
    path('interviews/<uuid:interview_id>/questions/', interview_questions, name='interview_questions'),

    path('candidates/add/', add_candidate, name='add_candidate'),
    path('candidates/<int:candidate_id>/edit/', edit_candidate, name='edit_candidate'),
    path('candidates/<int:candidate_id>/delete/', delete_candidate, name='delete_candidate'),
    path('candidates/<int:candidate_id>/status/', update_candidate_status, name='update_candidate_status'),

    path('vacancies/', vacancies, name='vacancies'),
    path('vacancies/add/', add_vacancy, name='add_vacancy'),
    path('vacancies/<int:vacancy_id>/edit/', edit_vacancy, name='edit_vacancy'),
    path('vacancies/<int:vacancy_id>/delete/', delete_vacancy, name='delete_vacancy'),
        path(
        'candidates/<int:candidate_id>/analysis/',
        candidate_analysis,
        name='candidate_analysis'
    ),
    path('candidates/<int:candidate_id>/matching/', candidate_matching, name='candidate_matching'),
    path('resume/upload/', upload_resume, name='upload_resume'),
    path('resume/batches/', create_resume_batch, name='create_resume_batch'),
    path('resume/batches/<uuid:batch_id>/', resume_batch, name='resume_batch'),
    path('resume/batches/<uuid:batch_id>/state/', resume_batch_state, name='resume_batch_state'),
]
