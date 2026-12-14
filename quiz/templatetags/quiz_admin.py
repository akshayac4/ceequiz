from django import template
from django.db.models import Case, IntegerField, Value, When

from .. import admin_workflow as workflow
from ..models import Quiz

register = template.Library()

# Live quizzes first, then ones waiting on a step, then drafts, then closed.
STATUS_RANK = Case(
    When(status=Quiz.STATUS_PRE_OPEN, then=Value(0)),
    When(status=Quiz.STATUS_POST_OPEN, then=Value(0)),
    When(status=Quiz.STATUS_PRE_CLOSED, then=Value(1)),
    When(status=Quiz.STATUS_DRAFT, then=Value(2)),
    default=Value(3),
    output_field=IntegerField(),
)
RECENT_CLOSED = 6


@register.inclusion_tag("admin/quiz/_dashboard_cards.html")
def quiz_dashboard_cards():
    quizzes = Quiz.objects.select_related("district").annotate(rank=STATUS_RANK).order_by("rank", "-created_at")
    open_ones = [q for q in quizzes if q.status != Quiz.STATUS_CLOSED]
    closed = [q for q in quizzes if q.status == Quiz.STATUS_CLOSED][:RECENT_CLOSED]
    return {"cards": [workflow.card(q) for q in open_ones + closed]}
