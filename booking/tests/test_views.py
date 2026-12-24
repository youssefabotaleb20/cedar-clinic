from datetime import time

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from booking.models import Appointment
from booking.services import book_appointment

from .factories import make_doctor, make_patient, tomorrow


class PatientFlowTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.patient = make_patient()

    def test_home_lists_doctors(self):
        response = self.client.get(reverse("booking:home"))
        self.assertContains(response, self.doctor.name)

    def test_doctor_page_shows_slots(self):
        response = self.client.get(reverse("booking:doctor_detail", args=[self.doctor.pk]),
                                   {"date": tomorrow().isoformat()})
        self.assertContains(response, 'value="09:00"')

    def test_anonymous_booking_redirects_to_login(self):
        url = reverse("booking:doctor_detail", args=[self.doctor.pk])
        response = self.client.post(url, {"date": tomorrow().isoformat(), "start_time": "09:00"})
        self.assertRedirects(response, f"{reverse('login')}?next={url}", fetch_redirect_response=False)
        self.assertFalse(Appointment.objects.exists())

    def test_logged_in_patient_can_book_and_see_it(self):
        self.client.force_login(self.patient)
        url = reverse("booking:doctor_detail", args=[self.doctor.pk])
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(url, {"date": tomorrow().isoformat(), "start_time": "09:00", "reason": "Flu"})
        self.assertRedirects(response, reverse("booking:my_appointments"))
        self.assertContains(self.client.get(reverse("booking:my_appointments")), "Flu")
        self.assertEqual(len(mail.outbox), 1)

    def test_patient_cannot_cancel_someone_elses_appointment(self):
        appt = book_appointment(patient=self.patient, doctor=self.doctor, day=tomorrow(), start=time(9, 0))
        self.client.force_login(make_patient("omar", "omar@example.com"))
        response = self.client.post(reverse("booking:cancel", args=[appt.pk]))
        self.assertEqual(response.status_code, 404)

    def test_patient_can_cancel(self):
        appt = book_appointment(patient=self.patient, doctor=self.doctor, day=tomorrow(), start=time(9, 0))
        self.client.force_login(self.patient)
        self.client.post(reverse("booking:cancel", args=[appt.pk]))
        appt.refresh_from_db()
        self.assertEqual(appt.status, Appointment.Status.CANCELLED)

    def test_signup_logs_in(self):
        response = self.client.post(reverse("signup"), {
            "username": "newbie", "first_name": "New", "last_name": "Patient", "email": "new@example.com",
            "password1": "a-Long-pass-987", "password2": "a-Long-pass-987",
        })
        self.assertRedirects(response, reverse("booking:home"))
        self.assertTrue(User.objects.filter(username="newbie").exists())

    def _sign_up(self, next_path):
        return self.client.post(f"{reverse('signup')}?next={next_path}", {
            "username": "newbie", "first_name": "New", "last_name": "Patient", "email": "new@example.com",
            "password1": "a-Long-pass-987", "password2": "a-Long-pass-987",
        })

    def test_signup_returns_to_the_page_it_came_from(self):
        self.assertRedirects(self._sign_up("/appointments/"), "/appointments/")

    def test_signup_never_redirects_to_another_site(self):
        for target in ("https://evil.example/", "//evil.example/"):
            with self.subTest(target=target):
                User.objects.filter(username="newbie").delete()
                self.client.logout()
                self.assertRedirects(self._sign_up(target), reverse("booking:home"))

    def test_impossible_date_falls_back_instead_of_crashing(self):
        url = reverse("booking:doctor_detail", args=[self.doctor.pk])
        self.assertEqual(self.client.get(url, {"date": "2026-02-31"}).status_code, 200)

    def test_unknown_specialty_shows_every_doctor(self):
        for value in ("999", "\u00b2", "x"):
            with self.subTest(value=value):
                self.assertContains(self.client.get(reverse("booking:home"), {"specialty": value}), self.doctor.name)

    def test_time_taken_since_the_link_was_made_is_not_shown_as_picked(self):
        book_appointment(patient=self.patient, doctor=self.doctor, day=tomorrow(), start=time(9, 0))
        url = reverse("booking:doctor_detail", args=[self.doctor.pk])
        response = self.client.get(url, {"date": tomorrow().isoformat(), "time": "09:00"})
        self.assertEqual(response.context["preselected"], "")
        self.assertContains(response, "no longer free")

    def test_new_booking_is_stamped_once(self):
        book_appointment(patient=self.patient, doctor=self.doctor, day=tomorrow(), start=time(9, 0))
        self.client.force_login(self.patient)
        self.client.post(reverse("booking:doctor_detail", args=[self.doctor.pk]),
                         {"date": tomorrow().isoformat(), "start_time": "10:00"})
        first = self.client.get(reverse("booking:my_appointments"))
        self.assertTrue(first.context["is_new"])
        self.assertEqual(first.context["featured"].start_time, time(10, 0))
        again = self.client.get(reverse("booking:my_appointments"))
        self.assertFalse(again.context["is_new"])
        self.assertEqual(again.context["featured"].start_time, time(9, 0))

    def test_home_dial_lists_free_times_per_doctor(self):
        dial = self.client.get(reverse("booking:home")).context["dial"]
        self.assertEqual(dial["doctors"][0]["name"], str(self.doctor))
        day = next(d for d in dial["days"] if d["date"] == tomorrow().isoformat())
        self.assertEqual(day["slots"][0][0], "09:00")

    def test_portfolio_notice_is_on_every_page(self):
        for name in ("booking:home", "login", "signup"):
            self.assertContains(self.client.get(reverse(name)), "This is a portfolio project")

    def test_signup_rejects_duplicate_email(self):
        response = self.client.post(reverse("signup"), {
            "username": "dup", "first_name": "D", "last_name": "U", "email": "SARA@example.com",
            "password1": "a-Long-pass-987", "password2": "a-Long-pass-987",
        })
        self.assertContains(response, "already exists")


class StaffTests(TestCase):
    def setUp(self):
        self.doctor = make_doctor()
        self.appt = book_appointment(patient=make_patient(), doctor=self.doctor, day=tomorrow(), start=time(9, 0))

    def test_dashboard_requires_staff(self):
        self.client.force_login(make_patient("omar", "omar@example.com"))
        response = self.client.get(reverse("booking:dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_staff_sees_day_and_marks_completed(self):
        staff = User.objects.create_user("desk", password="x", is_staff=True)
        self.client.force_login(staff)
        response = self.client.get(reverse("booking:dashboard"), {"date": tomorrow().isoformat()})
        self.assertContains(response, "Sara")
        self.client.post(reverse("booking:set_status", args=[self.appt.pk]), {"status": "completed"})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.COMPLETED)


    def test_finished_visit_cannot_be_changed_or_emailed_again(self):
        self.client.force_login(User.objects.create_user("desk", password="x", is_staff=True))
        url = reverse("booking:set_status", args=[self.appt.pk])
        self.client.post(url, {"status": "cancelled"})
        self.client.post(url, {"status": "cancelled"})
        self.client.post(url, {"status": "completed"})
        self.appt.refresh_from_db()
        self.assertEqual(self.appt.status, Appointment.Status.CANCELLED)
        self.assertEqual(len(mail.outbox), 1)

    def test_dashboard_survives_odd_dates(self):
        self.client.force_login(User.objects.create_user("desk", password="x", is_staff=True))
        for value in ("2026-02-31", "0001-01-01", "9999-12-31", "nope"):
            with self.subTest(value=value):
                response = self.client.get(reverse("booking:dashboard"), {"date": value})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["is_today"])


class OpsTests(TestCase):
    def test_healthz(self):
        self.assertJSONEqual(self.client.get("/healthz").content, {"status": "ok"})

    def test_seed_demo_is_idempotent(self):
        call_command("seed_demo", stdout=open("/dev/null", "w"))
        call_command("seed_demo", stdout=open("/dev/null", "w"))
        self.assertEqual(User.objects.filter(username="patient").count(), 1)


class CronEndpointTests(TestCase):
    url = "/internal/cron/send-reminders"

    def test_disabled_without_secret(self):
        with self.settings(CRON_SECRET=""):
            self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_rejects_wrong_secret(self):
        with self.settings(CRON_SECRET="s3cret"):
            response = self.client.get(self.url, HTTP_AUTHORIZATION="Bearer nope")
        self.assertEqual(response.status_code, 401)

    def test_sends_with_right_secret(self):
        with self.settings(CRON_SECRET="s3cret"):
            response = self.client.get(self.url, HTTP_AUTHORIZATION="Bearer s3cret")
        self.assertJSONEqual(response.content, {"sent": 0})
