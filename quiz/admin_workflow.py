"""Plain-language helpers for running a quiz from the admin.

Shared by QuizAdmin (the quiz page) and the admin home dashboard, so both
always agree on what the "next step" for a quiz is.
"""
from django.conf import settings
from django.urls import reverse

from .models import Attempt, Quiz

STEPS = [
    (Quiz.STATUS_DRAFT, "Draft"),
    (Quiz.STATUS_PRE_OPEN, "Pre-test open"),
    (Quiz.STATUS_PRE_CLOSED, "Workshop session"),
    (Quiz.STATUS_POST_OPEN, "Post-test open"),
    (Quiz.STATUS_CLOSED, "Closed"),
]

STATUS_BADGE = {
    Quiz.STATUS_DRAFT: "text-bg-secondary",
    Quiz.STATUS_PRE_OPEN: "text-bg-success",
    Quiz.STATUS_PRE_CLOSED: "text-bg-warning",
    Quiz.STATUS_POST_OPEN: "text-bg-success",
    Quiz.STATUS_CLOSED: "text-bg-dark",
}

# Order matters: it's the order the buttons appear in.
TRANSITIONS = {
    "open_pre": {
        "label": "Open pre-test",
        "explain": "Participants can start the pre-test from the quiz link.",
        "danger": False,
    },
    "close_pre": {
        "label": "Close pre-test",
        "explain": "Do this when the workshop session is about to start. Anyone still "
                   "answering is submitted automatically with the answers they have.",
        "danger": True,
    },
    "open_post": {
        "label": "Open post-test",
        "explain": "Participants can start the post-test from the same quiz link.",
        "danger": False,
    },
    "close": {
        "label": "Close quiz",
        "explain": "Ends the quiz. Anyone still answering is submitted automatically, and the "
                   "link stops accepting answers. This can't be undone.",
        "danger": True,
    },
}


def can_transition(quiz, action):
    return {
        "open_pre": quiz.can_open_pre,
        "close_pre": quiz.can_close_pre,
        "open_post": quiz.can_open_post,
        "close": quiz.can_close,
    }[action]()


def public_link(quiz):
    return f"{settings.SITE_URL.rstrip('/')}/q/{quiz.code}/"


def change_url(quiz, tab=None):
    url = reverse("admin:quiz_quiz_change", args=[quiz.pk])
    return f"{url}#{tab}-tab" if tab else url


def answer_key_url(quiz):
    return reverse("admin:quiz_quiz_answer_key", args=[quiz.pk])


def transition_url(quiz, action):
    return reverse("admin:quiz_quiz_transition", args=[quiz.pk, action])


def monitor_url(quiz):
    return reverse("admin:quiz_quiz_monitor", args=[quiz.pk])


def reports_url(quiz):
    return f"{reverse('reports:dashboard')}?quiz={quiz.pk}"


def missing_answer_orders(quiz):
    return list(
        quiz.questions.exclude(options__is_correct=True).order_by("order").values_list("order", flat=True)
    )


def allowed_transitions(quiz):
    return [
        {"action": action, "url": transition_url(quiz, action), **info}
        for action, info in TRANSITIONS.items()
        if can_transition(quiz, action)
    ]


def next_step(quiz):
    """The single most useful thing to do with this quiz right now."""
    if quiz.status == Quiz.STATUS_DRAFT:
        if not quiz.questions.exists():
            return {
                "label": "Add questions",
                "url": change_url(quiz, "questions-answers"),
                "hint": "This quiz has no questions yet. Upload them from Excel or add them one by one.",
            }
        missing = missing_answer_orders(quiz)
        if missing:
            return {
                "label": "Set correct answers",
                "url": answer_key_url(quiz),
                "hint": "Every question needs a correct answer before the pre-test can open.",
            }
        action = "open_pre"
    elif quiz.status == Quiz.STATUS_PRE_OPEN:
        action = "close_pre"
    elif quiz.status == Quiz.STATUS_PRE_CLOSED:
        action = "open_post"
    elif quiz.status == Quiz.STATUS_POST_OPEN:
        action = "close"
    else:
        return {
            "label": "View results",
            "url": reports_url(quiz),
            "hint": "The quiz is closed. Results and the Excel export are in Results & reports.",
        }
    info = TRANSITIONS[action]
    return {"label": info["label"], "url": transition_url(quiz, action), "hint": info["explain"], "action": action}


def stepper(quiz):
    order = [status for status, _ in STEPS]
    current = order.index(quiz.status) if quiz.status in order else 0
    steps = []
    for i, (_, label) in enumerate(STEPS):
        state = "done" if i < current else "current" if i == current else "todo"
        if quiz.status == Quiz.STATUS_CLOSED and i == current:
            state = "done"
        steps.append({"label": label, "state": state})
    return steps


def phase_counts(quiz, phase=None):
    phase = phase or quiz.current_phase()
    if not phase:
        return None
    qs = quiz.attempts.filter(phase=phase)
    return {
        "joined": qs.count(),
        "in_progress": qs.filter(status=Attempt.STATUS_IN_PROGRESS).count(),
        "submitted": qs.filter(status=Attempt.STATUS_SUBMITTED).count(),
    }


def submitted_counts(quiz):
    qs = quiz.attempts.filter(status=Attempt.STATUS_SUBMITTED)
    return {
        "pre": qs.filter(phase=Attempt.PHASE_PRE).count(),
        "post": qs.filter(phase=Attempt.PHASE_POST).count(),
    }


def card(quiz):
    """Everything the dashboard card and the quiz page's Run tab need."""
    nxt = next_step(quiz)
    return {
        "quiz": quiz,
        "status_label": quiz.get_status_display(),
        "badge": STATUS_BADGE.get(quiz.status, "text-bg-secondary"),
        "next": nxt,
        "others": [t for t in allowed_transitions(quiz) if t["action"] != nxt.get("action")],
        "steps": stepper(quiz),
        "link": public_link(quiz),
        "live": phase_counts(quiz),
        "submitted": submitted_counts(quiz) if quiz.status != Quiz.STATUS_DRAFT else None,
        "missing": missing_answer_orders(quiz),
        "question_count": quiz.questions.count(),
        "change_url": change_url(quiz),
        "answer_key_url": answer_key_url(quiz),
        "monitor_url": monitor_url(quiz),
        "reports_url": reports_url(quiz),
        "is_closed": quiz.status == Quiz.STATUS_CLOSED,
    }
