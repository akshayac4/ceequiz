from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Answer, Attempt, District, Option, Participant, Question, Quiz


def make_quiz(status=Quiz.STATUS_DRAFT, duration_minutes=None):
    quiz = Quiz.objects.create(
        title_gu="ટેસ્ટ ક્વિઝ", title_en="Test Quiz", status=status, duration_minutes=duration_minutes
    )
    for order in range(1, 3):
        q = Question.objects.create(quiz=quiz, order=order, text_gu=f"પ્રશ્ન {order}", text_en=f"Question {order}")
        for label in ["A", "B", "C", "D"]:
            Option.objects.create(question=q, label=label, text_gu=label, text_en=label, is_correct=(label == "A"))
    return quiz


class QuizLifecycleTests(TestCase):
    def setUp(self):
        self.district = District.objects.create(name_en="Ahmedabad", name_gu="અમદાવાદ")

    def test_draft_shows_not_open(self):
        quiz = make_quiz(status=Quiz.STATUS_DRAFT)
        resp = self.client.get(reverse("quiz:entry", args=[quiz.code]))
        self.assertContains(resp, "હજુ ઉપલબ્ધ નથી")

    def test_closed_shows_ended(self):
        quiz = make_quiz(status=Quiz.STATUS_CLOSED)
        resp = self.client.get(reverse("quiz:entry", args=[quiz.code]))
        self.assertContains(resp, "આ કસોટી પૂર્ણ થઈ ગઈ છે")

    def test_pre_closed_shows_waiting(self):
        quiz = make_quiz(status=Quiz.STATUS_PRE_CLOSED)
        resp = self.client.get(reverse("quiz:entry", args=[quiz.code]))
        self.assertContains(resp, "ટૂંક સમયમાં શરૂ થશે")

    def test_cannot_open_pre_without_correct_options(self):
        quiz = make_quiz(status=Quiz.STATUS_DRAFT)
        Option.objects.filter(question__quiz=quiz).update(is_correct=False)
        self.assertFalse(quiz.can_open_pre())


class PreTestFlowTests(TestCase):
    def setUp(self):
        self.district = District.objects.create(name_en="Ahmedabad", name_gu="અમદાવાદ")
        self.quiz = make_quiz(status=Quiz.STATUS_PRE_OPEN, duration_minutes=10)

    def _start(self):
        resp = self.client.post(
            reverse("quiz:start_attempt", args=[self.quiz.code]),
            {
                "name": "Teacher One",
                "district": self.district.id,
                "mobile": "9876543210",
                "school_name": "Test School",
                "designation": "Teacher",
            },
        )
        return resp

    def test_details_form_requires_valid_mobile(self):
        resp = self.client.post(
            reverse("quiz:start_attempt", args=[self.quiz.code]),
            {
                "name": "Teacher One",
                "district": self.district.id,
                "mobile": "12345",
                "school_name": "Test School",
                "designation": "Teacher",
            },
        )
        self.assertContains(resp, "valid 10-digit")

    def test_pre_test_never_leaks_correct_answer(self):
        self._start()
        q1 = self.quiz.questions.get(order=1)
        resp = self.client.get(reverse("quiz:question", args=[self.quiz.code, 1]))
        self.assertNotContains(resp, "option-correct")
        self.assertNotContains(resp, "option-wrong")

        resp = self.client.post(
            reverse("quiz:save_answer", args=[self.quiz.code, 1]), {"option": "B"}
        )
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("is_correct", resp.json())
        self.assertNotIn("correct_label", resp.json())

    def test_pre_test_submit_computes_score_without_revealing(self):
        self._start()
        for q in self.quiz.questions.all():
            self.client.post(reverse("quiz:save_answer", args=[self.quiz.code, q.order]), {"option": "A"})
        resp = self.client.post(reverse("quiz:submit_attempt", args=[self.quiz.code]))
        self.assertContains(resp, "તમારો પ્રતિસાદ નોંધાયો છે")
        attempt = Attempt.objects.get(quiz=self.quiz, phase=Attempt.PHASE_PRE)
        self.assertEqual(attempt.status, Attempt.STATUS_SUBMITTED)
        self.assertEqual(attempt.score, 2)

    def test_one_attempt_per_participant_per_phase(self):
        self._start()
        participant = Participant.objects.get(mobile="9876543210")
        self.assertEqual(Attempt.objects.filter(quiz=self.quiz, participant=participant, phase="pre").count(), 1)
        # second start should not create a duplicate attempt
        self.client.post(reverse("quiz:start_attempt", args=[self.quiz.code]))
        self.assertEqual(Attempt.objects.filter(quiz=self.quiz, participant=participant, phase="pre").count(), 1)


class PostTestFlowTests(TestCase):
    def setUp(self):
        self.district = District.objects.create(name_en="Ahmedabad", name_gu="અમદાવાદ")
        self.quiz = make_quiz(status=Quiz.STATUS_POST_OPEN, duration_minutes=10)
        self.participant = Participant.objects.create(
            name="Teacher Two", mobile="9123456780", district=self.district, school_name="School"
        )
        self.client.cookies["ceequiz_pid"] = self._sign(self.participant)

    def _sign(self, participant):
        from django.conf import settings
        from django.core import signing
        return signing.TimestampSigner(salt="ceequiz.participant").sign(str(participant.pk))

    def test_post_test_reveals_and_locks_answer(self):
        self.client.post(reverse("quiz:start_attempt", args=[self.quiz.code]))
        q1 = self.quiz.questions.get(order=1)

        resp = self.client.post(reverse("quiz:save_answer", args=[self.quiz.code, 1]), {"option": "B"})
        data = resp.json()
        self.assertFalse(data["is_correct"])
        self.assertEqual(data["correct_label"], "A")

        # second attempt to answer the same question is rejected
        resp2 = self.client.post(reverse("quiz:save_answer", args=[self.quiz.code, 1]), {"option": "A"})
        self.assertEqual(resp2.status_code, 403)

        answer = Answer.objects.get(attempt__quiz=self.quiz, question=q1)
        self.assertTrue(answer.locked)

    def test_post_test_without_pre_test_is_flagged(self):
        self.client.post(reverse("quiz:start_attempt", args=[self.quiz.code]))
        attempt = Attempt.objects.get(quiz=self.quiz, phase=Attempt.PHASE_POST)
        self.assertFalse(attempt.had_pre_test)

    def test_thankyou_screen_has_no_score(self):
        self.client.post(reverse("quiz:start_attempt", args=[self.quiz.code]))
        for q in self.quiz.questions.all():
            self.client.post(reverse("quiz:save_answer", args=[self.quiz.code, q.order]), {"option": "A"})
        resp = self.client.post(reverse("quiz:submit_attempt", args=[self.quiz.code]))
        self.assertNotContains(resp, "2/2")
        self.assertNotContains(resp, "score")


class TimerExpiryTests(TestCase):
    def setUp(self):
        self.district = District.objects.create(name_en="Ahmedabad", name_gu="અમદાવાદ")
        self.quiz = make_quiz(status=Quiz.STATUS_PRE_OPEN, duration_minutes=5)
        self.participant = Participant.objects.create(
            name="Teacher Three", mobile="9000000000", district=self.district, school_name="School"
        )
        self.attempt = Attempt.objects.create(
            quiz=self.quiz,
            participant=self.participant,
            phase=Attempt.PHASE_PRE,
            deadline=timezone.now() - timezone.timedelta(seconds=5),
        )

    def test_expired_attempt_auto_submits_on_read(self):
        self.assertTrue(self.attempt.is_expired())
        self.attempt.auto_submit(Attempt.REASON_TIMEOUT)
        self.attempt.refresh_from_db()
        self.assertEqual(self.attempt.status, Attempt.STATUS_SUBMITTED)
        self.assertEqual(self.attempt.submit_reason, Attempt.REASON_TIMEOUT)


class AdminAccessTests(TestCase):
    def test_anonymous_redirected_to_login(self):
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 302)
        resp = self.client.get("/reports/")
        self.assertEqual(resp.status_code, 302)


class AdminRedesignTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model

        self.admin = get_user_model().objects.create_superuser("admin", "admin@example.com", "a-long-test-password")
        self.client.force_login(self.admin)
        self.quiz = make_quiz()

    def transition_url(self, action):
        return reverse("admin:quiz_quiz_transition", args=[self.quiz.pk, action])

    def test_home_shows_quiz_card_with_next_step(self):
        resp = self.client.get("/admin/")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Test Quiz")
        self.assertContains(resp, "Open pre-test")
        self.assertContains(resp, self.transition_url("open_pre"))

    def test_home_points_to_answer_key_when_answers_missing(self):
        Option.objects.filter(question__quiz=self.quiz, question__order=2).update(is_correct=False)
        resp = self.client.get("/admin/")
        self.assertContains(resp, "Set correct answers")
        self.assertContains(resp, reverse("admin:quiz_quiz_answer_key", args=[self.quiz.pk]))

    def test_quiz_page_has_tabs(self):
        resp = self.client.get(reverse("admin:quiz_quiz_change", args=[self.quiz.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Run the quiz")
        self.assertContains(resp, "Questions &amp; answers")
        self.assertContains(resp, f"/q/{self.quiz.code}/")

    def test_add_page_shows_details_only(self):
        resp = self.client.get(reverse("admin:quiz_quiz_add"))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Run the quiz")

    def test_transition_get_only_asks_to_confirm(self):
        resp = self.client.get(self.transition_url("open_pre"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Yes, open pre-test")
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.status, Quiz.STATUS_DRAFT)

    def test_transition_post_changes_status(self):
        resp = self.client.post(self.transition_url("open_pre"))
        self.assertEqual(resp.status_code, 302)
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.status, Quiz.STATUS_PRE_OPEN)

    def test_close_pre_submits_in_progress_attempts(self):
        self.quiz.status = Quiz.STATUS_PRE_OPEN
        self.quiz.save()
        participant = Participant.objects.create(name="T", mobile="9876543210")
        attempt = Attempt.objects.create(participant=participant, quiz=self.quiz, phase=Attempt.PHASE_PRE)
        resp = self.client.get(self.transition_url("close_pre"))
        self.assertContains(resp, "still answering")
        self.client.post(self.transition_url("close_pre"))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, Attempt.STATUS_SUBMITTED)

    def test_invalid_transition_is_refused(self):
        self.quiz.status = Quiz.STATUS_CLOSED
        self.quiz.save()
        self.client.post(self.transition_url("open_pre"))
        self.quiz.refresh_from_db()
        self.assertEqual(self.quiz.status, Quiz.STATUS_CLOSED)

    def test_answer_key_saves_all_questions_at_once(self):
        Option.objects.filter(question__quiz=self.quiz).update(is_correct=False)
        q1, q2 = self.quiz.questions.order_by("order")
        url = reverse("admin:quiz_quiz_answer_key", args=[self.quiz.pk])
        self.assertContains(self.client.get(url), "No correct answer yet")
        resp = self.client.post(url, {f"q{q1.pk}": "C", f"q{q2.pk}": "B"})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(list(q1.options.filter(is_correct=True).values_list("label", flat=True)), ["C"])
        self.assertEqual(list(q2.options.filter(is_correct=True).values_list("label", flat=True)), ["B"])
        self.assertTrue(self.quiz.can_open_pre())

    def test_monitor_returns_live_counts(self):
        self.quiz.status = Quiz.STATUS_PRE_OPEN
        self.quiz.save()
        resp = self.client.get(reverse("admin:quiz_quiz_monitor", args=[self.quiz.pk]))
        self.assertEqual(resp.json(), {"joined": 0, "in_progress": 0, "submitted": 0})
