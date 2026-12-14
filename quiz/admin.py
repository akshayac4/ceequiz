import io

import openpyxl
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.urls import path, reverse
from django.template.loader import render_to_string
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from . import admin_workflow as workflow
from .models import Answer, Attempt, District, Option, Participant, Question, Quiz, School, generate_quiz_code

admin.site.site_header = "CEE Quiz — Admin"
admin.site.site_title = "CEE Quiz Admin"
admin.site.index_title = "Quizzes"

UPLOAD_COLUMNS = [
    "order", "question_gu", "question_en",
    "A_gu", "A_en", "B_gu", "B_en",
    "C_gu", "C_en", "D_gu", "D_en",
    "correct",
]


@admin.register(District)
class DistrictAdmin(admin.ModelAdmin):
    list_display = ["name_en", "name_gu", "active"]
    list_editable = ["active"]
    search_fields = ["name_en", "name_gu"]


@admin.register(School)
class SchoolAdmin(admin.ModelAdmin):
    list_display = ["name", "district", "udise_code"]
    list_filter = ["district"]
    search_fields = ["name", "udise_code"]


class OptionInline(admin.TabularInline):
    model = Option
    extra = 4
    max_num = 4
    fields = ["label", "text_gu", "text_en", "is_correct"]


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    list_display = ["quiz", "order", "text_en", "has_correct_option"]
    list_filter = ["quiz"]
    inlines = [OptionInline]
    ordering = ["quiz", "order"]

    def has_correct_option(self, obj):
        return obj.options.filter(is_correct=True).exists()
    has_correct_option.boolean = True

    # Questions are managed from their quiz's page, so after saving one, go back
    # there instead of to the bare question list.
    def _back_to_quiz(self, request, obj, response):
        if "_continue" in request.POST or "_addanother" in request.POST or "_popup" in request.POST:
            return response
        return redirect(workflow.change_url(obj.quiz, "questions-answers"))

    def response_add(self, request, obj, post_url_continue=None):
        return self._back_to_quiz(request, obj, super().response_add(request, obj, post_url_continue))

    def response_change(self, request, obj):
        return self._back_to_quiz(request, obj, super().response_change(request, obj))


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    list_display = ["title_en", "district", "status_badge", "audience", "created_at", "next_step_link"]
    list_display_links = ["title_en"]
    list_filter = ["status", "audience", "district"]
    search_fields = ["title_en", "title_gu", "code", "event_name"]
    readonly_fields = ["code", "run_panel", "questions_panel", "duplicate_box"]
    actions = ["duplicate_quiz"]

    DETAIL_FIELDS = [
        "title_gu", "title_en", "code", "event_name", "district", "audience",
        "duration_minutes", "phase_closes_at",
        "instructions_gu", "instructions_en",
    ]

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return [("Details", {"fields": [f for f in self.DETAIL_FIELDS if f != "code"]})]
        # Jazzmin shows each fieldset as a tab, in this order. "Run the quiz"
        # comes first because that's what admins open a quiz for on the day.
        return [
            ("Run the quiz", {"classes": ["ceq-wide"], "fields": ["run_panel"]}),
            ("Questions & answers", {"classes": ["ceq-wide"], "fields": ["questions_panel"]}),
            ("Details", {"fields": self.DETAIL_FIELDS + ["duplicate_box"]}),
        ]

    # -- list page -----------------------------------------------------------------

    @admin.display(description="Status", ordering="status")
    def status_badge(self, obj):
        badge = workflow.STATUS_BADGE.get(obj.status, "text-bg-secondary")
        return format_html('<span class="badge {}">{}</span>', badge, obj.get_status_display())

    @admin.display(description="Next step")
    def next_step_link(self, obj):
        step = workflow.next_step(obj)
        return format_html('<a class="btn btn-sm btn-outline-success" href="{}">{}</a>', step["url"], step["label"])

    # -- quiz page panels ----------------------------------------------------------

    @admin.display(description="Run the quiz")
    def run_panel(self, obj):
        if not obj.pk:
            return "Save the quiz first."
        return mark_safe(render_to_string("admin/quiz/_run_panel.html", {"c": workflow.card(obj)}))

    @admin.display(description="Questions & answers")
    def questions_panel(self, obj):
        if not obj.pk:
            return "Save the quiz first."
        questions = []
        for q in obj.questions.prefetch_related("options").order_by("order"):
            correct = next((o.label for o in q.options.all() if o.is_correct), None)
            questions.append({
                "order": q.order,
                "text": q.text_en or q.text_gu,
                "correct": correct,
                "edit_url": reverse("admin:quiz_question_change", args=[q.pk]),
            })
        return mark_safe(render_to_string("admin/quiz/_questions_panel.html", {
            "questions": questions,
            "missing": sum(1 for q in questions if not q["correct"]),
            "answer_key_url": workflow.answer_key_url(obj),
            "template_url": reverse("admin:quiz_quiz_question_template"),
            "upload_url": reverse("admin:quiz_quiz_upload_questions", args=[obj.pk]),
            "add_url": f"{reverse('admin:quiz_question_add')}?quiz={obj.pk}",
        }))

    @admin.display(description="Reuse for another district")
    def duplicate_box(self, obj):
        if not obj.pk:
            return "Save the quiz first."
        url = reverse("admin:quiz_quiz_duplicate", args=[obj.pk])
        return format_html(
            '<a class="btn btn-outline-success btn-sm" href="{}">'
            '<i class="fas fa-copy me-1"></i>Duplicate this quiz</a>'
            '<span class="text-muted d-block mt-1 small">Copies all questions and answers as a new draft. '
            'Pick a different district (and title) on the copy.</span>',
            url,
        )

    # -- extra admin URLs ----------------------------------------------------------

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path("<int:pk>/transition/<str:action>/", self.admin_site.admin_view(self.transition_view), name="quiz_quiz_transition"),
            path("<int:pk>/monitor.json", self.admin_site.admin_view(self.monitor_view), name="quiz_quiz_monitor"),
            path("<int:pk>/answer-key/", self.admin_site.admin_view(self.answer_key_view), name="quiz_quiz_answer_key"),
            path("<int:pk>/upload-questions/", self.admin_site.admin_view(self.upload_questions_view), name="quiz_quiz_upload_questions"),
            path("question-template.xlsx", self.admin_site.admin_view(self.template_view), name="quiz_quiz_question_template"),
            path("<int:pk>/duplicate/", self.admin_site.admin_view(self.duplicate_view), name="quiz_quiz_duplicate"),
        ]
        return custom + urls

    def duplicate_view(self, request, pk):
        quiz = self.get_object(request, pk)
        if quiz is None:
            messages.error(request, "Quiz not found.")
            return redirect("admin:quiz_quiz_changelist")
        new_quiz = self._duplicate(quiz)
        messages.success(request, "Duplicated as a new draft. Pick the district and tweak the title on the Details tab.")
        return redirect(workflow.change_url(new_quiz, "details"))

    def transition_view(self, request, pk, action):
        """GET shows a confirm screen; only POST changes the quiz's status."""
        quiz = self.get_object(request, pk)
        if quiz is None:
            messages.error(request, "Quiz not found.")
            return redirect("admin:quiz_quiz_changelist")
        if not self.has_change_permission(request, quiz):
            raise PermissionDenied
        if action not in workflow.TRANSITIONS or not workflow.can_transition(quiz, action):
            messages.error(request, "That step isn't available for this quiz right now.")
            return redirect(workflow.change_url(quiz, "run-the-quiz"))

        if request.method != "POST":
            phase = quiz.current_phase()
            in_progress = (
                quiz.attempts.filter(phase=phase, status=Attempt.STATUS_IN_PROGRESS).count() if phase else 0
            )
            return render(request, "admin/quiz/confirm_transition.html", {
                **self.admin_site.each_context(request),
                "title": f"{workflow.TRANSITIONS[action]['label']}?",
                "quiz": quiz,
                "step": workflow.TRANSITIONS[action],
                "in_progress": in_progress,
                "cancel_url": workflow.change_url(quiz, "run-the-quiz"),
                "opts": self.model._meta,
            })

        if action == "open_pre":
            quiz.status = Quiz.STATUS_PRE_OPEN
        elif action == "close_pre":
            quiz.status = Quiz.STATUS_PRE_CLOSED
            for attempt in quiz.attempts.filter(phase=Attempt.PHASE_PRE, status=Attempt.STATUS_IN_PROGRESS):
                attempt.auto_submit(Attempt.REASON_ADMIN_CLOSE)
        elif action == "open_post":
            quiz.status = Quiz.STATUS_POST_OPEN
        elif action == "close":
            quiz.status = Quiz.STATUS_CLOSED
            for attempt in quiz.attempts.filter(phase=Attempt.PHASE_POST, status=Attempt.STATUS_IN_PROGRESS):
                attempt.auto_submit(Attempt.REASON_ADMIN_CLOSE)
        quiz.save()
        messages.success(request, f"Done. The quiz is now: {quiz.get_status_display()}.")
        return redirect(workflow.change_url(quiz, "run-the-quiz"))

    def monitor_view(self, request, pk):
        quiz = self.get_object(request, pk)
        counts = workflow.phase_counts(quiz) if quiz else None
        return JsonResponse(counts or {"joined": 0, "in_progress": 0, "submitted": 0})

    def answer_key_view(self, request, pk):
        """Tick the correct option for every question on one page."""
        quiz = self.get_object(request, pk)
        if quiz is None:
            messages.error(request, "Quiz not found.")
            return redirect("admin:quiz_quiz_changelist")
        questions = list(quiz.questions.prefetch_related("options").order_by("order"))

        if request.method == "POST":
            if not self.has_change_permission(request, quiz):
                raise PermissionDenied
            changed = 0
            for q in questions:
                picked = request.POST.get(f"q{q.pk}")
                if picked not in {o.label for o in q.options.all()}:
                    continue
                for option in q.options.all():
                    should_be = option.label == picked
                    if option.is_correct != should_be:
                        option.is_correct = should_be
                        option.save(update_fields=["is_correct"])
                        changed += 1
            still_missing = workflow.missing_answer_orders(quiz)
            if still_missing:
                messages.warning(
                    request,
                    "Saved. These questions still have no correct answer: "
                    + ", ".join(str(n) for n in still_missing) + ".",
                )
                return redirect("admin:quiz_quiz_answer_key", quiz.pk)
            messages.success(request, "Saved. Every question has a correct answer.")
            return redirect(workflow.change_url(quiz, "run-the-quiz"))

        rows = []
        for q in questions:
            options = sorted(q.options.all(), key=lambda o: o.label)
            rows.append({
                "question": q,
                "text": q.text_en or q.text_gu,
                "text_gu": q.text_gu if q.text_en else "",
                "options": options,
                "missing": not any(o.is_correct for o in options),
                "edit_url": reverse("admin:quiz_question_change", args=[q.pk]),
            })
        return render(request, "admin/quiz/answer_key.html", {
            **self.admin_site.each_context(request),
            "title": f"Correct answers: {quiz}",
            "quiz": quiz,
            "rows": rows,
            "started": quiz.status != Quiz.STATUS_DRAFT,
            "back_url": workflow.change_url(quiz, "questions-answers"),
            "opts": self.model._meta,
        })

    def template_view(self, request):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Questions"
        ws.append(UPLOAD_COLUMNS)
        ws.append([
            1, "ગુજરાતી પ્રશ્ન?", "Sample question?",
            "વિકલ્પ A", "Option A", "વિકલ્પ B", "Option B",
            "વિકલ્પ C", "Option C", "વિકલ્પ D", "Option D",
            "A",
        ])
        buf = io.BytesIO()
        wb.save(buf)
        response = HttpResponse(buf.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        response["Content-Disposition"] = 'attachment; filename="ceequiz_question_template.xlsx"'
        return response

    def _upload_context(self, request, quiz):
        context = {**self.admin_site.each_context(request), "quiz": quiz, "title": f"Upload questions — {quiz}"}
        return context

    def upload_questions_view(self, request, pk):
        quiz = self.get_object(request, pk)
        if quiz is None:
            messages.error(request, "Quiz not found.")
            return redirect("admin:quiz_quiz_changelist")

        if request.method == "POST" and request.FILES.get("file"):
            errors = []
            rows = []
            wb = openpyxl.load_workbook(request.FILES["file"], data_only=True)
            ws = wb.active
            header = [str(c.value).strip() if c.value else "" for c in next(ws.iter_rows(min_row=1, max_row=1))]
            if header != UPLOAD_COLUMNS:
                errors.append(f"Header row must be exactly: {', '.join(UPLOAD_COLUMNS)}")
            else:
                for i, row in enumerate(ws.iter_rows(min_row=2), start=2):
                    values = [c.value for c in row]
                    if all(v in (None, "") for v in values):
                        continue
                    record = dict(zip(UPLOAD_COLUMNS, values))
                    row_errors = []
                    try:
                        record["order"] = int(record["order"])
                    except (TypeError, ValueError):
                        row_errors.append("order must be a number")
                    if not record.get("question_gu"):
                        row_errors.append("question_gu is required")
                    for label in ["A", "B", "C", "D"]:
                        if not record.get(f"{label}_gu"):
                            row_errors.append(f"{label}_gu is required")
                    correct = str(record.get("correct") or "").strip().upper()
                    if correct not in ["A", "B", "C", "D"]:
                        row_errors.append("correct must be one of A/B/C/D")
                    record["correct"] = correct
                    if row_errors:
                        errors.append(f"Row {i}: " + "; ".join(row_errors))
                    else:
                        rows.append(record)

            if errors:
                for e in errors:
                    messages.error(request, e)
                return render(request, "admin/quiz/upload_questions.html", self._upload_context(request, quiz))

            for record in rows:
                question, _ = Question.objects.update_or_create(
                    quiz=quiz, order=record["order"],
                    defaults={"text_gu": record["question_gu"], "text_en": record.get("question_en") or ""},
                )
                for label in ["A", "B", "C", "D"]:
                    Option.objects.update_or_create(
                        question=question, label=label,
                        defaults={
                            "text_gu": record[f"{label}_gu"],
                            "text_en": record.get(f"{label}_en") or "",
                            "is_correct": label == record["correct"],
                        },
                    )
            messages.success(request, f"Imported {len(rows)} question(s).")
            return redirect(workflow.change_url(quiz, "questions-answers"))

        return render(request, "admin/quiz/upload_questions.html", self._upload_context(request, quiz))

    def _duplicate(self, quiz):
        questions = list(quiz.questions.prefetch_related("options"))
        quiz.pk = None
        quiz.code = generate_quiz_code()
        quiz.status = Quiz.STATUS_DRAFT
        quiz.title_en = f"{quiz.title_en} (copy)"
        quiz.title_gu = f"{quiz.title_gu} (copy)"
        quiz.save()
        for q in questions:
            options = list(q.options.all())
            q.pk = None
            q.quiz = quiz
            q.save()
            for opt in options:
                opt.pk = None
                opt.question = q
                opt.save()
        return quiz

    def duplicate_quiz(self, request, queryset):
        for quiz in queryset:
            self._duplicate(quiz)
        messages.success(request, "Quiz duplicated as a new draft.")
    duplicate_quiz.short_description = "Duplicate selected quiz"


@admin.register(Participant)
class ParticipantAdmin(admin.ModelAdmin):
    list_display = ["name", "mobile", "district", "school_name", "designation", "created_at"]
    search_fields = ["name", "mobile", "school_name"]
    list_filter = ["district"]


@admin.register(Attempt)
class AttemptAdmin(admin.ModelAdmin):
    list_display = ["participant", "quiz", "phase", "status", "score", "total", "submitted_at"]
    list_filter = ["quiz", "phase", "status"]
    search_fields = ["participant__name", "participant__mobile"]


@admin.register(Answer)
class AnswerAdmin(admin.ModelAdmin):
    list_display = ["attempt", "question", "option", "is_correct", "locked"]
    list_filter = ["is_correct", "locked"]
